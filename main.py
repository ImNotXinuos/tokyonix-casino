import os
import json
import html
import hmac
import hashlib
import logging
import math
import secrets
import random
import asyncio
import sqlite3
import base64
import re
import ipaddress
import socket
import time
import threading
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from aiogram import Bot, Dispatcher
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, WebAppInfo, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("tokyonix")
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
DB_PATH = os.getenv("DB_PATH", "/var/data/tokyonix.db")
ADMIN_TELEGRAM_ID = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
OWNER_TELEGRAM_ID = os.getenv("OWNER_TELEGRAM_ID", os.getenv("ADMIN_TELEGRAM_ID", "9050682855")).strip()
ADMIN_LOG_CHANNEL = os.getenv("ADMIN_LOG_CHANNEL", "@c0nsc10usn3ss").strip()
MIN_BET = 10
MAX_BET = 1_000_000_000

bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML)) if BOT_TOKEN else None
dp = Dispatcher()
pool = None


def gold_to_int(value):
    text_value = str(value)
    if text_value.startswith("G"):
        text_value = text_value[1:]
    return int(text_value)


def jsonb_object(value):
    """Normalize asyncpg JSON/JSONB values to a Python object."""
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return value if isinstance(value, dict) else {}


MAX_PLAYER_LEVEL = 250
XP_PER_LEVEL = 100


async def apply_xp_progress(db, telegram_id, player, balance_before_rewards, xp_gain):
    """Apply XP and atomically credit every newly reached level reward."""
    old_xp = max(0, int(player["xp"] or 0))
    old_level = min(MAX_PLAYER_LEVEL, max(1, int(player["level"] or 1)))
    new_xp = old_xp + max(0, int(xp_gain))
    calculated_level = min(MAX_PLAYER_LEVEL, new_xp // XP_PER_LEVEL + 1)
    new_level = min(MAX_PLAYER_LEVEL, max(old_level, calculated_level))

    balance = int(balance_before_rewards)
    rewards = []
    for reached_level in range(old_level + 1, new_level + 1):
        reward = reached_level * 100
        balance += reward
        rewards.append({"level": reached_level, "amount": reward})
        await db.execute("""INSERT INTO transactions
            (telegram_id,kind,amount,balance_after,description,reference_id)
            VALUES ($1,'reward',$2,$3,$4,$5)
            ON CONFLICT (reference_id) DO NOTHING""",
            telegram_id, str(reward), "G" + str(balance),
            "Награда за достижение уровня " + str(reached_level),
            "levelup:" + str(telegram_id) + ":" + str(reached_level))

    await db.execute("UPDATE players SET gold=$1,xp=$2,level=$3 WHERE telegram_id=$4",
        "G" + str(balance), new_xp, new_level, telegram_id)
    return {"balance": balance, "xp": new_xp, "level": new_level, "level_rewards": rewards}


def postgres_dsn_and_ssl(raw_url):
    if not raw_url:
        raise RuntimeError("DATABASE_URL is not configured. Add the Neon PostgreSQL connection string in Render Environment.")
    parsed = urlsplit(raw_url.replace("postgres://", "postgresql://", 1))
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    sslmode = params.pop("sslmode", "require")
    params.pop("channel_binding", None)
    clean_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(params), parsed.fragment))
    return clean_url, ("require" if sslmode in ("require", "verify-ca", "verify-full") else None)


async def sync_case_skin_catalog(db):
    """Import the archived unique skin catalogue and its many-to-many case assignments."""
    root = Path(__file__).resolve().parent
    public_root = root / "frontend-next" / "public"
    catalog_path = public_root / "skins" / "catalog.json"
    assignments_path = public_root / "skins" / "case_assignments.json"
    if not catalog_path.is_file() or not assignments_path.is_file():
        log.warning("Local skin catalogue or case assignments are missing; skipping skin sync")
        return

    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    assignment_data = json.loads(assignments_path.read_text(encoding="utf-8"))
    items = catalog.get("items") if isinstance(catalog, dict) else None
    cases = assignment_data.get("cases") if isinstance(assignment_data, dict) else None
    if not isinstance(items, list) or not isinstance(cases, list):
        raise RuntimeError("Skin catalogue files have an invalid structure")

    item_by_key = {}
    item_rows = []
    for item in items:
        key = str(item.get("external_key", "")).strip()
        item_type = str(item.get("item_type", "")).strip()
        model = str(item.get("model", "")).strip()
        skin_name = str(item.get("skin_name", "")).strip()
        name = str(item.get("name", "")).strip()
        image_url = str(item.get("image_url", "")).strip()
        if not key or key in item_by_key or item_type not in CASE_ITEM_TYPES or not model or not skin_name or not name:
            raise RuntimeError("Skin catalogue contains a duplicate or incomplete item")
        if not image_url.startswith("/skins/"):
            raise RuntimeError(f"Skin image path is not local: {image_url}")
        image_path = (public_root / image_url.lstrip("/")).resolve()
        if public_root.resolve() not in image_path.parents or not image_path.is_file():
            raise RuntimeError(f"Local skin image is missing: {image_url}")
        item_by_key[key] = item
        item_rows.append((name, f"{model} — {skin_name}", item_type, model, skin_name, image_url, key))

    expected_cases = set(CASE_DEFINITIONS)
    case_ids = [str(case.get("case_id", "")) for case in cases]
    if set(case_ids) != expected_cases or len(case_ids) != len(expected_cases):
        raise RuntimeError("Case assignment file does not match the 20 existing case IDs")

    assignment_rows = []
    for case in cases:
        case_id = str(case["case_id"])
        assigned = case.get("items")
        if not isinstance(assigned, list) or len(assigned) != 35:
            raise RuntimeError(f"Case {case_id} must contain exactly 35 assignments")
        seen = set()
        for entry in assigned:
            key = str(entry.get("external_key", "")).strip()
            if key not in item_by_key or key in seen:
                raise RuntimeError(f"Case {case_id} has an unknown or duplicate item key")
            seen.add(key)

        case_items = [item_by_key[key] for key in seen]
        expected_type_counts = {
            "weapon_skin": 23, "knife_skin": 5, "glove_skin": 4,
            "sticker": 2, "charm": 1,
        }
        actual_type_counts = {
            item_type: sum(1 for item in case_items if item.get("item_type") == item_type)
            for item_type in CASE_ITEM_TYPES
        }
        if actual_type_counts != expected_type_counts:
            raise RuntimeError(
                f"Case {case_id} has an invalid item-type distribution: {actual_type_counts}"
            )
        weapon_models = {
            str(item.get("model", "")) for item in case_items
            if item.get("item_type") == "weapon_skin"
        }
        knife_models = {
            str(item.get("model", "")) for item in case_items
            if item.get("item_type") == "knife_skin"
        }
        stattrack_count = sum(
            1 for item in case_items
            if item.get("item_type") == "weapon_skin"
            and "stattrack" in str(item.get("name", "")).casefold()
        )
        if len(weapon_models) != 23 or len(knife_models) != 5:
            raise RuntimeError(
                f"Case {case_id} must have 23 weapon models and 5 knife models"
            )
        if not 3 <= stattrack_count <= 8:
            raise RuntimeError(
                f"Case {case_id} has an unbalanced StatTrack mix: {stattrack_count}"
            )
        for key in seen:
            assignment_rows.append((case_id, key))

    if len(assignment_rows) != 700:
        raise RuntimeError("Expected exactly 700 case-item assignments")

    async with db.transaction():
        await db.executemany(
            """INSERT INTO market_items
                (name,description,price_gold,price_stars,rarity,enabled,item_type,case_id,
                 game_model,skin_name,drop_weight,image_url,external_key,auctionable,tradable)
                VALUES($1,$2,'0',0,'Rare',TRUE,$3,'__catalog__',$4,$5,100,$6,$7,FALSE,FALSE)
                ON CONFLICT (external_key) WHERE external_key <> '' DO UPDATE SET
                    name=EXCLUDED.name,description=EXCLUDED.description,enabled=TRUE,
                    item_type=EXCLUDED.item_type,case_id='__catalog__',
                    game_model=EXCLUDED.game_model,skin_name=EXCLUDED.skin_name,
                    drop_weight=100,image_url=EXCLUDED.image_url,
                    auctionable=FALSE,tradable=FALSE,updated_at=NOW()""",
            item_rows
        )
        keys = list(item_by_key)
        rows = await db.fetch(
            "SELECT id,external_key FROM market_items WHERE external_key=ANY($1::text[])",
            keys
        )
        ids = {str(row["external_key"]): int(row["id"]) for row in rows}
        if len(ids) != len(item_rows):
            raise RuntimeError("Not all catalogue items were saved to the database")
        resolved_assignments = [(case_id, ids[key], "knifedrop") for case_id, key in assignment_rows]
        await db.execute("DELETE FROM case_item_assignments WHERE source='knifedrop'")
        await db.executemany(
            """INSERT INTO case_item_assignments(case_id,item_id,source)
               VALUES($1,$2,$3)
               ON CONFLICT(case_id,item_id) DO UPDATE SET source=EXCLUDED.source""",
            resolved_assignments
        )

    log.info("Synced %s unique skin items into %s case slots (35 per case)",
             len(item_rows), len(resolved_assignments))


async def init_db():
    global pool
    dsn, ssl_setting = postgres_dsn_and_ssl(DATABASE_URL)
    pool = await asyncpg.create_pool(dsn=dsn, min_size=1, max_size=5, ssl=ssl_setting, command_timeout=30)
    async with pool.acquire() as db:
        await db.execute("""CREATE TABLE IF NOT EXISTS players (
            telegram_id BIGINT PRIMARY KEY, username TEXT, first_name TEXT NOT NULL DEFAULT '',
            gold TEXT NOT NULL DEFAULT 'G1000', xp BIGINT NOT NULL DEFAULT 0,
            level BIGINT NOT NULL DEFAULT 1, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            last_seen TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("UPDATE players SET level=LEAST(250,GREATEST(1,level)) WHERE level>250 OR level<1")
        await db.execute("""CREATE TABLE IF NOT EXISTS slot_games (
            id BIGSERIAL PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
            telegram_id BIGINT NOT NULL, bet TEXT NOT NULL, symbols TEXT NOT NULL,
            multiplier TEXT NOT NULL, payout TEXT NOT NULL, net TEXT NOT NULL,
            balance_after TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS casino_games (
            id BIGSERIAL PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
            telegram_id BIGINT NOT NULL, game TEXT NOT NULL, bet TEXT NOT NULL,
            choice TEXT NOT NULL, result_json TEXT NOT NULL, payout TEXT NOT NULL,
            net TEXT NOT NULL, balance_after TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS crash_rounds (
            id BIGSERIAL PRIMARY KEY, status TEXT NOT NULL DEFAULT 'betting',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            betting_ends_at TIMESTAMPTZ NOT NULL, started_at TIMESTAMPTZ,
            crashed_at TIMESTAMPTZ, crash_at NUMERIC NOT NULL)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS crash_bets (
            id BIGSERIAL PRIMARY KEY, round_id BIGINT NOT NULL REFERENCES crash_rounds(id),
            telegram_id BIGINT NOT NULL, request_id TEXT NOT NULL UNIQUE,
            bet TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            payout TEXT NOT NULL DEFAULT '0', net TEXT NOT NULL DEFAULT '0',
            cashout_multiplier TEXT, balance_after TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(round_id, telegram_id))""")
        await db.execute("CREATE INDEX IF NOT EXISTS crash_bets_round_status_idx ON crash_bets(round_id,status)")
        await db.execute("""CREATE TABLE IF NOT EXISTS transactions (
            id BIGSERIAL PRIMARY KEY, telegram_id BIGINT NOT NULL, kind TEXT NOT NULL,
            amount TEXT NOT NULL, balance_after TEXT NOT NULL, description TEXT NOT NULL,
            reference_id TEXT UNIQUE, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS daily_claims (
            telegram_id BIGINT NOT NULL, claim_date DATE NOT NULL,
            amount TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (telegram_id, claim_date))""")
        await db.execute("""CREATE TABLE IF NOT EXISTS progress_claims (
            telegram_id BIGINT NOT NULL, reward_key TEXT NOT NULL, claim_date DATE NOT NULL,
            amount TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (telegram_id, reward_key, claim_date))""")
        await db.execute("ALTER TABLE progress_claims ADD COLUMN IF NOT EXISTS reward_xp BIGINT NOT NULL DEFAULT 0")
        await db.execute("ALTER TABLE progress_claims ADD COLUMN IF NOT EXISTS special_reward TEXT NOT NULL DEFAULT ''")
        await db.execute("""CREATE TABLE IF NOT EXISTS player_task_titles (
            telegram_id BIGINT NOT NULL, reward_key TEXT NOT NULL, title TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (telegram_id,reward_key))""")
        await db.execute("""CREATE TABLE IF NOT EXISTS player_equipped_titles (
            telegram_id BIGINT NOT NULL, title TEXT NOT NULL, position SMALLINT NOT NULL DEFAULT 0,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (telegram_id,title))""")
        # The gold type migration must temporarily remove this trigger; it is recreated below.
        await db.execute("DROP TRIGGER IF EXISTS players_gold_record_sync ON players")
        # Safe upgrades for databases created by earlier versions.
        for table, columns in {
            "players": {"gold": "TEXT"},
            "slot_games": {"bet": "TEXT", "multiplier": "TEXT", "payout": "TEXT", "net": "TEXT", "balance_after": "TEXT"},
            "casino_games": {"bet": "TEXT", "payout": "TEXT", "net": "TEXT", "balance_after": "TEXT"},
        }.items():
            for column, target_type in columns.items():
                await db.execute(
                    f'ALTER TABLE {table} ALTER COLUMN {column} TYPE {target_type} USING {column}::text'
                )
        await db.execute("UPDATE players SET gold='G' || gold WHERE gold ~ '^[0-9]+$'")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS is_banned BOOLEAN NOT NULL DEFAULT FALSE")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS is_deleted BOOLEAN NOT NULL DEFAULT FALSE")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS ban_reason TEXT NOT NULL DEFAULT ''")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS ban_until TIMESTAMPTZ")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS warning_count INTEGER NOT NULL DEFAULT 0")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT FALSE")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS is_vip BOOLEAN NOT NULL DEFAULT FALSE")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS avatar TEXT NOT NULL DEFAULT ''")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS profile_frame TEXT NOT NULL DEFAULT ''")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS nickname_color TEXT NOT NULL DEFAULT ''")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS profile_prefix_item_id BIGINT")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS profile_nickname_font TEXT NOT NULL DEFAULT 'default'")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS profile_nickname_effect TEXT NOT NULL DEFAULT ''")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS profile_decoration_item_id BIGINT")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS player_id BIGINT")
        await db.execute("""WITH numbered AS (
            SELECT telegram_id, ROW_NUMBER() OVER (ORDER BY created_at ASC, telegram_id ASC) AS new_id
            FROM players WHERE player_id IS NULL
        ) UPDATE players p SET player_id=n.new_id FROM numbered n WHERE p.telegram_id=n.telegram_id""")
        await db.execute("CREATE SEQUENCE IF NOT EXISTS players_player_id_seq")
        await db.execute("ALTER SEQUENCE players_player_id_seq OWNED BY players.player_id")
        await db.execute("SELECT setval('players_player_id_seq', COALESCE((SELECT MAX(player_id) FROM players), 0) + 1, FALSE)")
        await db.execute("ALTER TABLE players ALTER COLUMN player_id SET DEFAULT nextval('players_player_id_seq')")
        await db.execute("ALTER TABLE players ALTER COLUMN player_id SET NOT NULL")
        await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS players_player_id_unique ON players(player_id)")
        await db.execute("""CREATE TABLE IF NOT EXISTS runtime_settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS admin_actions (
            id BIGSERIAL PRIMARY KEY, admin_id BIGINT NOT NULL, action TEXT NOT NULL,
            target_id BIGINT, details JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS admin_users (
            telegram_id BIGINT PRIMARY KEY, granted_by BIGINT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("UPDATE players SET is_admin=TRUE WHERE telegram_id IN (SELECT telegram_id FROM admin_users)")
        await db.execute("""CREATE TABLE IF NOT EXISTS market_items (
            id BIGSERIAL PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
            price_gold TEXT NOT NULL DEFAULT '0', price_stars INTEGER NOT NULL DEFAULT 0,
            rarity TEXT NOT NULL DEFAULT 'Обычный', enabled BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS item_type TEXT NOT NULL DEFAULT 'collectible'")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS case_id TEXT NOT NULL DEFAULT ''")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS game_model TEXT NOT NULL DEFAULT ''")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS skin_name TEXT NOT NULL DEFAULT ''")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS drop_weight INTEGER NOT NULL DEFAULT 100")
        await db.execute("CREATE INDEX IF NOT EXISTS market_items_case_pool_idx ON market_items(case_id,enabled,item_type)")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS image_url TEXT NOT NULL DEFAULT ''")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS external_key TEXT NOT NULL DEFAULT ''")
        await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS market_items_external_key_unique ON market_items(external_key) WHERE external_key <> ''")
        await db.execute("""CREATE TABLE IF NOT EXISTS case_item_assignments (
            case_id TEXT NOT NULL, item_id BIGINT NOT NULL REFERENCES market_items(id) ON DELETE CASCADE,
            source TEXT NOT NULL DEFAULT 'manual', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY(case_id,item_id))""")
        await db.execute("CREATE INDEX IF NOT EXISTS case_item_assignments_case_idx ON case_item_assignments(case_id)")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS auctionable BOOLEAN NOT NULL DEFAULT FALSE")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS tradable BOOLEAN NOT NULL DEFAULT FALSE")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS base_price_gold TEXT NOT NULL DEFAULT '0'")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS price_min_gold TEXT NOT NULL DEFAULT '0'")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS price_max_gold TEXT NOT NULL DEFAULT '0'")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS next_price_change_at TIMESTAMPTZ")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS price_updated_at TIMESTAMPTZ")
        await db.execute("""CREATE TABLE IF NOT EXISTS market_price_history (
            id BIGSERIAL PRIMARY KEY, item_id BIGINT NOT NULL REFERENCES market_items(id) ON DELETE CASCADE,
            old_price_gold TEXT NOT NULL, new_price_gold TEXT NOT NULL,
            change_percent NUMERIC(8,4) NOT NULL, direction TEXT NOT NULL,
            changed_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("CREATE INDEX IF NOT EXISTS market_price_history_item_idx ON market_price_history(item_id,changed_at DESC)")
        await db.execute("""UPDATE market_items
            SET base_price_gold=price_gold,
                price_min_gold=GREATEST(1,FLOOR(regexp_replace(price_gold,'[^0-9]','','g')::numeric*0.50))::text,
                price_max_gold=GREATEST(1,CEIL(regexp_replace(price_gold,'[^0-9]','','g')::numeric*2.50))::text,
                next_price_change_at=NOW()+(6+random()*6)*INTERVAL '1 hour',
                price_updated_at=COALESCE(price_updated_at,NOW())
            WHERE item_type IN ('weapon_skin','knife_skin','glove_skin','charm','sticker')
              AND regexp_replace(price_gold,'[^0-9]','','g') ~ '^[1-9][0-9]*        await db.execute("""DO $market_migration$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM runtime_settings WHERE key='market_trade_auction_defaults_v1') THEN
                UPDATE market_items SET auctionable=TRUE,tradable=TRUE;
                INSERT INTO runtime_settings(key,value) VALUES('market_trade_auction_defaults_v1','done')
                ON CONFLICT(key) DO NOTHING;
            END IF;
        END $market_migration$""")
        await db.execute("""CREATE TABLE IF NOT EXISTS auction_listings (
            id BIGSERIAL PRIMARY KEY, seller_id BIGINT NOT NULL, item_id BIGINT NOT NULL REFERENCES market_items(id),
            starting_price TEXT NOT NULL, current_bid TEXT NOT NULL DEFAULT '0', highest_bidder BIGINT,
            ends_at TIMESTAMPTZ NOT NULL, status TEXT NOT NULL DEFAULT 'active', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS trade_offers (
            id BIGSERIAL PRIMARY KEY, from_user BIGINT NOT NULL, to_user BIGINT NOT NULL,
            offered_item_id BIGINT NOT NULL REFERENCES market_items(id), requested_item_id BIGINT NOT NULL REFERENCES market_items(id),
            status TEXT NOT NULL DEFAULT 'pending', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS global_chat_messages (
            id BIGSERIAL PRIMARY KEY, telegram_id BIGINT NOT NULL, message TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS chat_mutes (
            telegram_id BIGINT PRIMARY KEY, muted_by BIGINT NOT NULL, reason TEXT NOT NULL DEFAULT '',
            muted_until TIMESTAMPTZ NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("CREATE INDEX IF NOT EXISTS auction_active_idx ON auction_listings(status,ends_at)")
        await db.execute("CREATE INDEX IF NOT EXISTS global_chat_recent_idx ON global_chat_messages(id DESC)")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS effect_value TEXT NOT NULL DEFAULT ''")
        await db.execute("UPDATE market_items SET item_type='decoration' WHERE item_type='avatar'")
        await db.execute("""CREATE TABLE IF NOT EXISTS player_inventory (
            telegram_id BIGINT NOT NULL, item_id BIGINT NOT NULL REFERENCES market_items(id) ON DELETE CASCADE,
            acquired_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY(telegram_id,item_id))""")
        await db.execute("CREATE INDEX IF NOT EXISTS player_inventory_user_idx ON player_inventory(telegram_id)")
        await db.execute("""CREATE TABLE IF NOT EXISTS player_equipped_case_items (
            telegram_id BIGINT NOT NULL, item_id BIGINT NOT NULL REFERENCES market_items(id) ON DELETE CASCADE,
            item_type TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY(telegram_id,item_type))""")
        await db.execute("""CREATE TABLE IF NOT EXISTS case_openings (
            id BIGSERIAL PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
            telegram_id BIGINT NOT NULL, case_id TEXT NOT NULL,
            paid_gold NUMERIC NOT NULL, item_id BIGINT REFERENCES market_items(id),
            result_json JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("CREATE INDEX IF NOT EXISTS case_openings_user_idx ON case_openings(telegram_id,created_at DESC)")
        await db.execute("""CREATE TABLE IF NOT EXISTS player_records (
            telegram_id BIGINT PRIMARY KEY, gold_balance NUMERIC NOT NULL DEFAULT 0,
            games_played BIGINT NOT NULL DEFAULT 0, wins BIGINT NOT NULL DEFAULT 0,
            biggest_win NUMERIC NOT NULL DEFAULT 0, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS daily_showcase_days (
            show_date DATE PRIMARY KEY, item_id BIGINT NOT NULL REFERENCES market_items(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE OR REPLACE FUNCTION tokyonix_sync_gold_record() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN
                INSERT INTO player_records(telegram_id,gold_balance) VALUES(NEW.telegram_id,substring(NEW.gold from 2)::numeric)
                ON CONFLICT(telegram_id) DO UPDATE SET gold_balance=EXCLUDED.gold_balance,updated_at=NOW();
                RETURN NEW;
            END;'""")
        await db.execute("DROP TRIGGER IF EXISTS players_gold_record_sync ON players")
        await db.execute("CREATE TRIGGER players_gold_record_sync AFTER INSERT OR UPDATE OF gold ON players FOR EACH ROW EXECUTE FUNCTION tokyonix_sync_gold_record()")
        await db.execute("""CREATE TABLE IF NOT EXISTS promo_codes (
            id BIGSERIAL PRIMARY KEY, code TEXT NOT NULL UNIQUE, reward_gold TEXT NOT NULL,
            max_uses INTEGER NOT NULL DEFAULT 0, used_count INTEGER NOT NULL DEFAULT 0,
            enabled BOOLEAN NOT NULL DEFAULT TRUE, expires_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS promo_code_claims (
            code_id BIGINT NOT NULL REFERENCES promo_codes(id), telegram_id BIGINT NOT NULL,
            claimed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY(code_id,telegram_id))""")
        await db.execute("""CREATE TABLE IF NOT EXISTS account_events (
            id BIGSERIAL PRIMARY KEY, telegram_id BIGINT NOT NULL, event TEXT NOT NULL,
            details JSONB NOT NULL DEFAULT '{}'::jsonb, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""INSERT INTO market_items
            (name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value)
            SELECT v.name,v.description,v.price_gold,v.price_stars,v.rarity,TRUE,v.item_type,v.effect_value
            FROM (VALUES
                ('Золотая корона','Аватар для тех, кто играет по-крупному.','25000',0,'Редкий','avatar','👑'),
                ('Джекпот','Игровой автомат в твоём профиле.','15000',0,'Необычный','avatar','🎰'),
                ('Аметистовая рамка','Фиолетовая рамка профиля.','20000',0,'Редкий','frame','#a65cff'),
                ('Золотая рамка','Золотое оформление профиля.','50000',0,'Эпический','frame','#f2c56b'),
                ('Ледяной ник','Холодный голубой цвет ника.','12000',0,'Необычный','nickname_color','#8fe4ff'),
                ('Рубиновый ник','Яркий рубиновый цвет ника.','12000',0,'Необычный','nickname_color','#ff6688')
            ) AS v(name,description,price_gold,price_stars,rarity,item_type,effect_value)
            WHERE NOT EXISTS (SELECT 1 FROM market_items)""")
        await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,auctionable,tradable)
            SELECT v.name,v.description,v.price_gold,0,v.rarity,TRUE,v.item_type,v.effect_value,FALSE,FALSE
            FROM (VALUES
                ('Префикс · Новичок','Стартовый статус.','500000','Обычный','prefix','[NEW]'),
                ('Префикс · Игрок','Для тех, кто уже освоился.','2000000','Необычный','prefix','[PLAYER]'),
                ('Префикс · Ветеран','Знак большого игрового опыта.','10000000','Редкий','prefix','[VETERAN]'),
                ('Префикс · Элитный','Статус для серьёзных игроков.','50000000','Эпический','prefix','[ELITE]'),
                ('Префикс · Легенда','Редкий статус легендарного игрока.','250000000','Легендарный','prefix','[LEGEND]'),
                ('Префикс · Титан','Для крупных победителей.','1000000000','Легендарный','prefix','[TITAN]'),
                ('Префикс · Император','Высший статус рынка.','10000000000','Мифический','prefix','[EMPEROR]'),
                ('Префикс · Повелитель','Статус почти недостижимого уровня.','100000000000','Мифический','prefix','[OVERLORD]'),
                ('Префикс · Абсолют','Префикс для самых состоятельных.','1000000000000','Эксклюзивный','prefix','[ABSOLUTE]'),
                ('Префикс · Трансцендент','Эксклюзивный статус.','10000000000000','Эксклюзивный','prefix','[TRANSCENDENT]'),
                ('Префикс · Вечность','Максимальный уровень статуса.','100000000000000','Уникальный','prefix','[ETERNAL]'),
                ('Обсидиановая рамка','Тёмная рамка с обсидиановым оттенком.','85000','Эпический','frame','#55446f'),
                ('Аура победителя','Золотой эффект ника.','125000','Эпический','nickname_effect','gold'),
                ('Пламенный ник','Огненный эффект ника.','175000','Легендарный','nickname_effect','fire'),
                ('Кристалл удачи','Коллекционный символ удачи.','65000','Редкий','collectible','💠'),
                ('Золотой жетон','Коллекционный жетон TOKYONIX.','250000','Эпический','collectible','🪙')
            ) AS v(name,description,price_gold,rarity,item_type,effect_value)
            WHERE NOT EXISTS (SELECT 1 FROM market_items m WHERE m.name=v.name)""")
        await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,auctionable,tradable)
            SELECT 'Префикс · Администратор','Служебный префикс администратора TOKYONIX PROJECT. Выдаётся только владельцем.',0,0,'Эксклюзивный',FALSE,'prefix','[ADMIN]',FALSE,FALSE
            WHERE NOT EXISTS(SELECT 1 FROM market_items WHERE name='Префикс · Администратор')""")
        await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,auctionable,tradable)
            SELECT 'Префикс · Разработчик','Постоянный служебный статус создателя TOKYONIX PROJECT.',0,0,'Уникальный',FALSE,'prefix','[DEVELOPER]',FALSE,FALSE
            WHERE NOT EXISTS(SELECT 1 FROM market_items WHERE name='Префикс · Разработчик')""")
        await db.execute("UPDATE market_items SET item_type='prefix',effect_value='[ADMIN]',enabled=FALSE,tradable=FALSE,auctionable=FALSE WHERE name='Префикс · Администратор'")
        await db.execute("UPDATE market_items SET item_type='prefix',effect_value='[DEVELOPER]',enabled=FALSE,tradable=FALSE,auctionable=FALSE WHERE name='Префикс · Разработчик'")
        await db.execute("UPDATE market_items SET enabled=FALSE,auctionable=FALSE,tradable=FALSE WHERE name IN ('Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд','Ледяной ник')")
        await db.execute("DELETE FROM player_inventory WHERE item_id IN (SELECT id FROM market_items WHERE name IN ('Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд','Ледяной ник'))")
        await db.execute("UPDATE players SET nickname_color=CASE WHEN nickname_color='#58d9ff' THEN '' ELSE nickname_color END,profile_nickname_effect=CASE WHEN profile_nickname_effect='ice' THEN '' ELSE profile_nickname_effect END,profile_prefix_item_id=CASE WHEN profile_prefix_item_id IN (SELECT id FROM market_items WHERE name IN ('Префикс · Новичок')) THEN NULL ELSE profile_prefix_item_id END")
        await db.execute("UPDATE market_items SET item_type='nickname_color' WHERE item_type='nickname_effect'")
        await db.execute("""INSERT INTO player_inventory(telegram_id,item_id)
            SELECT au.telegram_id,mi.id FROM admin_users au CROSS JOIN market_items mi
            WHERE mi.name='Префикс · Администратор' ON CONFLICT DO NOTHING""")
        await db.execute("""UPDATE players SET is_admin=TRUE,
            profile_prefix_item_id=(SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1)
            WHERE telegram_id IN (SELECT telegram_id FROM admin_users)""")
        await db.execute("""UPDATE players SET profile_prefix_item_id=(SELECT id FROM market_items WHERE name='Префикс · Разработчик' ORDER BY id LIMIT 1)
            WHERE telegram_id::text=$1""",OWNER_TELEGRAM_ID)
        await db.execute("UPDATE market_items SET enabled=FALSE WHERE item_type IN ('avatar','decoration')")
        await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,auctionable,tradable)
            SELECT v.name,v.description,v.price_gold,0,v.rarity,TRUE,v.item_type,v.effect_value,FALSE,FALSE
            FROM (VALUES
                ('Рамка · Аметистовый ореол','Глубокая фиолетовая рамка с мягким свечением.','145000','Редкий','frame','#a65cff'),
                ('Рамка · Изумрудный контур','Изумрудная окантовка профиля.','185000','Эпический','frame','#42e6a4'),
                ('Рамка · Рубиновый контур','Насыщенная рубиновая рамка.','210000','Эпический','frame','#ff496c'),
                ('Рамка · Лунное серебро','Холодное серебряное сияние.','260000','Эпический','frame','#d8e6ff'),
                ('Рамка · Королевское золото','Золотая рамка высокого статуса.','390000','Легендарный','frame','#f5c85b'),
                ('Рамка · Космическая пыль','Космический фиолетово-синий оттенок.','450000','Легендарный','frame','#8e8bff'),
                ('Рамка · Северное сияние','Переливы северного сияния.','520000','Легендарный','frame','#65f0d0'),
                ('Рамка · Чёрный бриллиант','Почти чёрная рамка с холодным блеском.','680000','Мифический','frame','#9da7c5'),
                ('Рамка · Императорская','Редкая императорская отделка профиля.','950000','Мифический','frame','#ffcf70'),
                ('Цвет ника · Лазурь','Чистый лазурный цвет текста ника.','45000','Обычный','nickname_color','#58d9ff'),
                ('Цвет ника · Мята','Свежий мятный оттенок.','45000','Обычный','nickname_color','#62efbd'),
                ('Цвет ника · Лаванда','Мягкий лавандовый цвет.','55000','Необычный','nickname_color','#bd9aff'),
                ('Цвет ника · Рубин','Глубокий рубиновый оттенок.','75000','Редкий','nickname_color','#ff5577'),
                ('Цвет ника · Янтарь','Тёплый янтарный цвет.','75000','Редкий','nickname_color','#ffb347'),
                ('Эффект ника · Золото','Градиентный золотой эффект текста.','180000','Эпический','nickname_color','gold'),
                ('Эффект ника · Пламя','Огненный градиент ника.','240000','Легендарный','nickname_color','fire'),
                ('Эффект ника · Лёд','Ледяной градиент ника.','240000','Легендарный','nickname_color','ice'),
                ('Эффект ника · Неон','Яркий неоновый градиент.','290000','Легендарный','nickname_color','neon'),
                ('Эффект ника · Радуга','Многоцветный переливающийся эффект.','420000','Мифический','nickname_color','rainbow'),
                ('Эффект ника · Изумруд','Глубокий изумрудный градиент с ярким зелёным свечением.','330000','Эпический','nickname_color','emerald'),
                ('Эффект ника · Аметист','Насыщенный фиолетовый градиент с мягким сиянием.','350000','Эпический','nickname_color','violet'),
                ('Эффект ника · Кровавый рубин','Контрастный ало-красный градиент.','370000','Легендарный','nickname_color','crimson'),
                ('Эффект ника · Океан','Холодный бирюзово-синий градиент.','390000','Легендарный','nickname_color','ocean'),
                ('Эффект ника · Аврора','Переливы зелёного, бирюзового и лавандового.','480000','Легендарный','nickname_color','aurora'),
                ('Эффект ника · Серебро','Светлый металлический серебряный градиент.','520000','Мифический','nickname_color','silver'),
                ('Эффект ника · Токсин','Кислотный лаймово-зелёный градиент.','560000','Мифический','nickname_color','toxic'),
                ('Эффект ника · Закат','Тёплый градиент от янтарного до фиолетового.','590000','Эксклюзивный','nickname_color','sunset'),
                ('Предмет · Слиток TOKYONIX','Коллекционный золотой слиток.','95000','Необычный','collectible','🪙'),
                ('Предмет · Кристалл удачи','Кристалл, символизирующий удачу.','125000','Редкий','collectible','💎'),
                ('Предмет · Руна фортуны','Редкая руна казино.','165000','Редкий','collectible','ᛟ'),
                ('Предмет · Карта джокера','Коллекционная карта джокера.','185000','Эпический','collectible','🃏'),
                ('Предмет · Королевский кубок','Трофей за крупные победы.','240000','Эпический','collectible','🏆'),
                ('Предмет · Звезда удачи','Сияющая коллекционная звезда.','275000','Эпический','collectible','🌟'),
                ('Предмет · Драгоценный рубин','Редкий красный самоцвет.','320000','Легендарный','collectible','🔴'),
                ('Предмет · Лунный артефакт','Артефакт с загадочной историей.','390000','Легендарный','collectible','🌙'),
                ('Предмет · Золотая маска','Коллекционная маска победителя.','450000','Легендарный','collectible','🎭'),
                ('Предмет · Печать императора','Знак высшего игрового статуса.','650000','Мифический','collectible','🔱'),
                ('Предмет · Сердце казино','Редкий символ TOKYONIX.','780000','Мифический','collectible','❤️‍🔥'),
                ('Префикс · Стратег','Префикс для расчётливых игроков.','850000','Эпический','prefix','[STRATEGIST]'),
                ('Префикс · Хищник','Для игроков, которые идут за победой.','1600000','Эпический','prefix','[PREDATOR]'),
                ('Префикс · Феникс','Символ возвращения после поражения.','3200000','Легендарный','prefix','[PHOENIX]'),
                ('Префикс · Аристократ','Статус сдержанной роскоши.','8500000','Легендарный','prefix','[NOBLE]'),
                ('Префикс · Мастер','Для настоящих мастеров игры.','25000000','Мифический','prefix','[MASTER]')
            ) AS v(name,description,price_gold,rarity,item_type,effect_value)
            WHERE NOT EXISTS(SELECT 1 FROM market_items m WHERE m.name=v.name)""")
        # Retire old cosmetic catalogue entries without touching player ownership or transaction records.
        await db.execute("""UPDATE market_items SET enabled=FALSE,updated_at=NOW()
            WHERE name IN ('Золотая корона','Джекпот','Аметистовая рамка','Золотая рамка','Ледяной ник','Рубиновый ник','Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд','Рамка · Императорская')""")
        # Retire the previous cosmetic catalog (55 legacy entries): keep only the unified
        # Standoff 2 case drops; participant prefixes are now earned through progress. Existing ownership/history rows stay intact.
        await db.execute("""UPDATE market_items SET enabled=FALSE,auctionable=FALSE,tradable=FALSE,updated_at=NOW()
            WHERE item_type NOT IN ('weapon_skin','knife_skin','glove_skin','charm','sticker')""")
        for key, value in {
            "daily_reward": "1000", "min_bet": "10", "max_bet": "1000000000",
            "stars_rate": "10000", "game_slots_enabled": "true",
            "game_roulette_enabled": "true", "game_blackjack_enabled": "true",
            "game_dice_enabled": "true", "game_coin_enabled": "true", "game_crash_enabled": "true", "market_enabled": "true"
        }.items():
            await db.execute("INSERT INTO runtime_settings(key,value) VALUES($1,$2) ON CONFLICT(key) DO NOTHING", key, value)
    await migrate_legacy_sqlite()

    # Permanently remove the retired casino cosmetics after legacy SQLite import.
    # Only Standoff 2 skins and the two reserved staff prefixes remain as market items.
    allowed_item_types = ("weapon_skin", "knife_skin", "glove_skin", "charm", "sticker")
    reserved_prefix_names = ("Префикс · Разработчик", "Префикс · Администратор")
    async with pool.acquire() as db:
        async with db.transaction():
            legacy_ids = """SELECT id FROM market_items
                WHERE COALESCE(item_type,'') NOT IN ('weapon_skin','knife_skin','glove_skin','charm','sticker')
                  AND name NOT IN ('Префикс · Разработчик','Префикс · Администратор')"""
            await db.execute(f"DELETE FROM auction_listings WHERE item_id IN ({legacy_ids})")
            await db.execute(f"DELETE FROM trade_offers WHERE offered_item_id IN ({legacy_ids}) OR requested_item_id IN ({legacy_ids})")
            await db.execute(f"DELETE FROM daily_showcase_days WHERE item_id IN ({legacy_ids})")
            await db.execute(f"UPDATE case_openings SET item_id=NULL WHERE item_id IN ({legacy_ids})")
            await db.execute(f"DELETE FROM player_equipped_case_items WHERE item_id IN ({legacy_ids})")
            await db.execute(f"DELETE FROM player_inventory WHERE item_id IN ({legacy_ids})")
            await db.execute(f"""UPDATE players SET
                profile_prefix_item_id=CASE WHEN profile_prefix_item_id IN ({legacy_ids}) THEN NULL ELSE profile_prefix_item_id END,
                profile_decoration_item_id=CASE WHEN profile_decoration_item_id IN ({legacy_ids}) THEN NULL ELSE profile_decoration_item_id END,
                avatar='',profile_frame='',nickname_color='',profile_nickname_effect=''""")
            await db.execute(f"DELETE FROM market_items WHERE id IN ({legacy_ids})")
            await db.execute("""UPDATE market_items SET enabled=FALSE,auctionable=FALSE,tradable=FALSE
                WHERE name IN ('Префикс · Разработчик','Префикс · Администратор')""")
    # Remove legacy Fandom drops from case pools. Keep referenced rows only as disabled
    # historical records so existing inventory/auction/trade history remains intact. Keep referenced rows only as disabled
    # historical records so existing inventory/auction/trade history remains intact.
    legacy_asset = "(description ILIKE '%Fandom%' OR image_url LIKE '/static/next-engine/skins/%')"
    async with pool.acquire() as db:
        await db.execute(f"""UPDATE market_items m SET enabled=FALSE,auctionable=FALSE,tradable=FALSE,updated_at=NOW()
            WHERE {legacy_asset} AND (
                EXISTS(SELECT 1 FROM player_inventory i WHERE i.item_id=m.id)
                OR EXISTS(SELECT 1 FROM player_equipped_case_items ei WHERE ei.item_id=m.id)
                OR EXISTS(SELECT 1 FROM daily_showcase_days d WHERE d.item_id=m.id)
                OR EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id)
                OR EXISTS(SELECT 1 FROM trade_offers t WHERE t.offered_item_id=m.id OR t.requested_item_id=m.id)
            )""")
        await db.execute(f"""DELETE FROM market_items m WHERE {legacy_asset} AND NOT (
                EXISTS(SELECT 1 FROM player_inventory i WHERE i.item_id=m.id)
                OR EXISTS(SELECT 1 FROM player_equipped_case_items ei WHERE ei.item_id=m.id)
                OR EXISTS(SELECT 1 FROM daily_showcase_days d WHERE d.item_id=m.id)
                OR EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id)
                OR EXISTS(SELECT 1 FROM trade_offers t WHERE t.offered_item_id=m.id OR t.requested_item_id=m.id)
            )""")
    # Retire the old image-less 60-knife placeholder pool. The full KnifeDrop
    # catalogue is synced from the checked-in manifest when the cases API is used.
    await pool.execute("""UPDATE market_items SET enabled=FALSE,auctionable=FALSE,tradable=FALSE,updated_at=NOW()
        WHERE case_id=ANY(ARRAY['starter','premium','elite']::text[])
          AND item_type='knife_skin' AND image_url='' AND external_key=''""")
    async with pool.acquire() as db:
        await sync_case_skin_catalog(db)
    log.info("Connected to persistent Neon PostgreSQL database")



async def migrate_legacy_sqlite():
    """Import an old Render SQLite database if it still exists; never overwrite PostgreSQL rows."""
    if not DB_PATH or not os.path.isfile(DB_PATH):
        log.info("No legacy SQLite database found at configured DB_PATH; skipping import")
        return
    try:
        old = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        old.row_factory = sqlite3.Row
        tables = {r["name"] for r in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        async with pool.acquire() as db:
            if "players" in tables:
                for row in old.execute("SELECT * FROM players"):
                    keys = set(row.keys())
                    tid = int(row["telegram_id"])
                    gold = str(row["gold"])
                    if not gold.startswith("G"):
                        gold = "G" + gold
                    await db.execute("""INSERT INTO players
                        (telegram_id, username, first_name, gold, xp, level)
                        VALUES ($1,$2,$3,$4,$5,$6) ON CONFLICT (telegram_id) DO NOTHING""",
                        tid, row["username"] if "username" in keys else None,
                        (row["first_name"] or "Игрок") if "first_name" in keys else "Игрок",
                        gold, int(row["xp"] or 0) if "xp" in keys else 0,
                        int(row["level"] or 1) if "level" in keys else 1)
            if "slot_games" in tables:
                for row in old.execute("SELECT * FROM slot_games"):
                    await db.execute("""INSERT INTO slot_games
                        (request_id, telegram_id, bet, symbols, multiplier, payout, net, balance_after)
                        VALUES ($1,$2,$3,$4,$5,$6,$7,$8) ON CONFLICT (request_id) DO NOTHING""",
                        str(row["request_id"]), int(row["telegram_id"]), str(row["bet"]),
                        str(row["symbols"]), str(row["multiplier"]), str(row["payout"]),
                        str(row["net"]), str(row["balance_after"]))
            if "casino_games" in tables:
                for row in old.execute("SELECT * FROM casino_games"):
                    await db.execute("""INSERT INTO casino_games
                        (request_id, telegram_id, game, bet, choice, result_json, payout, net, balance_after)
                        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT (request_id) DO NOTHING""",
                        str(row["request_id"]), int(row["telegram_id"]), str(row["game"]),
                        str(row["bet"]), str(row["choice"]), str(row["result_json"]),
                        str(row["payout"]), str(row["net"]), str(row["balance_after"]))
        old.close()
        log.info("Legacy SQLite data import attempted; existing PostgreSQL player rows were preserved")
    except Exception:
        log.exception("Legacy SQLite import failed; PostgreSQL data was left intact")


def validate_telegram_init_data(init_data: str, bot_token: str):
    if not init_data or not bot_token:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = pairs.pop("hash", None)
        if not received_hash:
            return None
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        calculated = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calculated, received_hash):
            return None
        user_data = json.loads(pairs.get("user", "{}"))
        return user_data if user_data.get("id") else None
    except Exception:
        return None


async def authenticated_user(request: Request, allow_deleted: bool = False, allow_restricted: bool = False):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Некорректный запрос")
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    if not user:
        raise HTTPException(401, "Не удалось подтвердить Telegram-профиль")
    telegram_id = int(user["id"])
    if pool and str(telegram_id) != OWNER_TELEGRAM_ID:
        app_locked = await pool.fetchval("SELECT value FROM runtime_settings WHERE key='app_locked'")
        if str(app_locked or "false").lower() == "true":
            raise HTTPException(503, "APP_LOCKED: TOKYONIX PROJECT временно закрыт администрацией. Попробуй зайти позже.")
    is_privileged = str(telegram_id) in {OWNER_TELEGRAM_ID, ADMIN_TELEGRAM_ID}
    if pool and not is_privileged:
        is_privileged = bool(await pool.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)", telegram_id))
    if pool and not is_privileged:
        state = await pool.fetchrow("SELECT is_banned,is_deleted,ban_reason,ban_until FROM players WHERE telegram_id=$1", telegram_id)
        now_utc=datetime.now(timezone.utc)
        if state and state["is_banned"] and state["ban_until"] and state["ban_until"] <= now_utc:
            await pool.execute("UPDATE players SET is_banned=FALSE,ban_reason='',ban_until=NULL WHERE telegram_id=$1",telegram_id)
            state = await pool.fetchrow("SELECT is_banned,is_deleted,ban_reason,ban_until FROM players WHERE telegram_id=$1", telegram_id)
        if state and state["is_deleted"] and not allow_deleted:
            raise HTTPException(403, "Аккаунт удалён. Восстановить его может только владелец.")
        if state and state["is_banned"] and not allow_restricted:
            raise HTTPException(403, state["ban_reason"] or "Доступ к аккаунту ограничен администрацией")
    return body, telegram_id


async def require_admin(request: Request):
    body, telegram_id = await authenticated_user(request)
    if str(telegram_id) == OWNER_TELEGRAM_ID or (ADMIN_TELEGRAM_ID and str(telegram_id) == ADMIN_TELEGRAM_ID):
        return body, telegram_id
    if pool:
        is_admin = await pool.fetchval("""SELECT
            EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1)
            OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)""", telegram_id)
        if is_admin:
            return body, telegram_id
    raise HTTPException(403, "Роль администратора не найдена. Попроси владельца повторно выдать права этому аккаунту.")


async def require_owner(request: Request):
    body, telegram_id = await authenticated_user(request)
    if str(telegram_id) != OWNER_TELEGRAM_ID:
        raise HTTPException(403, "Управлять правами администраторов может только владелец")
    return body, telegram_id


async def runtime_setting(key: str, default: str):
    if not pool:
        return default
    value = await pool.fetchval("SELECT value FROM runtime_settings WHERE key=$1", key)
    return default if value is None else str(value)


ADMIN_ACTION_LABELS = {
    "player_update": "Изменение данных игрока",
    "inventory_manage": "Управление инвентарём",
    "admin_role_change": "Изменение роли администратора",
    "player_warning": "Предупреждение игроку",
    "player_ban": "Блокировка игрока",
    "chat_mute": "Выдача или снятие мута",
    "settings_update": "Изменение настроек экономики",
    "game_toggle": "Изменение доступности игры",
    "market_delete": "Удаление предмета рынка",
    "market_save": "Сохранение предмета рынка",
    "broadcast": "Рассылка игрокам",
    "account_deleted": "Удаление аккаунта",
    "account_restored": "Восстановление аккаунта",
    "account_reset": "Сброс аккаунта",
    "accounts_reset_all": "Сброс всех аккаунтов",
    "promo_save": "Создание промокода",
    "promo_toggle": "Изменение промокода",
}
ADMIN_DETAIL_LABELS = {
    "gold": "Баланс GOLD", "xp": "Опыт XP", "level": "Уровень",
    "banned": "Заблокирован", "vip": "VIP", "reason": "Причина",
    "hours": "Срок (часы)", "minutes": "Срок (минуты)",
    "warning_count": "Количество предупреждений", "blocked": "Автоблокировка",
    "action": "Действие", "item_id": "ID предмета", "item_type": "Тип предмета",
    "items_removed": "Удалено предметов", "enabled": "Включено",
    "game": "Игра", "archived": "Предмет архивирован", "name": "Название",
    "sent": "Отправлено", "failed": "Ошибок", "message": "Текст рассылки",
    "accounts": "Количество аккаунтов", "scope": "Область сброса",
    "code": "Промокод", "reward": "Награда GOLD", "max_uses": "Лимит активаций",
    "preserved": "Сохранённые данные",
}


def format_admin_log(row):
    admin_name = row["admin_name"] or "Неизвестный администратор"
    target_name = row["target_name"] or ""
    action = ADMIN_ACTION_LABELS.get(row["action"], row["action"])
    lines = [
        "<b>🛡️ ДЕЙСТВИЕ АДМИНИСТРАТОРА</b>",
        "<b>Действие:</b> " + html.escape(action),
        "<b>Администратор:</b> " + html.escape(admin_name) + " <code>(" + str(row["admin_id"]) + ")</code>",
    ]
    if row["target_id"] is not None:
        target_label = "Игрок / объект"
        if row["action"] in ("market_delete", "promo_toggle"):
            target_label = "ID объекта"
        target = (html.escape(target_name) + " " if target_name else "") + "<code>(" + str(row["target_id"]) + ")</code>"
        lines.append("<b>" + target_label + ":</b> " + target)
    details = row["details"] or {}
    if isinstance(details, str):
        try:
            details = json.loads(details)
        except Exception:
            details = {"details": details}
    if details:
        rendered = []
        for key, value in details.items():
            label = ADMIN_DETAIL_LABELS.get(str(key), str(key))
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            rendered.append(label + ": " + str(value))
        detail_text = "\n".join(rendered)
        if len(detail_text) > 2500:
            detail_text = detail_text[:2490] + "…"
        lines.append("<b>Подробности:</b>\n<pre>" + html.escape(detail_text) + "</pre>")
    created_at = row["created_at"]
    lines.append("<b>Время:</b> " + created_at.strftime("%d.%m.%Y %H:%M:%S UTC"))
    lines.append("<code>Запись #" + str(row["id"]) + "</code>")
    return "\n".join(lines)[:3900]


async def admin_log_forwarder():
    if not bot or not ADMIN_LOG_CHANNEL:
        return
    try:
        stored_id = await pool.fetchval("SELECT value FROM runtime_settings WHERE key='admin_log_last_id'")
        if stored_id is None:
            current_id = await pool.fetchval("SELECT COALESCE(MAX(id),0) FROM admin_actions")
            await pool.execute("""INSERT INTO runtime_settings(key,value) VALUES('admin_log_last_id',$1)
                ON CONFLICT(key) DO NOTHING""", str(current_id))
            last_id = int(current_id or 0)
        else:
            last_id = int(stored_id)
    except Exception:
        log.exception("Could not initialize Telegram admin log cursor")
        return

    while True:
        try:
            rows = await pool.fetch("""SELECT a.id,a.admin_id,a.action,a.target_id,a.details,a.created_at,
                COALESCE(NULLIF(ad.first_name,''),NULLIF(ad.username,''),'') AS admin_name,
                COALESCE(NULLIF(t.first_name,''),NULLIF(t.username,''),'') AS target_name
                FROM admin_actions a
                LEFT JOIN players ad ON ad.telegram_id=a.admin_id
                LEFT JOIN players t ON t.telegram_id=a.target_id
                WHERE a.id>$1 ORDER BY a.id ASC LIMIT 20""", last_id)
            if not rows:
                await asyncio.sleep(2)
                continue
            for row in rows:
                await bot.send_message(
                    chat_id=ADMIN_LOG_CHANNEL,
                    text=format_admin_log(row),
                    disable_web_page_preview=True,
                )
                last_id = int(row["id"])
                await pool.execute("""INSERT INTO runtime_settings(key,value,updated_at)
                    VALUES('admin_log_last_id',$1,NOW())
                    ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",
                    str(last_id))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Telegram admin log delivery failed; will retry")
            await asyncio.sleep(15)


@dp.message(Command("next"))
async def next_engine_handler(message: Message):
    if not WEBAPP_URL:
        await message.answer("🧪 Предпросмотр TOKYONIX NEXT пока не настроен: отсутствует WEBAPP_URL.")
        return
    next_url = WEBAPP_URL.rstrip("/") + "/static/next-engine/index.html"
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🧪 Открыть TOKYONIX NEXT", web_app=WebAppInfo(url=next_url))
    ]])
    await message.answer(
        "🧪 <b>TOKYONIX NEXT — тестовый стенд</b>\n\n"
        "Это отдельный прототип нового интерфейсного движка. Текущий аккаунт, баланс и игровые данные здесь пока не используются.",
        reply_markup=keyboard,
    )


@dp.message(CommandStart())
async def start_handler(message: Message):
    if not WEBAPP_URL:
        await message.answer("🎰 <b>TOKYONIX PROJECT</b>\n\nMini App пока настраивается. Владелец должен добавить WEBAPP_URL в переменные окружения.")
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🎰 Открыть TOKYONIX", web_app=WebAppInfo(url=WEBAPP_URL))]])
    await message.answer("🎰 <b>Добро пожаловать в TOKYONIX PROJECT!</b>\n\nТвоя игровая площадка уже ждёт тебя. Нажми кнопку ниже, чтобы открыть казино.", reply_markup=keyboard)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    task = asyncio.create_task(dp.start_polling(bot)) if bot else None
    admin_log_task = asyncio.create_task(admin_log_forwarder()) if bot and ADMIN_LOG_CHANNEL else None
    auction_task = asyncio.create_task(auction_settlement_loop())
    dynamic_price_task = asyncio.create_task(dynamic_skin_price_loop())
    if not bot:
        log.warning("BOT_TOKEN is not set; bot polling is disabled.")
    try:
        yield
    finally:
        auction_task.cancel()
        dynamic_price_task.cancel()
        if admin_log_task:
            admin_log_task.cancel()
            try:
                await admin_log_task
            except asyncio.CancelledError:
                pass
        try:
            await auction_task
        except asyncio.CancelledError:
            pass
        try:
            await dynamic_price_task
        except asyncio.CancelledError:
            pass
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if bot:
            await bot.session.close()
        if pool:
            await pool.close()


app = FastAPI(title="TOKYONIX PROJECT", lifespan=lifespan)


@app.middleware("http")
async def prevent_stale_frontend_html_cache(request: Request, call_next):
    response = await call_next(request)
    if request.url.path in {"/", "/static/next-engine/index.html"}:
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/skins", StaticFiles(directory=str(Path(__file__).resolve().parent / "frontend-next" / "public" / "skins")), name="skins")


@app.get("/", response_class=HTMLResponse)
async def home():
    with open("static/index.html", "r", encoding="utf-8") as f:
        return f.read()


@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    database = "disconnected"
    if pool:
        try:
            # Touch PostgreSQL so the external uptime monitor also keeps Neon warm.
            await pool.fetchval("SELECT 1")
            database = "connected"
        except Exception:
            database = "unavailable"
            raise HTTPException(503, "Database unavailable")
    return {"status": "ok", "app": "TOKYONIX PROJECT", "database": database}

@app.post("/api/app-status")
async def app_status(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Некорректный запрос")
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    if not user:
        raise HTTPException(401, "Не удалось подтвердить Telegram-профиль")
    locked = False
    if pool and str(int(user["id"])) != OWNER_TELEGRAM_ID:
        value = await pool.fetchval("SELECT value FROM runtime_settings WHERE key='app_locked'")
        locked = str(value or "false").lower() == "true"
    return {"locked": locked}





_RADIO_TRACK_CACHE = {}
_MUSICBRAINZ_LOCK = threading.Lock()
_MUSICBRAINZ_LAST_REQUEST = 0.0

def _is_public_https_url(url: str) -> bool:
    try:
        parsed = urlsplit(str(url or ""))
        if parsed.scheme != "https" or not parsed.hostname:
            return False
        port = parsed.port or 443
        addresses = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
        return bool(addresses) and all(ipaddress.ip_address(item[4][0]).is_global for item in addresses)
    except Exception:
        return False


class _PublicHttpsRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_public_https_url(newurl):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_icy_track(stream_url: str):
    if not _is_public_https_url(stream_url):
        return None
    opener = urllib.request.build_opener(_PublicHttpsRedirect())
    request = urllib.request.Request(
        stream_url,
        headers={"Icy-MetaData": "1", "User-Agent": "TOKYONIX-CASINO/1.0", "Accept-Encoding": "identity"},
    )
    try:
        with opener.open(request, timeout=5) as response:
            metaint = int(response.headers.get("icy-metaint", "0") or 0)
            if metaint <= 0 or metaint > 262144:
                return None
            remaining = metaint
            while remaining:
                chunk = response.read(min(remaining, 16384))
                if not chunk:
                    return None
                remaining -= len(chunk)
            size_byte = response.read(1)
            if not size_byte:
                return None
            metadata_size = size_byte[0] * 16
            if metadata_size <= 0:
                return None
            metadata = response.read(metadata_size).decode("utf-8", "replace").strip("\x00 ")
            match = re.search(r"""StreamTitle\s*=\s*['"]([^'"]*)['"]""", metadata, re.I)
            if not match:
                return None
            title = re.sub(r"\s+", " ", match.group(1)).strip()
            if not title or title.lower() in {"unknown", "untitled", "no title"}:
                return None
            if " - " in title:
                artist, track = title.split(" - ", 1)
            else:
                artist, track = "", title
            return {"title": track.strip(), "artist": artist.strip(), "raw": title}
    except Exception as exc:
        log.info("Radio ICY metadata unavailable: %s", exc)
        return None


def _musicbrainz_json(url, headers):
    global _MUSICBRAINZ_LAST_REQUEST
    with _MUSICBRAINZ_LOCK:
        wait = 1.1 - (time.monotonic() - _MUSICBRAINZ_LAST_REQUEST)
        if wait > 0:
            time.sleep(wait)
        _MUSICBRAINZ_LAST_REQUEST = time.monotonic()
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read(500000).decode("utf-8", "replace"))


def _lookup_musicbrainz_tags(track):
    title = str(track.get("title") or "").strip()
    artist = str(track.get("artist") or "").strip()
    if not title:
        return []
    query = f'recording:"{title}"'
    if artist:
        query += f' AND artist:"{artist}"'
    search_url = "https://musicbrainz.org/ws/2/recording/?" + urlencode({"query": query, "fmt": "json", "limit": 3})
    headers = {"User-Agent": "TOKYONIX-CASINO/1.0 (radio track genre lookup)", "Accept": "application/json"}
    try:
        payload = _musicbrainz_json(search_url, headers)
        recordings = payload.get("recordings") or []
        if not recordings:
            return []
        best = recordings[0]
        if int(best.get("score") or 0) < 70 or not best.get("id"):
            return []
        detail_url = "https://musicbrainz.org/ws/2/recording/" + str(best["id"]) + "?" + urlencode({"inc": "tags", "fmt": "json"})
        detail = _musicbrainz_json(detail_url, headers)
        return [str(item.get("name") or "").lower() for item in (detail.get("tags") or []) if item.get("name")]
    except Exception as exc:
        log.info("MusicBrainz track genre lookup unavailable: %s", exc)
        return []


def _classify_track_tags(tags):
    words = set()
    for tag in tags:
        words.update(re.findall(r"[a-z0-9]+", str(tag).lower()))
    if "uptempo" in words:
        return "uptempo"
    if "jumpstyle" in words or "hardstyle" in words or "frenchcore" in words:
        return "jumpstyle"
    if "phonk" in words or ("drift" in words and "phonk" in words):
        return "phonk"
    if "hardcore" in words or "gabber" in words or "speedcore" in words or "terrorcore" in words:
        return "hardcore"
    return None


def _get_radio_track_info(station_uuid: str):
    now = datetime.now(timezone.utc).timestamp()
    cached = _RADIO_TRACK_CACHE.get(station_uuid)
    if cached and now - cached[0] < 8:
        return cached[1]
    try:
        station_url = "https://de1.api.radio-browser.info/json/stations/byuuid/" + station_uuid
        request = urllib.request.Request(station_url, headers={"User-Agent": "TOKYONIX-CASINO/1.0", "Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=4) as response:
            rows = json.loads(response.read(200000).decode("utf-8", "replace"))
        station = rows[0] if isinstance(rows, list) and rows else None
        if not station or not station.get("url_resolved"):
            result = {"status": "unavailable", "message": "Не удалось получить поток станции."}
        else:
            track = _read_icy_track(str(station["url_resolved"]))
            if not track:
                result = {"status": "unavailable", "message": "Станция не передаёт метаданные текущего трека."}
            else:
                tags = _lookup_musicbrainz_tags(track)
                result = {
                    "status": "ok",
                    "title": track["title"],
                    "artist": track["artist"],
                    "genre": _classify_track_tags(tags),
                    "tags": tags[:8],
                    "message": "Трек получен из эфира; жанр определён по музыкальным тегам." if tags else "Трек получен из эфира, но жанровые теги для него не найдены.",
                }
    except Exception as exc:
        log.info("Radio track lookup failed: %s", exc)
        result = {"status": "unavailable", "message": "Сейчас не удалось проверить трек станции."}
    if result.get("status") == "ok":
        _RADIO_TRACK_CACHE[station_uuid] = (now, result)
    else:
        _RADIO_TRACK_CACHE.pop(station_uuid, None)
    return result


@app.post("/api/radio/track")
async def radio_track_info(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    station_uuid = str(body.get("stationuuid") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f-]{36}", station_uuid):
        raise HTTPException(400, "Некорректный идентификатор радиостанции")
    return await asyncio.to_thread(_get_radio_track_info, station_uuid)


@app.post("/api/login")
async def login(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request, allow_deleted=True, allow_restricted=True)
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    async with pool.acquire() as db:
        await db.execute("""INSERT INTO players (telegram_id, username, first_name)
            VALUES ($1,$2,$3) ON CONFLICT (telegram_id) DO UPDATE
            SET username=EXCLUDED.username, first_name=EXCLUDED.first_name, last_seen=NOW()
            WHERE players.is_deleted=FALSE""",
            telegram_id, user.get("username"), user.get("first_name") or "Игрок")
        row = await db.fetchrow("SELECT telegram_id, player_id, username, first_name, gold, xp, level, is_vip, is_deleted, is_banned, ban_reason, ban_until FROM players WHERE telegram_id=$1", telegram_id)
    deleted=bool(row["is_deleted"])
    banned=bool(row["is_banned"] and (not row["ban_until"] or row["ban_until"] > __import__("datetime").datetime.now(__import__("datetime").timezone.utc)))
    return {"player": {"id": row["player_id"], "telegram_id": row["telegram_id"], "username": row["username"], "first_name": row["first_name"], "gold": str(gold_to_int(row["gold"])), "xp": row["xp"], "level": min(MAX_PLAYER_LEVEL, int(row["level"])), "vip": row["is_vip"]}, "is_admin": bool(ADMIN_TELEGRAM_ID and str(telegram_id) == ADMIN_TELEGRAM_ID), "account_deleted":deleted,"banned":banned,"ban_reason":row["ban_reason"],"ban_until":row["ban_until"].isoformat() if row["ban_until"] else None}


SYMBOLS = ["🍒", "🍋", "🍇", "🔔", "💎", "7️⃣"]
MULTIPLIERS = {"🍒": 3, "🍋": 4, "🍇": 5, "🔔": 8, "💎": 15, "7️⃣": 30}
WEIGHTS = [32, 27, 20, 12, 7, 2]


@app.post("/api/slots/play")
async def play_slots(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    try:
        bet = int(body.get("bet", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Ставка должна быть числом")
    min_bet = int(await runtime_setting("min_bet", str(MIN_BET)))
    max_bet = int(await runtime_setting("max_bet", str(MAX_BET)))
    if (await runtime_setting("game_slots_enabled", "true")).lower() != "true":
        raise HTTPException(403, "Слоты временно отключены администрацией")
    if bet < min_bet or bet > max_bet:
        raise HTTPException(400, f"Ставка должна быть от {min_bet} до {max_bet:,} GOLD".replace(",", " "))
    request_id = str(body.get("requestId", ""))
    if len(request_id) < 12 or len(request_id) > 80:
        raise HTTPException(400, "Некорректный идентификатор игры")
    async with pool.acquire() as db:
        async with db.transaction():
            previous = await db.fetchrow("""SELECT bet, symbols, multiplier, payout, net, balance_after
                FROM slot_games WHERE request_id=$1 AND telegram_id=$2""", request_id, telegram_id)
            if previous:
                return {"bet": gold_to_int(previous["bet"]), "symbols": json.loads(previous["symbols"]),
                    "multiplier": gold_to_int(previous["multiplier"]), "payout": gold_to_int(previous["payout"]),
                    "net": gold_to_int(previous["net"]), "balance": str(gold_to_int(previous["balance_after"])), "duplicate": True}
            player = await db.fetchrow("SELECT gold,xp,level FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            current_balance = gold_to_int(player["gold"])
            if current_balance < bet:
                raise HTTPException(400, "Недостаточно GOLD для этой ставки")
            symbols = secrets.SystemRandom().choices(SYMBOLS, weights=WEIGHTS, k=3)
            multiplier = MULTIPLIERS[symbols[0]] if symbols[0] == symbols[1] == symbols[2] else 0
            payout = bet * multiplier
            net = payout - bet
            base_balance = current_balance + net
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'game',$2,$3,$4,$5) ON CONFLICT (reference_id) DO NOTHING""",
                telegram_id,str(net),"G"+str(base_balance),"Слоты · ставка "+str(bet),"slot:"+request_id)
            progress = await apply_xp_progress(db, telegram_id, player, base_balance, 1)
            balance = progress["balance"]
            await db.execute("""INSERT INTO slot_games
                (request_id, telegram_id, bet, symbols, multiplier, payout, net, balance_after)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8)""",
                request_id, telegram_id, str(bet), json.dumps(symbols, ensure_ascii=False),
                str(multiplier), str(payout), str(net), "G" + str(balance))
    return {"bet": bet, "symbols": symbols, "multiplier": multiplier, "payout": payout, "net": net,
        "balance": str(balance), "xp": progress["xp"], "level": progress["level"],
        "level_rewards": progress["level_rewards"], "duplicate": False}


def draw_card():
    rank = secrets.choice(["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"])
    return {"rank": rank, "value": 11 if rank == "A" else (10 if rank in ("J", "Q", "K") else int(rank))}


def hand_value(cards):
    total = sum(c["value"] for c in cards)
    aces = sum(1 for c in cards if c["rank"] == "A")
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def resolve_game(game, choice):
    rng = secrets.SystemRandom()
    if game == "roulette":
        if choice not in ("red", "black", "green") and not (choice.isdigit() and 0 <= int(choice) <= 36):
            raise HTTPException(400, "Выбери цвет или число от 0 до 36")
        number = rng.randrange(37)
        red_numbers = {1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36}
        color = "green" if number == 0 else ("red" if number in red_numbers else "black")
        win = (choice == color) if choice in ("red", "black", "green") else (choice.isdigit() and int(choice) == number)
        multiplier = 36 if choice.isdigit() else (14 if choice == "green" else 2)
        return {"number": number, "color": color, "label": f"{number} · {color.upper()}", "win": win, "multiplier": multiplier if win else 0}, (multiplier if win else 0)
    if game == "dice":
        if choice not in ("low", "high"):
            raise HTTPException(400, "Выбери 1–3 или 4–6")
        roll = rng.randint(1, 6)
        win = (roll <= 3) if choice == "low" else (roll >= 4)
        return {"roll": roll, "label": f"🎲 Выпало {roll}", "win": win, "multiplier": 2 if win else 0}, (2 if win else 0)
    if game == "coin":
        if choice not in ("heads", "tails"):
            raise HTTPException(400, "Выбери орла или решку")
        side = rng.choice(["heads", "tails"])
        win = side == choice
        return {"side": side, "label": "🪙 " + ("ОРЁЛ" if side == "heads" else "РЕШКА"), "win": win, "multiplier": 2 if win else 0}, (2 if win else 0)
    if game == "blackjack":
        player = [draw_card(), draw_card()]
        dealer = [draw_card(), draw_card()]
        player_total = hand_value(player)
        dealer_total = hand_value(dealer)
        natural = player_total == 21
        while player_total < 17:
            player.append(draw_card())
            player_total = hand_value(player)
        while dealer_total < 17:
            dealer.append(draw_card())
            dealer_total = hand_value(dealer)
        if player_total > 21:
            outcome, multiplier = "loss", 0
        elif dealer_total > 21 or player_total > dealer_total:
            outcome, multiplier = "win", (2.5 if natural else 2)
        elif player_total == dealer_total:
            outcome, multiplier = "push", 1
        else:
            outcome, multiplier = "loss", 0
        return {"player": [c["rank"] for c in player], "dealer": [c["rank"] for c in dealer], "player_total": player_total, "dealer_total": dealer_total, "outcome": outcome, "label": f"Твои {player_total} · дилер {dealer_total}", "multiplier": multiplier}, multiplier
    raise HTTPException(400, "Неизвестная игра")


@app.post("/api/games/play")
async def play_game(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    game = str(body.get("game", ""))
    choice = str(body.get("choice", ""))
    try:
        bet = int(body.get("bet", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Ставка должна быть числом")
    min_bet = int(await runtime_setting("min_bet", str(MIN_BET)))
    max_bet = int(await runtime_setting("max_bet", str(MAX_BET)))
    game_setting_key = {"roulette":"game_roulette_enabled","blackjack":"game_blackjack_enabled","dice":"game_dice_enabled","coin":"game_coin_enabled","crash":"game_crash_enabled"}.get(game, "")
    if game_setting_key and (await runtime_setting(game_setting_key, "true")).lower() != "true":
        raise HTTPException(403, "Эта игра временно отключена администрацией")
    if bet < min_bet or bet > max_bet:
        raise HTTPException(400, f"Ставка должна быть от {min_bet} до {max_bet:,} GOLD".replace(",", " "))
    request_id = str(body.get("requestId", ""))
    if len(request_id) < 12 or len(request_id) > 80:
        raise HTTPException(400, "Некорректный идентификатор игры")
    if game not in ("roulette", "dice", "coin", "blackjack"):
        raise HTTPException(400, "Неизвестная игра")
    async with pool.acquire() as db:
        async with db.transaction():
            previous = await db.fetchrow("""SELECT game, bet, choice, result_json, payout, net, balance_after
                FROM casino_games WHERE request_id=$1 AND telegram_id=$2""", request_id, telegram_id)
            if previous:
                return {"game": previous["game"], "bet": gold_to_int(previous["bet"]), "choice": previous["choice"],
                    "result": json.loads(previous["result_json"]), "payout": gold_to_int(previous["payout"]),
                    "net": gold_to_int(previous["net"]), "balance": str(gold_to_int(previous["balance_after"])), "duplicate": True}
            player = await db.fetchrow("SELECT gold,xp,level FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            current_balance = gold_to_int(player["gold"])
            if current_balance < bet:
                raise HTTPException(400, "Недостаточно GOLD для этой ставки")
            result, multiplier = resolve_game(game, choice)
            payout = int(bet * multiplier)
            net = payout - bet
            base_balance = current_balance + net
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'game',$2,$3,$4,$5) ON CONFLICT (reference_id) DO NOTHING""",
                telegram_id,str(net),"G"+str(base_balance),game+" · ставка "+str(bet),"game:"+request_id)
            progress = await apply_xp_progress(db, telegram_id, player, base_balance, 1)
            balance = progress["balance"]
            await db.execute("""INSERT INTO casino_games
                (request_id, telegram_id, game, bet, choice, result_json, payout, net, balance_after)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
                request_id, telegram_id, game, str(bet), choice, json.dumps(result, ensure_ascii=False),
                str(payout), str(net), "G" + str(balance))
    return {"game": game, "bet": bet, "choice": choice, "result": result, "payout": payout, "net": net,
        "balance": str(balance), "xp": progress["xp"], "level": progress["level"],
        "level_rewards": progress["level_rewards"], "duplicate": False}





CRASH_GROWTH_RATE = 0.12
CRASH_BETTING_SECONDS = 6
CRASH_ADVISORY_LOCK = 781234567890


def crash_multiplier(started_at, now):
    elapsed = max(0.0, (now - started_at).total_seconds())
    return round(math.exp(elapsed * CRASH_GROWTH_RATE), 2)


async def advance_crash_round(db):
    """Lock and advance the shared round; outcomes use PostgreSQL time."""
    await db.execute("SELECT pg_advisory_xact_lock($1)", CRASH_ADVISORY_LOCK)
    now = await db.fetchval("SELECT clock_timestamp()")
    current = await db.fetchrow("SELECT * FROM crash_rounds ORDER BY id DESC LIMIT 1 FOR UPDATE")
    if not current or current["status"] == "crashed":
        random_value = secrets.randbelow(990001) / 1000000
        crash_at = max(1.0, round(0.99 / (1 - random_value), 2))
        return await db.fetchrow("""INSERT INTO crash_rounds(status,betting_ends_at,crash_at)
            VALUES('betting',clock_timestamp()+($1 * INTERVAL '1 second'),$2) RETURNING *""",
            CRASH_BETTING_SECONDS, str(crash_at))
    if current["status"] == "betting" and now >= current["betting_ends_at"]:
        current = await db.fetchrow("""UPDATE crash_rounds SET status='running',started_at=betting_ends_at
            WHERE id=$1 RETURNING *""", current["id"])
    if current["status"] == "running":
        crash_seconds = math.log(max(1.0, float(current["crash_at"]))) / CRASH_GROWTH_RATE
        if now >= current["started_at"] + timedelta(seconds=crash_seconds):
            current = await db.fetchrow("""UPDATE crash_rounds SET status='crashed',crashed_at=clock_timestamp()
                WHERE id=$1 RETURNING *""", current["id"])
            pending = await db.fetch("""SELECT * FROM crash_bets
                WHERE round_id=$1 AND status='pending' ORDER BY id FOR UPDATE""", current["id"])
            for wager in pending:
                player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", wager["telegram_id"])
                balance = gold_to_int(player["gold"]) if player else 0
                result = {"crash_at": float(current["crash_at"]), "label": "Краш на x" + str(float(current["crash_at"]))}
                await db.execute("""INSERT INTO casino_games
                    (request_id,telegram_id,game,bet,choice,result_json,payout,net,balance_after)
                    VALUES($1,$2,'crash',$3,'lost',$4,'0',$5,$6)
                    ON CONFLICT(request_id) DO NOTHING""",
                    "crash:" + wager["request_id"], wager["telegram_id"], wager["bet"],
                    json.dumps(result, ensure_ascii=False), "-" + str(gold_to_int(wager["bet"])), "G" + str(balance))
                await db.execute("""UPDATE crash_bets SET status='lost',payout='0',net=$1,balance_after=$2
                    WHERE id=$3 AND status='pending'""",
                    "-" + str(gold_to_int(wager["bet"])), "G" + str(balance), wager["id"])
    return current


@app.post("/api/crash/state")
async def crash_state(request: Request):
    _, telegram_id = await authenticated_user(request)
    if (await runtime_setting("game_crash_enabled", "true")).lower() != "true":
        raise HTTPException(403, "Crash временно отключён администрацией")
    async with pool.acquire() as db:
        # State polling is frequent. Avoid taking the global round-advance lock on
        # every poll; acquire it only when a round actually needs a transition.
        current = await db.fetchrow("SELECT * FROM crash_rounds ORDER BY id DESC LIMIT 1")
        now = await db.fetchval("SELECT clock_timestamp()")
        needs_advance = current is None or current["status"] == "crashed"
        if current and current["status"] == "betting":
            needs_advance = now >= current["betting_ends_at"]
        elif current and current["status"] == "running":
            crash_seconds = math.log(max(1.0, float(current["crash_at"]))) / CRASH_GROWTH_RATE
            needs_advance = now >= current["started_at"] + timedelta(seconds=crash_seconds)
        if needs_advance:
            async with db.transaction():
                current = await advance_crash_round(db)
                now = await db.fetchval("SELECT clock_timestamp()")
        wager = await db.fetchrow("SELECT * FROM crash_bets WHERE round_id=$1 AND telegram_id=$2",
            current["id"], telegram_id)
        player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1", telegram_id)
        multiplier = 1.0
        elapsed = 0.0
        if current["status"] == "running":
            elapsed = max(0.0, (now - current["started_at"]).total_seconds())
            multiplier = min(float(current["crash_at"]), crash_multiplier(current["started_at"], now))
        remaining = max(0.0, (current["betting_ends_at"] - now).total_seconds()) if current["status"] == "betting" else 0.0
        return {"round_id": current["id"], "status": current["status"],
            "betting_remaining": round(remaining, 2), "multiplier": multiplier,
            "elapsed": round(elapsed, 2),
            "crash_at": float(current["crash_at"]) if current["status"] == "crashed" else None,
            "bet": ({"status": wager["status"], "amount": gold_to_int(wager["bet"]),
                "payout": gold_to_int(wager["payout"]), "net": gold_to_int(wager["net"]),
                "cashout_multiplier": float(wager["cashout_multiplier"]) if wager["cashout_multiplier"] else None}
                if wager else None),
            "balance": str(gold_to_int(player["gold"])) if player else "0"}


@app.post("/api/crash/bet")
async def crash_place_bet(request: Request):
    body, telegram_id = await authenticated_user(request)
    if (await runtime_setting("game_crash_enabled", "true")).lower() != "true":
        raise HTTPException(403, "Crash временно отключён администрацией")
    try:
        bet = int(body.get("bet", 0))
        request_id = str(body.get("requestId", ""))
    except (TypeError, ValueError):
        raise HTTPException(400, "Проверь размер ставки")
    min_bet = 1
    max_bet = int(await runtime_setting("max_bet", str(MAX_BET)))
    if bet < min_bet or bet > max_bet:
        raise HTTPException(400, f"Ставка должна быть от {min_bet} до {max_bet:,} GOLD".replace(",", " "))
    if len(request_id) < 12 or len(request_id) > 80:
        raise HTTPException(400, "Некорректный идентификатор ставки")
    async with pool.acquire() as db:
        async with db.transaction():
            current = await advance_crash_round(db)
            previous = await db.fetchrow("SELECT * FROM crash_bets WHERE request_id=$1 AND telegram_id=$2", request_id, telegram_id)
            if previous:
                player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1", telegram_id)
                return {"round_id": previous["round_id"], "bet": gold_to_int(previous["bet"]), "balance": str(gold_to_int(player["gold"])), "duplicate": True}
            if current["status"] != "betting":
                raise HTTPException(409, "Приём ставок на этот раунд уже закрыт")
            existing = await db.fetchrow("SELECT id FROM crash_bets WHERE round_id=$1 AND telegram_id=$2", current["id"], telegram_id)
            if existing:
                raise HTTPException(409, "Ты уже сделал ставку в этом раунде")
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Профиль не найден")
            balance = gold_to_int(player["gold"])
            if balance < bet:
                raise HTTPException(400, "Недостаточно GOLD")
            new_balance = balance - bet
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G" + str(new_balance), telegram_id)
            await db.execute("""INSERT INTO crash_bets(round_id,telegram_id,request_id,bet)
                VALUES($1,$2,$3,$4)""", current["id"], telegram_id, request_id, str(bet))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'game',$2,$3,$4,$5) ON CONFLICT(reference_id) DO NOTHING""",
                telegram_id, "-" + str(bet), "G" + str(new_balance), "Crash · ставка в раунде #" + str(current["id"]), "crash-bet:" + request_id)
            return {"round_id": current["id"], "bet": bet, "balance": str(new_balance), "duplicate": False}


@app.post("/api/crash/cashout")
async def crash_cashout(request: Request):
    # Timestamp the request before authentication, pool acquisition, or SQL work.
    # This prevents database/network processing time from turning an on-time click
    # into a late cashout.
    request_received_at = datetime.now(timezone.utc)
    body, telegram_id = await authenticated_user(request)
    try:
        round_id = int(body.get("roundId", 0))
        click_elapsed = float(body.get("clickElapsed", -1))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный раунд")
    if not math.isfinite(click_elapsed) or click_elapsed < 0:
        raise HTTPException(400, "Некорректное время нажатия")
    async with pool.acquire() as db:
        async with db.transaction():
            round_row = await db.fetchrow("SELECT * FROM crash_rounds WHERE id=$1", round_id)
            if not round_row:
                raise HTTPException(404, "Раунд не найден")
            wager = await db.fetchrow(
                "SELECT * FROM crash_bets WHERE round_id=$1 AND telegram_id=$2 FOR UPDATE",
                round_id, telegram_id)
            if not wager:
                raise HTTPException(404, "Ставка в этом раунде не найдена")
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            balance = gold_to_int(player["gold"]) if player else 0
            if wager["status"] == "cashed_out":
                return {"status": "cashed_out", "multiplier": float(wager["cashout_multiplier"]),
                    "payout": gold_to_int(wager["payout"]), "net": gold_to_int(wager["net"]),
                    "balance": str(balance), "duplicate": True}
            if wager["status"] not in ("pending", "lost") or not round_row["started_at"]:
                raise HTTPException(409, "Вывод уже недоступен в этом раунде")
            crash_seconds = math.log(max(1.0, float(round_row["crash_at"]))) / CRASH_GROWTH_RATE
            server_elapsed = max(0.0, (request_received_at - round_row["started_at"]).total_seconds())
            # The browser timestamps the physical click against the last server
            # state anchor. This preserves an on-time click across mobile/network
            # latency, while rejecting client timestamps that are in the future.
            if click_elapsed > server_elapsed + 0.35:
                raise HTTPException(409, "Некорректное время нажатия")
            if click_elapsed >= crash_seconds:
                raise HTTPException(409, "Слишком поздно — раунд уже закончился")
            click_at = round_row["started_at"] + timedelta(seconds=click_elapsed)
            multiplier = min(float(round_row["crash_at"]),
                crash_multiplier(round_row["started_at"], click_at))
            payout = int(gold_to_int(wager["bet"]) * multiplier)
            net = payout - gold_to_int(wager["bet"])
            new_balance = balance + payout
            result = {"cashout_at": multiplier, "label": "Успешный вывод на x" + str(multiplier)}
            updated = await db.fetchrow("""UPDATE crash_bets SET status='cashed_out',payout=$1,net=$2,
                cashout_multiplier=$3,balance_after=$4 WHERE id=$5 AND status IN ('pending','lost')
                RETURNING id""",
                str(payout), str(net), str(multiplier), "G" + str(new_balance), wager["id"])
            if not updated:
                raise HTTPException(409, "Ставка уже обработана")
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2",
                "G" + str(new_balance), telegram_id)
            await db.execute("""INSERT INTO casino_games
                (request_id,telegram_id,game,bet,choice,result_json,payout,net,balance_after)
                VALUES($1,$2,'crash',$3,$4,$5,$6,$7,$8)
                ON CONFLICT(request_id) DO UPDATE SET choice=EXCLUDED.choice,
                    result_json=EXCLUDED.result_json,payout=EXCLUDED.payout,
                    net=EXCLUDED.net,balance_after=EXCLUDED.balance_after""",
                "crash:" + wager["request_id"], telegram_id, wager["bet"], str(multiplier),
                json.dumps(result, ensure_ascii=False), str(payout), str(net), "G" + str(new_balance))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'game',$2,$3,$4,$5) ON CONFLICT(reference_id) DO NOTHING""",
                telegram_id, str(payout), "G" + str(new_balance), "Crash · вывод x" + str(multiplier),
                "crash-payout:" + wager["request_id"])
            return {"status": "cashed_out", "multiplier": multiplier, "payout": payout,
                "net": net, "balance": str(new_balance), "duplicate": False}

@app.post("/api/crash/play")
async def play_crash_legacy(request: Request):
    raise HTTPException(410, "Crash теперь работает через общие раунды: используй новый интерфейс.")


@app.post("/api/games/history")
async def games_history(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT game, bet, result_json, payout, net, created_at
            FROM casino_games WHERE telegram_id=$1 ORDER BY id DESC LIMIT 20""", telegram_id)
    return {"games": [{"game": r["game"], "bet": gold_to_int(r["bet"]), "result": json.loads(r["result_json"]),
        "payout": gold_to_int(r["payout"]), "net": gold_to_int(r["net"]), "created_at": r["created_at"].isoformat()} for r in rows]}


@app.post("/api/slots/history")
async def slots_history(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT bet, symbols, multiplier, payout, net, created_at
            FROM slot_games WHERE telegram_id=$1 ORDER BY id DESC LIMIT 10""", telegram_id)
    return {"games": [{"bet": gold_to_int(r["bet"]), "symbols": json.loads(r["symbols"]),
        "multiplier": gold_to_int(r["multiplier"]), "payout": gold_to_int(r["payout"]),
        "net": gold_to_int(r["net"]), "created_at": r["created_at"].isoformat()} for r in rows]}




DAILY_REWARD = 1000

@app.post("/api/daily/claim")
async def claim_daily_reward(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        async with db.transaction():
            # Read player, VIP, reward setting and today's claim in one round trip.
            player = await db.fetchrow("""SELECT p.gold,p.xp,p.level,p.is_vip,
                    (NOW() AT TIME ZONE 'UTC')::date AS claim_date,
                    (SELECT amount FROM daily_claims d
                     WHERE d.telegram_id=p.telegram_id
                       AND d.claim_date=(NOW() AT TIME ZONE 'UTC')::date) AS claimed_amount,
                    (SELECT value FROM runtime_settings WHERE key='daily_reward') AS configured_reward
                FROM players p WHERE p.telegram_id=$1 FOR UPDATE OF p""", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            if player["claimed_amount"] is not None:
                return {"claimed": False, "amount": gold_to_int(player["claimed_amount"]),
                    "balance": str(gold_to_int(player["gold"])),
                    "message": "Ежедневная награда уже получена сегодня"}
            is_vip = bool(player["is_vip"])
            amount = int(player["configured_reward"] or DAILY_REWARD)
            if is_vip:
                amount *= 2
            today = player["claim_date"]
            base_balance = gold_to_int(player["gold"]) + amount
            await db.execute("INSERT INTO daily_claims (telegram_id,claim_date,amount) VALUES ($1,$2,$3)",
                telegram_id,today,str(amount))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'daily',$2,$3,'Ежедневная награда',$4)""",
                telegram_id,str(amount),"G"+str(base_balance),"daily:"+str(telegram_id)+":"+str(today))
            progress = await apply_xp_progress(db, telegram_id, player, base_balance, 10 if is_vip else 5)
            balance = progress["balance"]
    return {"claimed": True, "amount": amount, "balance": str(balance), "xp": progress["xp"],
        "level": progress["level"], "level_rewards": progress["level_rewards"], "message": "Ежедневная награда начислена"}

@app.post("/api/profile/stats")
async def profile_stats(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        if str(telegram_id) == OWNER_TELEGRAM_ID:
            developer_prefix_id = await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Разработчик' ORDER BY id LIMIT 1")
            if developer_prefix_id:
                await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING",telegram_id,developer_prefix_id)
                await db.execute("UPDATE players SET profile_prefix_item_id=$1 WHERE telegram_id=$2",developer_prefix_id,telegram_id)
        else:
            is_admin_role = await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)",telegram_id)
            if is_admin_role:
                admin_prefix_id = await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1")
                if admin_prefix_id:
                    await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING",telegram_id,admin_prefix_id)
                    await db.execute("UPDATE players SET profile_prefix_item_id=$1 WHERE telegram_id=$2",admin_prefix_id,telegram_id)
        player = await db.fetchrow("""SELECT p.player_id,p.telegram_id,p.username,p.first_name,p.gold,p.xp,p.level,p.is_vip,p.avatar,p.profile_frame,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,p.created_at,
            CASE WHEN p.telegram_id::text=$2 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE((SELECT string_agg(et.title,' · ' ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),COALESCE(mi.effect_value,'')) END AS prefix_value,
            CASE WHEN p.telegram_id::text=$2 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' WHEN EXISTS(SELECT 1 FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id) THEN 'Префикс участника' ELSE COALESCE(mi.description,'') END AS prefix_description,
            deco.effect_value AS decoration_value,deco.image_url AS decoration_image_url
            FROM players p LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
            LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
            LEFT JOIN market_items deco ON deco.id=p.profile_decoration_item_id AND EXISTS(SELECT 1 FROM player_inventory di WHERE di.telegram_id=p.telegram_id AND di.item_id=deco.id)
            WHERE p.telegram_id=$1""", telegram_id, OWNER_TELEGRAM_ID)
        if not player:
            raise HTTPException(404, "Профиль не найден")
        slot = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(net::numeric),0) AS net FROM slot_games WHERE telegram_id=$1", telegram_id)
        other = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(net::numeric),0) AS net FROM casino_games WHERE telegram_id=$1", telegram_id)
        outcome = await db.fetchrow("""SELECT COUNT(*) FILTER (WHERE net::numeric < 0) AS losses,
            COALESCE(MAX(GREATEST(net::numeric,0)),0) AS biggest_win
            FROM (SELECT net FROM slot_games WHERE telegram_id=$1 UNION ALL
                  SELECT net FROM casino_games WHERE telegram_id=$1) g""", telegram_id)
        wins = await db.fetchval("SELECT COUNT(*) FROM (SELECT net FROM slot_games WHERE telegram_id=$1 UNION ALL SELECT net FROM casino_games WHERE telegram_id=$1) g WHERE net::numeric > 0", telegram_id)
        task_titles = await db.fetch("SELECT title FROM player_task_titles WHERE telegram_id=$1 ORDER BY created_at,title",telegram_id)
        equipped_titles = await db.fetch("SELECT title FROM player_equipped_titles WHERE telegram_id=$1 ORDER BY position,created_at",telegram_id)
    unlocked_titles = list(dict.fromkeys(str(r["title"]) for r in task_titles if r["title"]))
    if telegram_id == int(OWNER_TELEGRAM_ID) and "Разработчик" not in unlocked_titles:
        unlocked_titles.insert(0, "Разработчик")
    if player["is_vip"] and "VIP" not in unlocked_titles:
        unlocked_titles.append("VIP")
    title_list = [str(r["title"]) for r in equipped_titles if str(r["title"]) in unlocked_titles][:3]
    return {"player":{"id":player["player_id"],"username":player["username"],"first_name":player["first_name"],"gold":str(gold_to_int(player["gold"])),"xp":player["xp"],"level":player["level"],"vip":player["is_vip"],"avatar":player["avatar"],"frame":player["profile_frame"],"nickname_color":player["nickname_color"],"nickname_font":player["profile_nickname_font"],"nickname_effect":player["profile_nickname_effect"],"decoration_value":player["decoration_value"] or "","decoration_image_url":player["decoration_image_url"] or "","prefix":player["prefix_value"] or "","prefix_description":player["prefix_description"] or "","task_titles":title_list,"unlocked_titles":unlocked_titles,"created_at":player["created_at"].isoformat()},"stats":{"games":int(slot["games"])+int(other["games"]),"wins":int(wins),"losses":int(outcome["losses"]),"win_rate":round(int(wins)*100/(int(slot["games"])+int(other["games"])),1) if int(slot["games"])+int(other["games"]) else 0,"biggest_win":str(int(outcome["biggest_win"])),"wagered":str(int(slot["wagered"])+int(other["wagered"])),"net":str(int(slot["net"])+int(other["net"]))}}



@app.post("/api/profile/titles")
async def update_equipped_titles(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    raw_titles = body.get("titles", [])
    if not isinstance(raw_titles, list) or len(raw_titles) > 3 or any(not isinstance(t, str) for t in raw_titles):
        raise HTTPException(400, "Можно выбрать не более трёх префиксов")
    titles = list(dict.fromkeys(t.strip() for t in raw_titles if t.strip()))
    if len(titles) > 3:
        raise HTTPException(400, "Можно выбрать не более трёх титулов")
    async with pool.acquire() as db:
        async with db.transaction():
            rows = await db.fetch("SELECT title FROM player_task_titles WHERE telegram_id=$1", telegram_id)
            unlocked = {str(row["title"]) for row in rows if row["title"]}
            if str(telegram_id) == OWNER_TELEGRAM_ID:
                unlocked.add("Разработчик")
            is_vip = await db.fetchval("SELECT is_vip FROM players WHERE telegram_id=$1", telegram_id)
            if is_vip:
                unlocked.add("VIP")
            if any(title not in unlocked for title in titles):
                raise HTTPException(403, "Можно применять только открытые префиксы")
            await db.execute("DELETE FROM player_equipped_titles WHERE telegram_id=$1", telegram_id)
            for position, title in enumerate(titles):
                await db.execute("INSERT INTO player_equipped_titles(telegram_id,title,position) VALUES($1,$2,$3)",telegram_id,title,position)
            prefix_value = " · ".join(titles)
            prefix_description = "Префиксы участника" if titles else ""
            await db.execute("UPDATE players SET prefix_value=$1,prefix_description=$2 WHERE telegram_id=$3",prefix_value,prefix_description,telegram_id)
    return {"success":True,"titles":titles,"message":"Префиксы обновлены"}

@app.post("/api/player/profile")
async def public_player_profile(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, viewer_id = await authenticated_user(request)
    try:
        public_id = int(body.get("player_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный ID игрока")
    if public_id <= 0:
        raise HTTPException(400, "Некорректный ID игрока")
    async with pool.acquire() as db:
        player = await db.fetchrow("""SELECT p.player_id,p.username,p.first_name,p.xp,p.level,p.is_vip,p.avatar,p.profile_frame,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,p.created_at,
            CASE WHEN p.telegram_id::text=$2 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE((SELECT string_agg(et.title,' · ' ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),COALESCE(mi.effect_value,'')) END AS prefix_value,
            CASE WHEN p.telegram_id::text=$2 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' WHEN EXISTS(SELECT 1 FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id) THEN 'Префикс участника' ELSE COALESCE(mi.description,'') END AS prefix_description,
            deco.effect_value AS decoration_value,deco.image_url AS decoration_image_url
            FROM players p LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
            LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
            LEFT JOIN market_items deco ON deco.id=p.profile_decoration_item_id AND EXISTS(SELECT 1 FROM player_inventory di WHERE di.telegram_id=p.telegram_id AND di.item_id=deco.id) WHERE p.player_id=$1""", public_id, OWNER_TELEGRAM_ID)
        if not player:
            raise HTTPException(404, "Игрок не найден")
        target_telegram_id=await db.fetchval("SELECT telegram_id FROM players WHERE player_id=$1",public_id)
        task_title_rows=await db.fetch("SELECT title FROM player_task_titles WHERE telegram_id=$1 ORDER BY created_at,title",target_telegram_id)
        equipped_title_rows=await db.fetch("SELECT title FROM player_equipped_titles WHERE telegram_id=$1 ORDER BY position,created_at",target_telegram_id)
        tradable_rows=await db.fetch("""SELECT m.id,m.name,m.rarity,m.item_type,m.effect_value,m.image_url
            FROM player_inventory i JOIN market_items m ON m.id=i.item_id
            WHERE i.telegram_id=$1 AND m.tradable=TRUE
              AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
              AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
            ORDER BY i.acquired_at DESC""",target_telegram_id)
        totals = await db.fetchrow("""WITH all_games AS (
            SELECT bet::numeric AS bet, net::numeric AS net FROM slot_games WHERE telegram_id=(SELECT telegram_id FROM players WHERE player_id=$1)
            UNION ALL
            SELECT bet::numeric AS bet, net::numeric AS net FROM casino_games WHERE telegram_id=(SELECT telegram_id FROM players WHERE player_id=$1)
        )
        SELECT COUNT(*) AS games, COUNT(*) FILTER (WHERE net > 0) AS wins,
            COUNT(*) FILTER (WHERE net < 0) AS losses, COALESCE(SUM(bet),0) AS wagered,
            COALESCE(SUM(net),0) AS net, COALESCE(MAX(net),0) AS biggest_win FROM all_games""", public_id)
    games, wins = int(totals["games"]), int(totals["wins"])
    unlocked_public_titles=list(dict.fromkeys(str(row["title"]) for row in task_title_rows if row["title"]))
    if int(target_telegram_id) == int(OWNER_TELEGRAM_ID) and "Разработчик" not in unlocked_public_titles:
        unlocked_public_titles.insert(0,"Разработчик")
    if player["is_vip"] and "VIP" not in unlocked_public_titles:
        unlocked_public_titles.append("VIP")
    public_titles=[str(row["title"]) for row in equipped_title_rows if str(row["title"]) in unlocked_public_titles][:3]
    return {"can_trade":viewer_id != target_telegram_id,
        "player":{"id":int(player["player_id"]),"username":player["username"],
        "first_name":player["first_name"] or "Игрок","xp":int(player["xp"]),
        "level":int(player["level"]),"vip":bool(player["is_vip"]),
        "avatar":player["avatar"],"frame":player["profile_frame"],"nickname_color":player["nickname_color"],"nickname_font":player["profile_nickname_font"],"nickname_effect":player["profile_nickname_effect"],
        "decoration_value":player["decoration_value"] or "","decoration_image_url":player["decoration_image_url"] or "",
        "prefix":player["prefix_value"] or "","prefix_description":player["prefix_description"] or "",
        "task_titles":public_titles,"unlocked_titles":unlocked_public_titles,"created_at":player["created_at"].isoformat()},
        "tradable_items":[{"id":int(r["id"]),"name":r["name"],"rarity":r["rarity"],"type":r["item_type"],
            "effect_value":r["effect_value"],"image_url":r["image_url"]} for r in tradable_rows],
        "stats":{"games":games,"wins":wins,"losses":int(totals["losses"]),
        "win_rate":round(wins*100/games,1) if games else 0,
        "wagered":str(int(totals["wagered"])),"net":str(int(totals["net"])),
        "biggest_win":str(int(totals["biggest_win"]))}}

@app.post("/api/balance")
async def balance_snapshot(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        row = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1", telegram_id)
    if not row:
        raise HTTPException(404, "Профиль не найден")
    return {"balance": str(gold_to_int(row["gold"]))}


@app.post("/api/transactions")
async def transaction_history(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        rows = await db.fetch("SELECT kind,amount,balance_after,description,created_at FROM transactions WHERE telegram_id=$1 ORDER BY id DESC LIMIT 50", telegram_id)
    return {"transactions":[{"kind":r["kind"],"amount":gold_to_int(r["amount"]),"balance":str(gold_to_int(r["balance_after"])),"description":r["description"],"created_at":r["created_at"].isoformat()} for r in rows]}

@app.post("/api/leaderboard")
async def leaderboard(request: Request):
    body, telegram_id = await authenticated_user(request)
    record_type=str(body.get("record_type","gold"))
    columns={"gold":"r.gold_balance","level":"p.level"}
    if record_type not in columns: raise HTTPException(400,"Неизвестный тип рекорда")
    column=columns[record_type]
    async with pool.acquire() as db:
        await db.execute("""WITH game_totals AS (
            SELECT telegram_id,COUNT(*) AS games,COUNT(*) FILTER (WHERE net::numeric>0) AS wins,
                COALESCE(MAX(net::numeric),0) AS biggest_win
            FROM (SELECT telegram_id,net FROM slot_games UNION ALL SELECT telegram_id,net FROM casino_games) g
            GROUP BY telegram_id
        )
        INSERT INTO player_records(telegram_id,gold_balance,games_played,wins,biggest_win,updated_at)
        SELECT p.telegram_id,substring(p.gold from 2)::numeric,COALESCE(g.games,0),COALESCE(g.wins,0),COALESCE(g.biggest_win,0),NOW()
        FROM players p LEFT JOIN game_totals g ON g.telegram_id=p.telegram_id WHERE p.is_deleted=FALSE
        ON CONFLICT(telegram_id) DO UPDATE SET gold_balance=EXCLUDED.gold_balance,games_played=EXCLUDED.games_played,
            wins=EXCLUDED.wins,biggest_win=EXCLUDED.biggest_win,updated_at=NOW()""")
        rows=await db.fetch(f"""SELECT p.player_id,p.username,p.first_name,p.level,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,r.gold_balance,r.biggest_win,r.wins,r.games_played,
            CASE WHEN p.telegram_id::text=$1 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE((SELECT string_agg(et.title,' · ' ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),COALESCE(mi.effect_value,'')) END AS prefix_value,
            CASE WHEN p.telegram_id::text=$1 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' ELSE COALESCE(mi.description,'') END AS prefix_description
            FROM player_records r JOIN players p ON p.telegram_id=r.telegram_id
            LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
            LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
            WHERE p.is_deleted=FALSE ORDER BY {column} DESC,p.xp DESC LIMIT 10""",OWNER_TELEGRAM_ID)
        if record_type == "level":
            place=await db.fetchval("""SELECT COUNT(*)+1 FROM players p WHERE p.is_deleted=FALSE
                AND (p.level>(SELECT level FROM players WHERE telegram_id=$1)
                  OR (p.level=(SELECT level FROM players WHERE telegram_id=$1) AND p.xp>(SELECT xp FROM players WHERE telegram_id=$1)))""",telegram_id)
        else:
            place=await db.fetchval("""SELECT COUNT(*)+1 FROM player_records r JOIN players p ON p.telegram_id=r.telegram_id
                WHERE p.is_deleted=FALSE AND r.gold_balance>(SELECT gold_balance FROM player_records WHERE telegram_id=$1)""",telegram_id)
    labels={"gold":"GOLD на балансе","level":"Топ по уровню"}
    return {"record_type":record_type,"record_label":labels[record_type],"players":[
        {"id":r["player_id"],"username":r["username"],"first_name":r["first_name"],"level":r["level"],
         "prefix":r["prefix_value"] or "","prefix_description":r["prefix_description"] or "","nickname_color":r["nickname_color"] or "","nickname_font":r["profile_nickname_font"] or "default","nickname_effect":r["profile_nickname_effect"] or "",
         "gold":str(int(r["gold_balance"])),"value":str(int(r["gold_balance"]) if record_type=="gold" else int(r["level"]))} for r in rows],"place":int(place)}


@app.post("/api/progress")
async def progress_status(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        # Collect all-time, daily and weekly game counters in one aggregate query.
        stats = await db.fetchrow("""WITH game_rows AS (
                SELECT created_at, net::numeric AS net, bet::numeric AS bet
                FROM slot_games WHERE telegram_id=$1
                UNION ALL
                SELECT created_at, net::numeric AS net, bet::numeric AS bet
                FROM casino_games WHERE telegram_id=$1
            )
            SELECT
                COUNT(*)::bigint AS total_games,
                COUNT(*) FILTER (WHERE net>0)::bigint AS total_wins,
                COALESCE(SUM(bet),0)::numeric AS total_wagered,
                COUNT(*) FILTER (WHERE created_at >= (NOW() AT TIME ZONE 'UTC')::date)::bigint AS daily_games,
                COUNT(*) FILTER (WHERE net>0 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date)::bigint AS daily_wins,
                COALESCE(SUM(bet) FILTER (WHERE created_at >= (NOW() AT TIME ZONE 'UTC')::date),0)::numeric AS daily_wagered,
                COUNT(*) FILTER (WHERE created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC'))::bigint AS weekly_games,
                COUNT(*) FILTER (WHERE net>0 AND created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC'))::bigint AS weekly_wins,
                COALESCE(SUM(bet) FILTER (WHERE created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC')),0)::numeric AS weekly_wagered
            FROM game_rows""", telegram_id)
        player = await db.fetchrow("""SELECT gold,xp,level,
                (NOW() AT TIME ZONE 'UTC')::date AS today,
                date_trunc('week',NOW() AT TIME ZONE 'UTC')::date AS week_start,
                EXISTS(SELECT 1 FROM daily_claims d WHERE d.telegram_id=$1
                    AND d.claim_date=(NOW() AT TIME ZONE 'UTC')::date) AS daily_reward_claimed
            FROM players WHERE telegram_id=$1""", telegram_id)
        if not player:
            raise HTTPException(404, "Профиль не найден")
        claims = await db.fetch("SELECT reward_key,claim_date FROM progress_claims WHERE telegram_id=$1",telegram_id)
    today=player["today"]
    week_start=player["week_start"]
    claimed={(r["reward_key"],str(r["claim_date"])) for r in claims}
    metric_values={
        ("permanent","games"):int(stats["total_games"]),
        ("permanent","wins"):int(stats["total_wins"]),
        ("permanent","wagered"):int(stats["total_wagered"]),
        ("daily","games"):int(stats["daily_games"]),
        ("daily","wins"):int(stats["daily_wins"]),
        ("daily","wagered"):int(stats["daily_wagered"]),
        ("weekly","games"):int(stats["weekly_games"]),
        ("weekly","wins"):int(stats["weekly_wins"]),
        ("weekly","wagered"):int(stats["weekly_wagered"]),
        ("permanent","level"):int(player["level"]),
        ("daily","daily_reward"):1 if player["daily_reward_claimed"] else 0,
    }
    definitions = {
        "first_game":("permanent","Первый запуск","Сыграй первую игру","games",1,0,25,""),
        "games_10":("permanent","Игрок","Сыграй 10 игр","games",10,0,50,""),
        "wins_5":("permanent","Везунчик","Одержи 5 побед","wins",5,0,75,""),
        "wagered_10000":("permanent","Большая игра","Поставь суммарно 10 000 GOLD","wagered",10000,0,100,""),
        "level_5":("permanent","Опытный игрок","Достигни 5 уровня","level",5,0,100,""),
        "w_a_games_20":("weekly","Неделя в игре","Сыграй 20 игр за неделю","games",20,500,0,""),
        "w_a_wins_5":("weekly","Неделя побед","Одержи 5 побед за неделю","wins",5,700,0,""),
        "w_a_wager_5000":("weekly","Большой оборот","Поставь 5 000 GOLD за неделю","wagered",5000,900,0,""),
        "d_t_play_3":("daily","Три раунда","Сделай 3 ставки сегодня","games",3,150,0,""),
        "d_t_win_1":("daily","Поймай выигрыш","Получи хотя бы один выигрыш сегодня","wins",1,200,0,""),
        "d_t_wager_1000":("daily","Активный день","Поставь 1 000 GOLD сегодня","wagered",1000,250,0,""),
        "d_t_daily_reward":("daily","Забери подарок","Получи ежедневную награду","daily_reward",1,100,0,""),
        "w_t_play_10":("weekly","Игровая неделя","Сыграй 10 раз за неделю","games",10,350,0,""),
        "w_t_win_3":("weekly","Три победы","Одержи 3 победы за неделю","wins",3,450,0,""),
        "w_t_wager_3000":("weekly","Недельный оборот","Поставь 3 000 GOLD за неделю","wagered",3000,550,0,""),
        "p_t_play_50":("permanent","Постоянный игрок","Сыграй 50 игр за всё время","games",50,0,150,""),
        "p_t_win_25":("permanent","Серия побед","Одержи 25 побед за всё время","wins",25,0,200,""),
        "p_t_wager_50000":("permanent","Крупный игрок","Поставь 50 000 GOLD за всё время","wagered",50000,0,250,""),
        "p_t_games_100":("permanent","Сотня раундов","Сыграй 100 игр за всё время","games",100,2000,300,"Титул «Активный игрок»"),
        "p_t_wins_50":("permanent","Пятьдесят побед","Одержи 50 побед за всё время","wins",50,3000,400,"Титул «Везунчик»"),
        "p_t_wager_250000":("permanent","Большой оборот","Поставь суммарно 250 000 GOLD","wagered",250000,0,600,""),
        "p_t_level_25":("permanent","Ветеран казино","Достигни 25 уровня","level",25,5000,500,"Титул «Ветеран»"),
        "p_t_games_500":("permanent","Пятьсот игр","Сыграй 500 игр за всё время","games",500,0,750,""),
        "p_t_wager_1000000":("permanent","Миллионный оборот","Поставь суммарно 1 000 000 GOLD","wagered",1000000,0,1200,""),
        "p_t_wins_250":("permanent","Легендарная серия","Одержи 250 побед за всё время","wins",250,10000,1000,"Титул «Легенда»"),
        "p_t_level_50":("permanent","Элита TOKYONIX","Достигни 50 уровня","level",50,15000,1200,"Титул «Элита»"),
        "p_t_level_100":("permanent","Мастер TOKYONIX","Достигни 100 уровня","level",100,25000,1500,"Титул «Мастер TOKYONIX»"),
    }
    groups = {"daily_tasks":[],"weekly_tasks":[],"permanent_tasks":[]}
    scope_dates = {"daily":str(today),"weekly":str(week_start),"permanent":"2000-01-01"}
    for key,(scope,title,description,metric,target,reward_gold,reward_xp,special_reward) in definitions.items():
        value = metric_values[(scope,metric)]
        date_key = scope_dates[scope]
        legacy_key = {"d_t_play_3":"play_3","d_t_win_1":"win_1","d_t_wager_1000":"wager_1000","d_t_daily_reward":"daily_reward"}.get(key)
        was_claimed = (key,date_key) in claimed or bool(legacy_key and (legacy_key,date_key) in claimed)
        item = {"id":key,"title":title,"description":description,"progress":min(value,target),"target":target,
            "reward_gold":reward_gold,"reward_xp":reward_xp,"special_reward":special_reward,
            "completed":value>=target,"claimed":was_claimed}
        groups[scope+"_tasks"].append(item)
    return {**groups,"date":str(today),"week_start":str(week_start)}


@app.post("/api/progress/claim")
async def claim_progress_reward(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    reward_key = str(body.get("id", ""))
    definitions = {
        "first_game":("permanent","games",1,0,25,""),"games_10":("permanent","games",10,0,50,""),
        "wins_5":("permanent","wins",5,0,75,""),"wagered_10000":("permanent","wagered",10000,0,100,""),
        "level_5":("permanent","level",5,0,100,""),
        "w_a_games_20":("weekly","games",20,500,0,""),"w_a_wins_5":("weekly","wins",5,700,0,""),"w_a_wager_5000":("weekly","wagered",5000,900,0,""),
        "d_t_play_3":("daily","games",3,150,0,""),"d_t_win_1":("daily","wins",1,200,0,""),"d_t_wager_1000":("daily","wagered",1000,250,0,""),"d_t_daily_reward":("daily","daily_reward",1,100,0,""),
        "w_t_play_10":("weekly","games",10,350,0,""),"w_t_win_3":("weekly","wins",3,450,0,""),"w_t_wager_3000":("weekly","wagered",3000,550,0,""),
        "p_t_play_50":("permanent","games",50,0,150,""),"p_t_win_25":("permanent","wins",25,0,200,""),"p_t_wager_50000":("permanent","wagered",50000,0,250,""),
        "p_t_games_100":("permanent","games",100,2000,300,"Титул «Активный игрок»"),
        "p_t_wins_50":("permanent","wins",50,3000,400,"Титул «Везунчик»"),
        "p_t_wager_250000":("permanent","wagered",250000,0,600,""),
        "p_t_level_25":("permanent","level",25,5000,500,"Титул «Ветеран»"),
        "p_t_games_500":("permanent","games",500,0,750,""),
        "p_t_wager_1000000":("permanent","wagered",1000000,0,1200,""),
        "p_t_wins_250":("permanent","wins",250,10000,1000,"Титул «Легенда»"),
        "p_t_level_50":("permanent","level",50,15000,1200,"Титул «Элита»"),
        "p_t_level_100":("permanent","level",100,25000,1500,"Титул «Мастер TOKYONIX»"),
    }
    if reward_key not in definitions:
        raise HTTPException(400, "Неизвестная награда")
    scope,metric,target,reward_gold,reward_xp,special_reward = definitions[reward_key]
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow("SELECT gold,xp,level FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
            if not player:
                raise HTTPException(404,"Профиль не найден")
            today = await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
            week_start = await db.fetchval("SELECT date_trunc('week',NOW() AT TIME ZONE 'UTC')::date")
            claim_date = today if scope=="daily" else week_start if scope=="weekly" else await db.fetchval("SELECT DATE '2000-01-01'")
            legacy_key = {"d_t_play_3":"play_3","d_t_win_1":"win_1","d_t_wager_1000":"wager_1000","d_t_daily_reward":"daily_reward"}.get(reward_key)
            already = await db.fetchval("SELECT EXISTS(SELECT 1 FROM progress_claims WHERE telegram_id=$1 AND (reward_key=$2 OR reward_key=$4) AND claim_date=$3)",telegram_id,reward_key,claim_date,legacy_key or reward_key)
            if already:
                raise HTTPException(409,"Эта награда уже получена")
            if metric=="level":
                value = int(player["level"])
            elif metric=="daily_reward":
                value = int(await db.fetchval("SELECT EXISTS(SELECT 1 FROM daily_claims WHERE telegram_id=$1 AND claim_date=$2)",telegram_id,today))
            elif scope=="permanent":
                sql = {"games":"SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1)","wins":"SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND net::numeric>0)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND net::numeric>0)","wagered":"SELECT (SELECT COALESCE(SUM(bet::numeric),0) FROM slot_games WHERE telegram_id=$1)+(SELECT COALESCE(SUM(bet::numeric),0) FROM casino_games WHERE telegram_id=$1)"}[metric]
                value = int(await db.fetchval(sql,telegram_id))
            else:
                period_end = claim_date + timedelta(days=1 if scope=="daily" else 7)
                if metric=="games":
                    sql = "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date)"
                elif metric=="wins":
                    sql = "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND net::numeric>0 AND created_at >= $2::date AND created_at < $3::date)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND net::numeric>0 AND created_at >= $2::date AND created_at < $3::date)"
                else:
                    sql = "SELECT (SELECT COALESCE(SUM(bet::numeric),0) FROM slot_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date)+(SELECT COALESCE(SUM(bet::numeric),0) FROM casino_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date)"
                value = int(await db.fetchval(sql,telegram_id,claim_date,period_end))
            if value < target:
                raise HTTPException(400,"Задание ещё не выполнено")
            progress = await apply_xp_progress(db,telegram_id,player,gold_to_int(player["gold"]),reward_xp)
            balance = progress["balance"] + reward_gold
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(balance),telegram_id)
            await db.execute("INSERT INTO progress_claims (telegram_id,reward_key,claim_date,amount,reward_xp,special_reward) VALUES ($1,$2,$3,$4,$5,$6)",
                telegram_id,reward_key,claim_date,str(reward_gold),reward_xp,special_reward)
            if special_reward:
                await db.execute("INSERT INTO player_task_titles(telegram_id,reward_key,title) VALUES($1,$2,$3) ON CONFLICT(telegram_id,reward_key) DO NOTHING",
                    telegram_id,reward_key,special_reward)
            if reward_gold:
                await db.execute("""INSERT INTO transactions (telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES ($1,'reward',$2,$3,$4,$5)""",telegram_id,str(reward_gold),"G"+str(balance),"Награда за задание: "+reward_key,"progress:"+str(telegram_id)+":"+reward_key+":"+str(claim_date))
    return {"claimed":True,"amount":reward_gold,"xp":reward_xp,"level":progress["level"],"level_rewards":progress["level_rewards"],
        "special_reward":special_reward,"balance":str(balance),"message":"Награда за задание получена!"}


# ------------------------- OWNER ADMIN PANEL -------------------------
@app.post("/api/admin/check")
async def admin_check(request: Request):
    _, admin_id = await require_admin(request)
    return {"authorized": True, "admin_id": admin_id, "owner": str(admin_id) == OWNER_TELEGRAM_ID}


@app.post("/api/admin/overview")
async def admin_overview(request: Request):
    _, admin_id = await require_owner(request)
    async with pool.acquire() as db:
        players = await db.fetchrow("""SELECT COUNT(*) AS total,
            COUNT(*) FILTER (WHERE last_seen > NOW() - INTERVAL '15 minutes') AS active,
            COALESCE(SUM(substring(gold from 2)::numeric),0) AS gold FROM players""")
        slot = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(payout::numeric),0) AS payouts FROM slot_games")
        casino = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(payout::numeric),0) AS payouts FROM casino_games")
    return {"players": int(players["total"]), "active": int(players["active"]),
        "gold": str(int(players["gold"])), "games": int(slot["games"])+int(casino["games"]),
        "wagered": str(int(slot["wagered"])+int(casino["wagered"])),
        "payouts": str(int(slot["payouts"])+int(casino["payouts"]))}


@app.post("/api/admin/players")
async def admin_players(request: Request):
    body, admin_id = await require_admin(request)
    query = str(body.get("query","")).strip()[:100]
    if query.startswith("@"):
        query = query[1:].strip()
    try:
        offset=max(0,min(int(body.get("offset",0)),1000000))
    except (TypeError,ValueError):
        offset=0
    limit=50
    async with pool.acquire() as db:
        if query:
            rows = await db.fetch("""SELECT telegram_id,player_id,username,first_name,gold,xp,level,is_banned,is_vip,warning_count,ban_reason,ban_until,created_at,last_seen,
                (players.is_admin OR EXISTS(SELECT 1 FROM admin_users au WHERE au.telegram_id=players.telegram_id)) AS is_admin
                FROM players WHERE telegram_id::text ILIKE $1 OR player_id::text ILIKE $1 OR COALESCE(username,'') ILIKE $1 OR COALESCE(first_name,'') ILIKE $1
                ORDER BY last_seen DESC LIMIT $2 OFFSET $3""", "%"+query+"%", limit+1, offset)
        else:
            rows = await db.fetch("""SELECT telegram_id,player_id,username,first_name,gold,xp,level,is_banned,is_vip,warning_count,ban_reason,ban_until,created_at,last_seen,
                (players.is_admin OR EXISTS(SELECT 1 FROM admin_users au WHERE au.telegram_id=players.telegram_id)) AS is_admin
                FROM players ORDER BY last_seen DESC LIMIT $1 OFFSET $2""", limit+1, offset)
    has_more=len(rows)>limit
    rows=rows[:limit]
    is_owner = str(admin_id) == OWNER_TELEGRAM_ID
    result_players=[]
    for r in rows:
        player_data={"id":r["telegram_id"],"player_id":r["player_id"],"username":r["username"],"first_name":r["first_name"],
            "banned":bool(r["is_banned"]),"warning_count":int(r["warning_count"]),"is_admin":bool(r["is_admin"])}
        if is_owner:
            player_data.update({"gold":str(gold_to_int(r["gold"])),"xp":r["xp"],"level":r["level"],"vip":r["is_vip"],
                "ban_reason":r["ban_reason"],"ban_until":r["ban_until"].isoformat() if r["ban_until"] else None,
                "created_at":r["created_at"].isoformat(),"last_seen":r["last_seen"].isoformat()})
        result_players.append(player_data)
    return {"players":result_players,"has_more":has_more,"next_offset":offset+len(rows)}


@app.post("/api/admin/player/update")
async def admin_update_player(request: Request):
    body, admin_id = await require_owner(request)
    try: target_id = int(body.get("target_id",0))
    except (TypeError,ValueError): raise HTTPException(400,"Некорректный Telegram ID")
    if target_id <= 0:
        raise HTTPException(400,"Некорректный Telegram ID")
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow("SELECT gold,xp,level,is_banned,is_vip FROM players WHERE telegram_id=$1 FOR UPDATE",target_id)
            if not player: raise HTTPException(404,"Игрок не найден")
            new_gold = gold_to_int(player["gold"])
            if "gold" in body:
                try: new_gold=int(str(body["gold"]).strip())
                except (TypeError,ValueError): raise HTTPException(400,"Баланс должен быть целым числом")
                if new_gold < 0: raise HTTPException(400,"Баланс не может быть отрицательным")
            try:
                xp = int(body.get("xp",player["xp"]))
                level = int(body.get("level",player["level"]))
            except (TypeError,ValueError): raise HTTPException(400,"XP и уровень должны быть числами")
            if xp < 0 or level < 1 or level > MAX_PLAYER_LEVEL: raise HTTPException(400,"Уровень должен быть от 1 до 250, XP не могут быть отрицательными")
            banned = bool(body.get("banned",player["is_banned"]))
            vip = bool(body.get("vip",player["is_vip"]))
            ban_reason=str(body.get("ban_reason","")).strip()[:500]
            try: ban_hours=int(body.get("ban_hours",0))
            except (TypeError,ValueError): raise HTTPException(400,"Срок блокировки должен быть числом")
            try: warning_count=int(body.get("warning_count",0))
            except (TypeError,ValueError): raise HTTPException(400,"Количество предупреждений должно быть числом")
            if ban_hours<0 or warning_count<0: raise HTTPException(400,"Значения не могут быть отрицательными")
            ban_until=(datetime.now(timezone.utc)+timedelta(hours=ban_hours)) if banned and ban_hours>0 else None
            if target_id == admin_id and banned:
                raise HTTPException(400,"Владелец не может заблокировать собственный аккаунт")
            await db.execute("UPDATE players SET gold=$1,xp=$2,level=$3,is_banned=$4,is_vip=$5,ban_reason=$6,ban_until=$7,warning_count=$8 WHERE telegram_id=$9",
                "G"+str(new_gold),xp,level,banned,vip,ban_reason if banned else "",ban_until,warning_count,target_id)
            diff=new_gold-gold_to_int(player["gold"])
            if diff:
                await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES($1,'admin',$2,$3,$4,$5)""",target_id,str(diff),"G"+str(new_gold),
                    "Изменение баланса администратором","admin:"+str(admin_id)+":"+str(target_id)+":"+secrets.token_hex(8))
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,$2,$3,$4::jsonb)",
                admin_id,"player_update",target_id,json.dumps({"gold":str(new_gold),"xp":xp,"level":level,"banned":banned,"vip":vip}))
    async with pool.acquire() as db:
        updated = await db.fetchrow("SELECT telegram_id,username,first_name,gold,xp,level,is_banned,is_vip FROM players WHERE telegram_id=$1", target_id)
    return {"success":True,"player":{"id":updated["telegram_id"],"username":updated["username"],"first_name":updated["first_name"],"gold":str(gold_to_int(updated["gold"])),"xp":updated["xp"],"level":updated["level"],"banned":updated["is_banned"],"vip":updated["is_vip"]}}




@app.post("/api/admin/player/inventory")
async def admin_player_inventory(request: Request):
    body, admin_id = await require_owner(request)
    try:
        target_id = int(body.get("target_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный Telegram ID")
    if target_id <= 0:
        raise HTTPException(400, "Некорректный Telegram ID")
    async with pool.acquire() as db:
        player = await db.fetchrow("SELECT telegram_id,player_id,username,first_name FROM players WHERE telegram_id=$1", target_id)
        if not player:
            raise HTTPException(404, "Игрок не найден")
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.effect_value,m.image_url,
            i.acquired_at,
            CASE WHEN m.item_type='prefix' THEN p.profile_prefix_item_id=m.id
                 WHEN m.item_type='decoration' THEN p.profile_decoration_item_id=m.id
                 WHEN m.item_type='avatar' THEN p.avatar=m.image_url OR p.avatar=m.effect_value
                 WHEN m.item_type='frame' THEN p.profile_frame=m.effect_value
                 WHEN m.item_type='nickname_color' THEN p.nickname_color=m.effect_value
                 WHEN m.item_type='nickname_font' THEN p.profile_nickname_font=m.effect_value
                 WHEN m.item_type='nickname_effect' THEN p.profile_nickname_effect=m.effect_value
                 ELSE FALSE END AS equipped
            FROM player_inventory i JOIN market_items m ON m.id=i.item_id
            JOIN players p ON p.telegram_id=i.telegram_id
            WHERE i.telegram_id=$1 ORDER BY i.acquired_at DESC""", target_id)
    return {"player":{"id":player["telegram_id"],"player_id":player["player_id"],"name":player["first_name"] or player["username"] or "Игрок"},
        "items":[{"id":r["id"],"name":r["name"],"description":r["description"],"rarity":r["rarity"],"type":r["item_type"],
            "effect_value":r["effect_value"],"image_url":r["image_url"],"equipped":bool(r["equipped"]),"acquired_at":r["acquired_at"].isoformat()} for r in rows]}


@app.post("/api/admin/player/inventory/manage")
async def admin_manage_player_inventory(request: Request):
    body, admin_id = await require_owner(request)
    try:
        target_id=int(body.get("target_id",0))
        item_id=int(body.get("item_id",0) or 0)
    except (TypeError,ValueError):
        raise HTTPException(400,"Некорректный ID игрока или предмета")
    action=str(body.get("action","")).strip().lower()
    if target_id<=0 or action not in {"remove","clear"}:
        raise HTTPException(400,"Некорректное действие")
    if action=="clear" and body.get("confirmation")!="ОЧИСТИТЬ ИНВЕНТАРЬ "+str(target_id):
        raise HTTPException(400,"Не подтверждено полное удаление инвентаря")
    if target_id==int(OWNER_TELEGRAM_ID):
        raise HTTPException(403,"Нельзя изменять инвентарь владельца проекта")
    async with pool.acquire() as db:
        async with db.transaction():
            player=await db.fetchrow("SELECT telegram_id FROM players WHERE telegram_id=$1 FOR UPDATE",target_id)
            if not player:
                raise HTTPException(404,"Игрок не найден")
            busy=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE seller_id=$1 AND status='active')
                OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (from_user=$1 OR to_user=$1))""",target_id)
            if busy:
                raise HTTPException(409,"Сначала заверши или отмени активные аукционы и обмены игрока.")
            if action=="clear":
                count=await db.fetchval("SELECT COUNT(*) FROM player_inventory WHERE telegram_id=$1",target_id)
                await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1",target_id)
                await db.execute("""UPDATE players SET avatar='',profile_frame='',nickname_color='',profile_prefix_item_id=NULL,
                    profile_nickname_font='default',profile_nickname_effect='',profile_decoration_item_id=NULL WHERE telegram_id=$1""",target_id)
                details={"action":"clear","items_removed":int(count)}
            else:
                if item_id<=0:
                    raise HTTPException(400,"Не выбран предмет")
                item=await db.fetchrow("""SELECT m.id,m.item_type,m.effect_value,m.image_url FROM player_inventory i
                    JOIN market_items m ON m.id=i.item_id WHERE i.telegram_id=$1 AND i.item_id=$2 FOR UPDATE""",target_id,item_id)
                if not item:
                    raise HTTPException(404,"Предмет не найден в инвентаре игрока")
                kind=item["item_type"]
                if kind=="prefix":
                    await db.execute("UPDATE players SET profile_prefix_item_id=NULL WHERE telegram_id=$1 AND profile_prefix_item_id=$2",target_id,item_id)
                elif kind=="decoration":
                    await db.execute("UPDATE players SET profile_decoration_item_id=NULL WHERE telegram_id=$1 AND profile_decoration_item_id=$2",target_id,item_id)
                elif kind=="avatar":
                    await db.execute("UPDATE players SET avatar='' WHERE telegram_id=$1 AND (avatar=$2 OR avatar=$3)",target_id,item["image_url"],item["effect_value"])
                elif kind=="frame":
                    await db.execute("UPDATE players SET profile_frame='' WHERE telegram_id=$1 AND profile_frame=$2",target_id,item["effect_value"])
                elif kind=="nickname_color":
                    await db.execute("UPDATE players SET nickname_color=CASE WHEN nickname_color=$2 THEN '' ELSE nickname_color END,profile_nickname_effect=CASE WHEN profile_nickname_effect=$2 THEN '' ELSE profile_nickname_effect END WHERE telegram_id=$1",target_id,item["effect_value"])
                elif kind=="nickname_font":
                    await db.execute("UPDATE players SET profile_nickname_font='default' WHERE telegram_id=$1 AND profile_nickname_font=$2",target_id,item["effect_value"])
                elif kind=="nickname_effect":
                    await db.execute("UPDATE players SET profile_nickname_effect='' WHERE telegram_id=$1 AND profile_nickname_effect=$2",target_id,item["effect_value"])
                await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2",target_id,item_id)
                details={"action":"remove","item_id":item_id,"item_type":kind}
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'inventory_manage',$2,$3::jsonb)",admin_id,target_id,json.dumps(details))
    return {"success":True,"removed":details.get("items_removed",1),"message":"Инвентарь полностью очищен." if action=="clear" else "Предмет удалён из инвентаря."}


@app.post("/api/admin/player/admin-role")
async def admin_player_admin_role(request: Request):
    body, owner_id = await require_owner(request)
    try:
        target_id = int(body.get("target_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный Telegram ID")
    enabled = bool(body.get("enabled", False))
    if target_id <= 0 or target_id == owner_id:
        raise HTTPException(400, "Нельзя менять права владельца")
    async with pool.acquire() as db:
        exists = await db.fetchval("SELECT EXISTS(SELECT 1 FROM players WHERE telegram_id=$1)", target_id)
        if not exists:
            raise HTTPException(404, "Игрок не найден")
        async with db.transaction():
            if enabled:
                await db.execute("INSERT INTO admin_users(telegram_id,granted_by) VALUES($1,$2) ON CONFLICT(telegram_id) DO NOTHING", target_id, owner_id)
                await db.execute("UPDATE players SET is_admin=TRUE WHERE telegram_id=$1",target_id)
                admin_prefix_id=await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1")
                if admin_prefix_id:
                    await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING",target_id,admin_prefix_id)
                    await db.execute("UPDATE players SET profile_prefix_item_id=$1 WHERE telegram_id=$2",admin_prefix_id,target_id)
            else:
                await db.execute("DELETE FROM admin_users WHERE telegram_id=$1", target_id)
                await db.execute("UPDATE players SET is_admin=FALSE WHERE telegram_id=$1",target_id)
                admin_prefix_id=await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1")
                if admin_prefix_id:
                    await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2",target_id,admin_prefix_id)
                    await db.execute("""UPDATE players SET profile_prefix_item_id=(SELECT i.item_id FROM player_inventory i JOIN market_items m ON m.id=i.item_id WHERE i.telegram_id=$1 AND m.item_type='prefix' ORDER BY i.acquired_at DESC LIMIT 1) WHERE telegram_id=$1 AND profile_prefix_item_id=$2""",target_id,admin_prefix_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,$2,$3,$4::jsonb)",
                owner_id, "admin_role_change", target_id, json.dumps({"enabled":enabled}))
    return {"success":True,"enabled":enabled}


@app.post("/api/admin/player/warning")
async def admin_player_warning(request: Request):
    body, admin_id=await require_admin(request)
    try: target_id=int(body.get("target_id",0))
    except (TypeError,ValueError): raise HTTPException(400,"Некорректный Telegram ID")
    if target_id<=0 or target_id==admin_id: raise HTTPException(400,"Нельзя выдать предупреждение этому аккаунту")
    async with pool.acquire() as db:
        is_target_admin = bool(await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)",target_id)) or (bool(ADMIN_TELEGRAM_ID) and str(target_id)==ADMIN_TELEGRAM_ID)
        if target_id == int(OWNER_TELEGRAM_ID) or (is_target_admin and admin_id != int(OWNER_TELEGRAM_ID)):
            raise HTTPException(403,"Нельзя выдать предупреждение владельцу или администратору")
        if target_id == admin_id:
            raise HTTPException(400,"Нельзя выдать предупреждение самому себе")
        async with db.transaction():
            player=await db.fetchrow("SELECT warning_count FROM players WHERE telegram_id=$1 FOR UPDATE",target_id)
            if not player: raise HTTPException(404,"Игрок не найден")
            count=int(player["warning_count"])+1
            blocked=count>=3
            await db.execute("""UPDATE players SET warning_count=$1,
                is_banned=CASE WHEN $2 THEN TRUE ELSE is_banned END,
                ban_reason=CASE WHEN $2 THEN 'Автоматическая блокировка: получено 3 предупреждения' ELSE ban_reason END,
                ban_until=CASE WHEN $2 THEN NULL ELSE ban_until END WHERE telegram_id=$3""",count,blocked,target_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'player_warning',$2,$3::jsonb)",admin_id,target_id,json.dumps({"warning_count":count,"blocked":blocked}))
    return {"warning_count":count,"blocked":blocked,"message":"Игрок заблокирован: получено 3 предупреждения." if blocked else "Предупреждение выдано."}





@app.post("/api/admin/player/moderation-ban")
async def admin_player_moderation_ban(request: Request):
    body, admin_id = await require_admin(request)
    try:
        target_id = int(body.get("target_id", 0))
        hours = int(body.get("hours", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный игрок или срок блокировки")
    reason = str(body.get("reason", "")).strip()[:500] or "Нарушение правил чата"
    if target_id <= 0 or target_id == admin_id or target_id == int(OWNER_TELEGRAM_ID):
        raise HTTPException(400, "Нельзя заблокировать этот аккаунт")
    if hours < 0 or hours > 87600:
        raise HTTPException(400, "Срок должен быть от 0 до 87600 часов")
    async with pool.acquire() as db:
        target_admin = bool(await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)", target_id)) or (bool(ADMIN_TELEGRAM_ID) and str(target_id)==ADMIN_TELEGRAM_ID)
        if target_admin and admin_id != int(OWNER_TELEGRAM_ID):
            raise HTTPException(403, "Администратор не может блокировать другого администратора")
        exists = await db.fetchval("SELECT EXISTS(SELECT 1 FROM players WHERE telegram_id=$1)", target_id)
        if not exists:
            raise HTTPException(404, "Игрок не найден")
        until = datetime.now(timezone.utc) + timedelta(hours=hours) if hours else None
        await db.execute("UPDATE players SET is_banned=TRUE,ban_reason=$1,ban_until=$2 WHERE telegram_id=$3", reason, until, target_id)
        await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'player_ban',$2,$3::jsonb)", admin_id, target_id, json.dumps({"reason":reason,"hours":hours}))
    return {"success":True,"message":"Игрок заблокирован."}


@app.post("/api/admin/player/mute")
async def admin_player_mute(request: Request):
    body, admin_id = await require_admin(request)
    try:
        target_id = int(body.get("target_id", 0))
        minutes = int(body.get("minutes", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный игрок или срок мута")
    action = str(body.get("action", "mute")).lower()
    if target_id <= 0 or target_id == admin_id or target_id == int(OWNER_TELEGRAM_ID):
        raise HTTPException(400, "Нельзя изменить мут этого аккаунта")
    async with pool.acquire() as db:
        exists = await db.fetchval("SELECT EXISTS(SELECT 1 FROM players WHERE telegram_id=$1)", target_id)
        if not exists:
            raise HTTPException(404, "Игрок не найден")
        if action == "unmute":
            await db.execute("DELETE FROM chat_mutes WHERE telegram_id=$1", target_id)
            details = {"action":"unmute"}
            message = "Мут снят."
        else:
            if minutes < 1 or minutes > 43200:
                raise HTTPException(400, "Срок мута должен быть от 1 минуты до 30 дней")
            reason = str(body.get("reason", "")).strip()[:300] or "Нарушение правил чата"
            until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
            await db.execute("""INSERT INTO chat_mutes(telegram_id,muted_by,reason,muted_until)
                VALUES($1,$2,$3,$4) ON CONFLICT(telegram_id) DO UPDATE SET
                muted_by=EXCLUDED.muted_by,reason=EXCLUDED.reason,muted_until=EXCLUDED.muted_until,updated_at=NOW()""",
                target_id,admin_id,reason,until)
            details = {"action":"mute","minutes":minutes,"reason":reason}
            message = "Мут выдан на "+str(minutes)+" мин."
        await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'chat_mute',$2,$3::jsonb)",admin_id,target_id,json.dumps(details))
    return {"success":True,"message":message}


@app.post("/api/admin/player/transactions")
async def admin_player_transactions(request: Request):
    body, _ = await require_owner(request)
    try:
        target_id = int(body.get("target_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный Telegram ID")
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT kind,amount,balance_after,description,created_at
            FROM transactions WHERE telegram_id=$1 ORDER BY id DESC LIMIT 50""", target_id)
    return {"transactions":[{"kind":r["kind"],"amount":str(gold_to_int(r["amount"])),
        "balance":str(gold_to_int(r["balance_after"])),"description":r["description"],
        "created_at":r["created_at"].isoformat()} for r in rows]}


@app.post("/api/admin/settings")
async def admin_settings(request: Request):
    body, admin_id = await require_owner(request)
    if body.get("save"):
        allowed={"daily_reward":(0,10**18),"min_bet":(1,10**18),"max_bet":(1,10**18),"stars_rate":(1,10**12)}
        values=body.get("values",{})
        async with pool.acquire() as db:
            async with db.transaction():
                current={}
                for key,(low,high) in allowed.items():
                    if key not in values: continue
                    try: value=int(values[key])
                    except (TypeError,ValueError): raise HTTPException(400,"Параметр должен быть целым числом")
                    if value<low or value>high: raise HTTPException(400,"Значение вне допустимого диапазона")
                    current[key]=value
                    await db.execute("""INSERT INTO runtime_settings(key,value) VALUES($1,$2)
                        ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",key,str(value))
                minv=int(await runtime_setting("min_bet","10")); maxv=int(await runtime_setting("max_bet","1000000000"))
                if minv>maxv: raise HTTPException(400,"Минимальная ставка не может быть выше максимальной")
                await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'settings_update',$2::jsonb)",admin_id,json.dumps(current))
    async with pool.acquire() as db:
        rows=await db.fetch("SELECT key,value FROM runtime_settings")
    return {"settings":{r["key"]:r["value"] for r in rows}}


@app.post("/api/admin/app-lock")
async def admin_app_lock(request: Request):
    body, admin_id = await require_owner(request)
    if body.get("save"):
        enabled = bool(body.get("enabled"))
        async with pool.acquire() as db:
            await db.execute("""INSERT INTO runtime_settings(key,value) VALUES('app_locked',$1)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""", "true" if enabled else "false")
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'app_lock_toggle',$2::jsonb)", admin_id, json.dumps({"enabled": enabled}))
    enabled = (await runtime_setting("app_locked", "false")).lower() == "true"
    return {"enabled": enabled}


@app.post("/api/admin/games")
async def admin_games(request: Request):
    body, admin_id = await require_owner(request)
    keys={"slots":"game_slots_enabled","roulette":"game_roulette_enabled","blackjack":"game_blackjack_enabled","dice":"game_dice_enabled","coin":"game_coin_enabled","crash":"game_crash_enabled"}
    if body.get("save"):
        game=str(body.get("game",""))
        enabled=bool(body.get("enabled"))
        if game not in keys: raise HTTPException(400,"Неизвестная игра")
        async with pool.acquire() as db:
            await db.execute("""INSERT INTO runtime_settings(key,value) VALUES($1,$2)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",keys[game],"true" if enabled else "false")
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'game_toggle',$2::jsonb)",admin_id,json.dumps({"game":game,"enabled":enabled}))
    settings={k:(await runtime_setting(v,"true")).lower()=="true" for k,v in keys.items()}
    return {"games":settings}





# knife_weight is stored in basis points: 100 = 1.00%; total knife chance is always below 2%.
CASE_DEFINITIONS = {
    "starter": {"name":"Nebula","legacy_name":"Первый шаг","art_key":"nebula","price":2500,"knife_weight":80,"odds":{"Rare":5257,"Epic":2976,"Legendary":1488,"Arcane":198,"Nameless":1},"enabled":True},
    "premium": {"name":"Anubis","legacy_name":"Премиум","art_key":"anubis","price":12000,"knife_weight":120,"odds":{"Rare":5235,"Epic":2964,"Legendary":1482,"Arcane":198,"Nameless":1},"enabled":True},
    "elite": {"name":"Golden","legacy_name":"Элитный","art_key":"golden","price":50000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "abyss": {"name":"Abyss","art_key":"abyss","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "frost": {"name":"Frost","art_key":"frost","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "phantom": {"name":"Phantom","art_key":"phantom","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "blaze": {"name":"Blaze","art_key":"blaze","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "blood": {"name":"Blood","art_key":"blood","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "blizzard": {"name":"Blizzard","art_key":"blizzard","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "relic": {"name":"Relic","art_key":"relic","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "apex": {"name":"Apex","art_key":"apex","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "ronin": {"name":"Ronin","art_key":"ronin","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "pharaoh": {"name":"Pharaoh","art_key":"pharaoh","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "cosmic": {"name":"Cosmic","art_key":"cosmic","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "carbon": {"name":"Carbon","art_key":"carbon","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "shadow": {"name":"Shadow","art_key":"shadow","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "leviathan": {"name":"Leviathan","art_key":"leviathan","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "cyber": {"name":"Cyber","art_key":"cyber","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "reactor": {"name":"Reactor","art_key":"reactor","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "venom": {"name":"Venom","art_key":"venom","price":0,"knife_weight":0,"odds":{},"enabled":False},
}
CASE_DISPLAY_ORDER = ("abyss", "frost", "phantom", "blaze", "starter", "blood", "blizzard", "relic", "apex", "ronin", "pharaoh", "cosmic", "carbon", "premium", "shadow", "leviathan", "cyber", "reactor", "venom", "elite")
CASE_RARITIES = ("Rare", "Epic", "Legendary", "Arcane", "Nameless")
CASE_ITEM_TYPES = ("weapon_skin", "knife_skin", "glove_skin", "charm", "sticker")
CASE_RARITY_FACTORS = {
    "rare": 1000, "uncommon": 1500, "common": 2000, "epic": 500,
    "legendary": 200, "arcane": 50, "nameless": 5,
    "редкий": 1000, "необычный": 1500, "обычный": 2000,
    "эпический": 500, "легендарный": 200, "тайный": 50,
    "тайная": 50, "тайное": 50, "безымянный": 5,
    "безымянная": 5, "безымянное": 5,
}


def case_item_weight(item):
    rarity_key = str(item["rarity"] or "").casefold()
    return max(1, int(item["drop_weight"] or 1)) * CASE_RARITY_FACTORS.get(rarity_key, 100)


async def load_case_definitions(db):
    row = await db.fetchrow("SELECT value FROM runtime_settings WHERE key='case_definitions_v1'")
    if not row:
        defaults = json.loads(json.dumps(CASE_DEFINITIONS))
        await db.execute("INSERT INTO runtime_settings(key,value) VALUES('case_definitions_v1',$1) ON CONFLICT(key) DO NOTHING",
                         json.dumps(defaults, ensure_ascii=False))
        stored = {}
    else:
        try:
            stored = json.loads(row["value"])
            if not isinstance(stored, dict):
                raise ValueError("invalid case settings")
        except (TypeError, ValueError):
            stored = {}
    merged = json.loads(json.dumps(CASE_DEFINITIONS))
    for case_id, value in stored.items():
        if isinstance(value, dict):
            if case_id in merged:
                merged[case_id].update(value)
    return merged


@app.post("/api/cases")
async def cases_list(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    is_next_engine = str(body.get("engine", "")) == "next"
    async with pool.acquire() as db:
        definitions = await load_case_definitions(db)
        if is_next_engine:
            definitions = {key: definitions[key] for key in CASE_DISPLAY_ORDER if key in definitions}
        else:
            definitions = {key: definitions[key] for key in ("starter", "premium", "elite") if key in definitions}
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.image_url,
                m.game_model,m.skin_name,COALESCE(a.case_id,m.case_id) AS case_id,m.drop_weight
            FROM market_items m
            LEFT JOIN case_item_assignments a ON a.item_id=m.id
            WHERE m.enabled=TRUE AND COALESCE(a.case_id,m.case_id)=ANY($1::text[])
              AND m.item_type=ANY($2::text[]) AND m.image_url<>''
            ORDER BY COALESCE(a.case_id,m.case_id),m.id""",
            list(definitions.keys()), list(CASE_ITEM_TYPES))
        case_contents = {key: [] for key in definitions}
        for r in rows:
            case_contents[r["case_id"]].append({"id":int(r["id"]),"name":r["name"],"skin_name":r["skin_name"],
                "game_model":r["game_model"],"description":r["description"],"rarity":r["rarity"],
                "type":r["item_type"],"image_url":r["image_url"],"drop_weight":int(r["drop_weight"] or 1)})
        for case_id, contents in case_contents.items():
            knife_items = [item for item in contents if item["type"] == "knife_skin"]
            knife_total_weight = sum(case_item_weight(item) for item in knife_items)
            knife_budget = int(definitions[case_id].get("knife_weight", 0)) / 100
            for item in knife_items:
                item["drop_chance"] = round(knife_budget * case_item_weight(item) / knife_total_weight, 4) if knife_total_weight else 0
        recent = await db.fetch("""SELECT c.case_id,c.result_json,c.created_at
            FROM case_openings c
            WHERE c.telegram_id=$1
              AND COALESCE(c.result_json->'item'->>'name','') NOT IN
                ('Золотая корона','Джекпот','Аметистовая рамка','Золотая рамка','Ледяной ник','Рубиновый ник','Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд')
            ORDER BY c.id DESC LIMIT 8""",telegram_id)
    return {"cases":[{"id":key,"name":value["name"] if is_next_engine else value.get("legacy_name", value["name"]),"art_key":value["art_key"],
        "image_url":value.get("image_url") or "/static/next-engine/cases/"+value["art_key"]+".webp","enabled":bool(value.get("enabled",False)),
        "price_gold":str(value.get("price",0)),"odds":value.get("odds",{}),
        "knife_chance":int(value.get("knife_weight",0))/100,
        "items_count":len(case_contents[key]),
        "ready":bool(value.get("enabled",False) and len(case_contents[key])>0),
        "contents":case_contents[key]} for key,value in definitions.items()],
        "recent":[{"case_id":r["case_id"],"result":jsonb_object(r["result_json"]),"created_at":r["created_at"].isoformat()} for r in recent]}


@app.post("/api/cases/open")
async def case_open(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    case_id = str(body.get("case_id",""))
    request_id = str(body.get("requestId",""))[:100]
    if not request_id:
        raise HTTPException(400,"Не указан идентификатор открытия")
    async with pool.acquire() as db:
        async with db.transaction():
            previous = await db.fetchrow("SELECT telegram_id,result_json FROM case_openings WHERE request_id=$1",request_id)
            if previous:
                if int(previous["telegram_id"]) != int(telegram_id):
                    raise HTTPException(409,"Идентификатор открытия уже использован")
                return jsonb_object(previous["result_json"])
            definitions = await load_case_definitions(db)
            definition = definitions.get(case_id)
            if not definition:
                raise HTTPException(400,"Неизвестный кейс")
            if not definition.get("enabled") or int(definition.get("price",0)) <= 0:
                raise HTTPException(400,"Этот кейс пока не настроен владельцем.")
            if int(definition.get("knife_weight",0)) < 0 or int(definition.get("knife_weight",0)) >= 200:
                raise HTTPException(503,"Некорректный шанс выпадения ножей.")
            if sum(int(v) for v in definition.get("odds",{}).values()) + int(definition.get("knife_weight",0)) != 10000:
                raise HTTPException(503,"Шансы кейса ещё не настроены на 100%.")
            player = await db.fetchrow("SELECT gold,is_vip FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
            if not player:
                raise HTTPException(404,"Профиль не найден")
            balance = gold_to_int(player["gold"])
            price = int(definition["price"] * (0.5 if player["is_vip"] else 1))
            if balance < price:
                raise HTTPException(400,"Недостаточно GOLD для открытия кейса")
            rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.effect_value,m.image_url,
                    m.auctionable,m.tradable,m.game_model,m.skin_name,m.drop_weight
                FROM market_items m
                LEFT JOIN case_item_assignments a ON a.item_id=m.id
                WHERE m.enabled=TRUE AND COALESCE(a.case_id,m.case_id)=$1
                  AND m.item_type=ANY($2::text[]) AND m.image_url<>''
                ORDER BY CASE WHEN m.item_type='knife_skin' THEN 1 ELSE 0 END,m.id ASC""",case_id,list(CASE_ITEM_TYPES))
            knife_rows = [r for r in rows if r["item_type"] == "knife_skin"]
            non_knife_rows = [r for r in rows if r["item_type"] != "knife_skin"]
            if not rows:
                raise HTTPException(503,"В кейсе пока нет предметов с изображениями.")
            if not non_knife_rows and not knife_rows:
                raise HTTPException(503,"В кейсе пока нет доступных предметов.")
            if secrets.randbelow(10000) < int(definition["knife_weight"]):
                reward_pool = knife_rows
            else:
                odds = definition["odds"]
                rarity_roll = secrets.randbelow(sum(int(v) for v in odds.values()))
                cursor = 0
                selected_rarity = next(iter(odds))
                for rarity, weight in odds.items():
                    cursor += int(weight)
                    if rarity_roll < cursor:
                        selected_rarity = rarity
                        break
                rarity_aliases = {
                    "rare": {"rare", "редкий", "редкая", "редкое"},
                    "epic": {"epic", "эпический", "эпическая", "эпическое"},
                    "legendary": {"legendary", "легендарный", "легендарная", "легендарное"},
                    "arcane": {"arcane", "тайный", "тайная", "тайное"},
                    "nameless": {"nameless", "безымянный", "безымянная", "безымянное"},
                }
                wanted = rarity_aliases.get(str(selected_rarity).casefold(), {str(selected_rarity).casefold()})
                reward_pool = [r for r in non_knife_rows if str(r["rarity"]).casefold() in wanted]
                if not reward_pool:
                    available = {}
                    for row in non_knife_rows:
                        key = next((name for name, aliases in rarity_aliases.items() if str(row["rarity"]).casefold() in aliases), None)
                        if key and key in definition["odds"]:
                            available.setdefault(key, []).append(row)
                    if not available:
                        raise HTTPException(503,"В пуле кейса не настроены предметы с проверенной редкостью.")
                    selected_pool = {key: int(definition["odds"][key.title()]) for key in available}
                    fallback_roll = secrets.randbelow(sum(selected_pool.values()))
                    fallback_cursor = 0
                    selected_key = next(iter(available))
                    for key, weight in selected_pool.items():
                        fallback_cursor += weight
                        if fallback_roll < fallback_cursor:
                            selected_key = key
                            break
                    reward_pool = available[selected_key]
            # Individual knife weights combine official rarity and the owner's drop_weight.
            total_weight = sum(case_item_weight(r) for r in reward_pool)
            item_roll = secrets.randbelow(total_weight)
            reward = reward_pool[-1]
            for candidate in reward_pool:
                item_roll -= case_item_weight(candidate)
                if item_roll < 0:
                    reward = candidate
                    break
            inserted = await db.fetchval("""INSERT INTO player_inventory(telegram_id,item_id)
                VALUES($1,$2) ON CONFLICT DO NOTHING RETURNING item_id""",telegram_id,reward["id"])
            duplicate = inserted is None
            refund = int(price * 0.25) if duplicate else 0
            new_balance = balance - price + refund
            await db.execute("UPDATE players SET gold='G'||$2::text WHERE telegram_id=$1",telegram_id,str(new_balance))
            if refund:
                await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES($1,'case_duplicate',$2,'G'||$3::text,'Компенсация за повторный предмет',$4)""",
                    telegram_id,str(refund),str(new_balance),"case:"+request_id+":refund")
            case_name = definition["name"] if str(body.get("engine", "")) == "next" else definition.get("legacy_name", definition["name"])
            await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'case_open', $2,'G'||$3::text,$4,$5)""",
                telegram_id,str(-price),"G"+str(new_balance),"Открытие кейса: "+case_name,"case:"+request_id)
            result = {"success":True,"case_id":case_id,"case_name":case_name,
                "paid":str(price),"balance":"G"+str(new_balance),"duplicate":duplicate,
                "compensation":str(refund),"item":{"id":int(reward["id"]),"name":reward["name"],
                "skin_name":reward["skin_name"],"game_model":reward["game_model"],
                "description":reward["description"],"rarity":reward["rarity"],"type":reward["item_type"],
                "effect_value":reward["effect_value"],"image_url":reward["image_url"],
                "auctionable":bool(reward["auctionable"]),"tradable":bool(reward["tradable"])}}
            await db.execute("""INSERT INTO case_openings(request_id,telegram_id,case_id,paid_gold,item_id,result_json)
                VALUES($1,$2,$3,$4,$5,$6::jsonb)""",request_id,telegram_id,case_id,price,reward["id"],json.dumps(result,ensure_ascii=False))
    return result

@app.post("/api/upgrade")
async def skin_upgrade(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    action = str(body.get("action", "options")).lower()
    rarity_value = {"rare": 1.0, "uncommon": 0.75, "epic": 2.0, "legendary": 5.0, "arcane": 12.0, "nameless": 30.0,
                    "обычный": 0.75, "необычный": 0.75, "редкий": 1.0, "эпический": 2.0, "легендарный": 5.0, "тайный": 12.0, "мифический": 30.0}
    def item_value(row):
        rarity = str(row["rarity"] or "").strip().casefold()
        value = rarity_value.get(rarity, 1.0)
        if str(row["item_type"]) == "knife_skin":
            value *= 1.5
        return value
    def chance_for(source, target):
        return max(100, min(9000, int(8000 * item_value(source) / item_value(target))))
    async with pool.acquire() as db:
        if action == "options":
            try:
                source_id = int(body.get("source_id", 0))
            except (TypeError, ValueError):
                raise HTTPException(400, "Некорректный исходный предмет")
            source = await db.fetchrow("""SELECT m.id,m.name,m.rarity,m.item_type FROM market_items m
                JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2
                AND m.item_type IN ('weapon_skin','knife_skin')""", telegram_id, source_id)
            if not source:
                raise HTTPException(404, "Этот скин не найден в твоём инвентаре")
            targets = await db.fetch("""SELECT m.id,m.name,m.rarity,m.item_type,m.image_url
                FROM market_items m WHERE m.enabled=TRUE AND m.item_type IN ('weapon_skin','knife_skin')
                AND m.image_url<>'' AND m.id<>$1
                AND (CASE WHEN lower(m.rarity) IN ('nameless','мифический') THEN 30
                          WHEN lower(m.rarity) IN ('arcane','тайный') THEN 12
                          WHEN lower(m.rarity) IN ('legendary','легендарный') THEN 5
                          WHEN lower(m.rarity) IN ('epic','эпический') THEN 2
                          WHEN lower(m.rarity) IN ('rare','редкий') THEN 1 ELSE 0.75 END)
                    * CASE WHEN m.item_type='knife_skin' THEN 1.5 ELSE 1 END >
                    (CASE WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('nameless','мифический') THEN 30
                          WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('arcane','тайный') THEN 12
                          WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('legendary','легендарный') THEN 5
                          WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('epic','эпический') THEN 2
                          WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('rare','редкий') THEN 1 ELSE 0.75 END)
                    * CASE WHEN (SELECT item_type FROM market_items WHERE id=$1)='knife_skin' THEN 1.5 ELSE 1 END
                AND NOT EXISTS(SELECT 1 FROM player_inventory i WHERE i.telegram_id=$2 AND i.item_id=m.id)
                AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
                AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
                ORDER BY m.id DESC LIMIT 300""", source_id, telegram_id)
            result = []
            for target in targets:
                chance = chance_for(source, target)
                if chance < 1000:
                    continue
                result.append({"id": int(target["id"]), "name": target["name"], "rarity": target["rarity"],
                    "type": target["item_type"], "image_url": target["image_url"], "chance_percent": round(chance / 100, 2)})
            result.sort(key=lambda item: (-item["chance_percent"], item["name"]))
            return {"source": {"id": int(source["id"]), "name": source["name"], "rarity": source["rarity"]}, "targets": result}
        if action != "attempt":
            raise HTTPException(400, "Неизвестное действие")
        try:
            source_id = int(body.get("source_id", 0))
            target_id = int(body.get("target_id", 0))
        except (TypeError, ValueError):
            raise HTTPException(400, "Некорректные предметы апгрейда")
        if source_id <= 0 or target_id <= 0 or source_id == target_id:
            raise HTTPException(400, "Выбери два разных скина")
        async with db.transaction():
            source = await db.fetchrow("""SELECT m.id,m.name,m.rarity,m.item_type FROM market_items m
                JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2
                AND m.item_type IN ('weapon_skin','knife_skin') FOR UPDATE OF i""", telegram_id, source_id)
            if not source:
                raise HTTPException(404, "Исходный скин уже отсутствует в инвентаре")
            target = await db.fetchrow("""SELECT id,name,rarity,item_type,image_url FROM market_items m
                WHERE id=$1 AND enabled=TRUE AND item_type IN ('weapon_skin','knife_skin') AND image_url<>''
                AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
                AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
                FOR UPDATE""", target_id)
            if not target:
                raise HTTPException(404, "Целевой скин больше недоступен")
            if item_value(target) <= item_value(source):
                raise HTTPException(400, "Целевой скин должен быть ценнее исходного")
            owned = await db.fetchval("SELECT 1 FROM player_inventory WHERE telegram_id=$1 AND item_id=$2", telegram_id, target_id)
            if owned:
                raise HTTPException(409, "Этот целевой скин уже есть в коллекции")
            blocked = await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE item_id=ANY($1::bigint[]) AND status='active')
                OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=ANY($1::bigint[]) OR requested_item_id=ANY($1::bigint[])))""", [source_id, target_id])
            if blocked:
                raise HTTPException(409, "Скин участвует в обмене или аукционе")
            chance = chance_for(source, target)
            success = secrets.randbelow(10000) < chance
            await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2", telegram_id, source_id)
            if success:
                await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING", telegram_id, target_id)
            await db.execute("""INSERT INTO account_events(telegram_id,event,details)
                VALUES($1,$2,$3::jsonb)""", telegram_id, "skin_upgrade_success" if success else "skin_upgrade_failed",
                json.dumps({"source_id":source_id,"target_id":target_id,"chance_percent":round(chance/100,2)}, ensure_ascii=False))
            return {"success": success, "chance_percent": round(chance / 100, 2),
                "source": {"id":source_id,"name":source["name"],"rarity":source["rarity"]},
                "item": {"id":int(target["id"]),"name":target["name"],"rarity":target["rarity"],
                         "type":target["item_type"],"image_url":target["image_url"]} if success else None}

@app.post("/api/market")
async def market_list(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        market_enabled = str(await db.fetchval("SELECT value FROM runtime_settings WHERE key='market_enabled'") or 'true').lower() == 'true'
        if not market_enabled:
            return {"items": [], "enabled": False}
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.price_gold,m.price_stars,m.rarity,
            m.item_type,m.effect_value,m.image_url,m.auctionable,m.tradable,m.game_model,m.skin_name,
            (SELECT COUNT(*) FROM transactions t WHERE t.kind='market' AND t.reference_id LIKE ('market:%:' || m.id::text || ':%')) AS purchase_count,
            EXISTS(SELECT 1 FROM player_inventory i WHERE i.telegram_id=$1 AND i.item_id=m.id) AS owned
            FROM market_items m WHERE m.enabled=TRUE AND m.case_id='' AND m.item_type IN ('weapon_skin','knife_skin','charm','sticker') ORDER BY m.id DESC""", telegram_id)
    return {"items":[{"id":r["id"],"name":r["name"],"description":r["description"],
        "price_gold":str(gold_to_int(r["price_gold"])),"price_stars":int(r["price_stars"]),
        "rarity":r["rarity"],"type":r["item_type"],"effect_value":r["effect_value"],"image_url":r["image_url"],"auctionable":bool(r["auctionable"]),"tradable":bool(r["tradable"]),
        "game_model":r["game_model"],"skin_name":r["skin_name"],"purchase_count":int(r["purchase_count"] or 0),"owned":bool(r["owned"])} for r in rows]}


@app.post("/api/market/buy")
async def market_buy(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    try:
        item_id = int(body.get("item_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный предмет")
    if item_id <= 0:
        raise HTTPException(400, "Некорректный предмет")

    # Lock the player row and perform the balance deduction, inventory insert and
    # transaction log in one SQL statement. This avoids several serial Neon round-trips.
    reference_id = "market:" + str(telegram_id) + ":" + str(item_id) + ":" + secrets.token_hex(8)
    async with pool.acquire() as db:
        market_enabled = str(await db.fetchval("SELECT value FROM runtime_settings WHERE key='market_enabled'") or 'true').lower() == 'true'
        if not market_enabled:
            raise HTTPException(503, "Рынок временно закрыт владельцем проекта")
        result = await db.fetchrow("""WITH locked_player AS MATERIALIZED (
                SELECT telegram_id, substring(gold from 2)::numeric AS balance, is_vip
                FROM players WHERE telegram_id=$1 FOR UPDATE
            ),
            selected_item AS MATERIALIZED (
                SELECT id, name, price_gold::numeric AS base_price
                FROM market_items
                WHERE id=$2 AND enabled=TRUE
                  AND COALESCE(case_id,'')='' AND item_type IN ('weapon_skin','knife_skin','charm','sticker')
            ),
            purchase_state AS MATERIALIZED (
                SELECT lp.balance, lp.is_vip, si.id, si.name,
                    CASE WHEN lp.is_vip THEN GREATEST(1,FLOOR(si.base_price/2))
                         ELSE si.base_price END AS price,
                    EXISTS(SELECT 1 FROM player_inventory i
                           WHERE i.telegram_id=$1 AND i.item_id=si.id) AS owned
                FROM locked_player lp CROSS JOIN selected_item si
            ),
            updated AS (
                UPDATE players p
                SET gold='G'||(ps.balance-ps.price)::text
                FROM purchase_state ps
                WHERE p.telegram_id=$1 AND NOT ps.owned AND ps.price>0 AND ps.balance>=ps.price
                RETURNING p.gold
            ),
            added AS (
                INSERT INTO player_inventory(telegram_id,item_id)
                SELECT $1,$2 FROM updated
                RETURNING item_id
            ),
            logged AS (
                INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                SELECT $1,'market',(-ps.price)::text,'G'||(ps.balance-ps.price)::text,
                    'Покупка: '||ps.name,$3
                FROM purchase_state ps CROSS JOIN added
                RETURNING id
            )
            SELECT EXISTS(SELECT 1 FROM locked_player) AS player_found,
                   EXISTS(SELECT 1 FROM selected_item) AS item_found,
                   COALESCE((SELECT owned FROM purchase_state LIMIT 1),FALSE) AS owned,
                   COALESCE((SELECT balance FROM purchase_state LIMIT 1),0) AS balance,
                   COALESCE((SELECT price FROM purchase_state LIMIT 1),0) AS price,
                   COALESCE((SELECT is_vip FROM purchase_state LIMIT 1),FALSE) AS is_vip,
                   (SELECT gold FROM updated LIMIT 1) AS new_balance,
                   EXISTS(SELECT 1 FROM logged) AS purchased""", telegram_id, item_id, reference_id)

    if not result["player_found"]:
        raise HTTPException(404, "Профиль не найден")
    if not result["item_found"]:
        raise HTTPException(404, "Предмет больше недоступен")
    if result["owned"]:
        raise HTTPException(409, "Этот предмет уже есть в инвентаре")
    if result["price"] <= 0:
        raise HTTPException(400, "Для этого предмета не настроена цена в GOLD")
    if result["balance"] < result["price"]:
        raise HTTPException(400, "Недостаточно GOLD для покупки")
    if not result["purchased"]:
        raise HTTPException(409, "Не удалось завершить покупку. Обнови инвентарь и попробуй снова.")
    return {"success": True, "balance": result["new_balance"], "paid": str(result["price"]),
            "vip_discount": bool(result["is_vip"]),
            "message": "Покупка успешна. Предмет добавлен в инвентарь."}



@app.post("/api/inventory")
async def inventory_list(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id=await authenticated_user(request)
    async with pool.acquire() as db:
        rows=await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.effect_value,m.image_url,m.auctionable,m.tradable,m.game_model,m.skin_name,
            (m.auctionable AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
             AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))) AS auction_available,
            (m.tradable AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
             AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))) AS trade_available,
            i.acquired_at,p.avatar,p.profile_frame,p.nickname_color,p.profile_prefix_item_id,p.profile_nickname_font,p.profile_nickname_effect,p.profile_decoration_item_id,
            EXISTS(SELECT 1 FROM player_equipped_case_items ei WHERE ei.telegram_id=i.telegram_id AND ei.item_id=m.id) AS case_equipped
            FROM player_inventory i JOIN market_items m ON m.id=i.item_id
            JOIN players p ON p.telegram_id=i.telegram_id
            WHERE i.telegram_id=$1 AND m.name NOT IN ('Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд','Ледяной ник') ORDER BY i.acquired_at DESC""",telegram_id)
        player=await db.fetchrow("SELECT avatar,profile_frame,nickname_color,profile_prefix_item_id,profile_nickname_font,profile_nickname_effect,profile_decoration_item_id FROM players WHERE telegram_id=$1",telegram_id)
    active={"avatar":player["avatar"],"frame":player["profile_frame"],"nickname_color":player["nickname_color"],"prefix_item_id":player["profile_prefix_item_id"],"nickname_font":player["profile_nickname_font"],"nickname_effect":player["profile_nickname_effect"],"decoration_item_id":player["profile_decoration_item_id"]}
    items=[]
    for r in rows:
        kind=r["item_type"]
        current={"avatar":r["avatar"],"frame":r["profile_frame"],"nickname_color":r["nickname_color"],"nickname_font":r["profile_nickname_font"],"nickname_effect":r["profile_nickname_effect"]}.get(kind,"")
        if kind=="prefix": equipped=int(r["id"])==int(r["profile_prefix_item_id"] or 0)
        elif kind=="decoration": equipped=int(r["id"])==int(r["profile_decoration_item_id"] or 0)
        elif kind=="nickname_color": equipped=bool(r["effect_value"] and (r["effect_value"]==r["profile_nickname_effect"] or r["effect_value"]==r["nickname_color"]))
        elif kind in {"avatar","frame","nickname_font"}: equipped=bool(r["effect_value"] and current==r["effect_value"])
        else: equipped=bool(r["case_equipped"])
        items.append({"id":r["id"],"name":r["name"],"description":r["description"],"rarity":r["rarity"],"game_model":r["game_model"],"skin_name":r["skin_name"],
            "type":kind,"effect_value":r["effect_value"],"image_url":r["image_url"],"auctionable":bool(r["auctionable"]),"tradable":bool(r["tradable"]),"auction_available":bool(r["auction_available"]),"trade_available":bool(r["trade_available"]),"equipped":equipped,
            "acquired_at":r["acquired_at"].isoformat()})
    return {"items":items,"active":active}


@app.post("/api/inventory/equip")
async def inventory_equip(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body,telegram_id=await authenticated_user(request)
    try:
        item_id=int(body.get("item_id",0))
    except (TypeError,ValueError):
        raise HTTPException(400,"Некорректный предмет")
    action=str(body.get("action","equip")).lower()
    if action not in {"equip","unequip"}:
        raise HTTPException(400,"Неизвестное действие")
    async with pool.acquire() as db:
        item=await db.fetchrow("""SELECT m.item_type,m.effect_value,m.image_url FROM market_items m
            JOIN player_inventory i ON i.item_id=m.id
            WHERE i.telegram_id=$1 AND m.id=$2""",telegram_id,item_id)
        if not item:
            raise HTTPException(404,"Предмет не найден в инвентаре")
        kind=item["item_type"]
        if kind=="decoration":
            await db.execute("UPDATE players SET profile_decoration_item_id=$1 WHERE telegram_id=$2",None if action=="unequip" else item_id,telegram_id)
            return {"success":True,"message":"Украшение снято" if action=="unequip" else "Украшение установлено на аватар"}
        if kind=="nickname_font":
            await db.execute("UPDATE players SET profile_nickname_font=$1 WHERE telegram_id=$2","default" if action=="unequip" else item["effect_value"],telegram_id)
            return {"success":True,"message":"Шрифт сброшен" if action=="unequip" else "Шрифт ника установлен"}
        if kind=="nickname_color":
            if action=="unequip":
                await db.execute("UPDATE players SET profile_nickname_effect='',nickname_color='' WHERE telegram_id=$1",telegram_id)
                return {"success":True,"message":"Цвет ника снят"}
            effect=item["effect_value"] if item["effect_value"] in {"gold","fire","ice","neon","rainbow","emerald","violet","crimson","ocean","aurora","silver","toxic","sunset"} else ""
            if effect:
                await db.execute("UPDATE players SET profile_nickname_effect=$1,nickname_color='' WHERE telegram_id=$2",effect,telegram_id)
                return {"success":True,"message":"Эффект ника установлен"}
            if not re.match(r"^#[0-9a-fA-F]{3,8}$",str(item["effect_value"] or "")):
                raise HTTPException(400,"Для цвета ника укажи корректный HEX-код")
            await db.execute("UPDATE players SET nickname_color=$1,profile_nickname_effect='' WHERE telegram_id=$2",item["effect_value"],telegram_id)
            return {"success":True,"message":"Цвет ника установлен"}
        if kind=="prefix":
            if action=="unequip":
                if str(telegram_id)==OWNER_TELEGRAM_ID or await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1)",telegram_id):
                    raise HTTPException(403,"Ролевой префикс нельзя снять")
                await db.execute("UPDATE players SET profile_prefix_item_id=NULL WHERE telegram_id=$1",telegram_id)
                return {"success":True,"message":"Префикс снят"}
            if str(telegram_id)==OWNER_TELEGRAM_ID:
                required_prefix_id=await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Разработчик' ORDER BY id LIMIT 1")
                if required_prefix_id and item_id!=int(required_prefix_id):
                    raise HTTPException(403,"Префикс разработчика является постоянным")
            elif await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1)",telegram_id):
                required_prefix_id=await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1")
                if required_prefix_id and item_id!=int(required_prefix_id):
                    raise HTTPException(403,"Префикс администратора закреплён за ролью")
            await db.execute("UPDATE players SET profile_prefix_item_id=$1 WHERE telegram_id=$2",item_id,telegram_id)
            return {"success":True,"message":"Префикс установлен рядом с ником"}
        if kind in {"avatar","frame"}:
            column="avatar" if kind=="avatar" else "profile_frame"
            if action=="unequip":
                await db.execute(f"UPDATE players SET {column}='' WHERE telegram_id=$1",telegram_id)
                return {"success":True,"message":"Предмет снят"}
            appearance=item["image_url"] if kind=="avatar" and item["image_url"] else item["effect_value"]
            if not appearance:
                raise HTTPException(400,"У предмета не настроен внешний вид")
            await db.execute(f"UPDATE players SET {column}=$1 WHERE telegram_id=$2",appearance,telegram_id)
            return {"success":True,"message":"Предмет применён к профилю"}
        if action=="unequip":
            await db.execute("DELETE FROM player_equipped_case_items WHERE telegram_id=$1 AND item_id=$2",telegram_id,item_id)
            return {"success":True,"message":"Предмет снят"}
        await db.execute("""INSERT INTO player_equipped_case_items(telegram_id,item_id,item_type) VALUES($1,$2,$3)
            ON CONFLICT(telegram_id,item_type) DO UPDATE SET item_id=EXCLUDED.item_id,created_at=NOW()""",telegram_id,item_id,kind)
        return {"success":True,"message":"Предмет надет"}


@app.post("/api/admin/cases")
async def admin_cases(request: Request):
    body, admin_id = await require_owner(request)
    action = str(body.get("action", "list"))
    async with pool.acquire() as db:
        definitions = await load_case_definitions(db)
        if action == "save":
            case_id = str(body.get("case_id", ""))
            if case_id not in definitions:
                raise HTTPException(400, "Неизвестный кейс")
            try:
                price = int(body.get("price_gold", 0))
                knife_weight = int(body.get("knife_weight", 0))
                odds_raw = body.get("odds", {})
                odds = {rarity: int(odds_raw.get(rarity, 0)) for rarity in CASE_RARITIES}
            except (TypeError, ValueError, AttributeError):
                raise HTTPException(400, "Цена и веса выпадения должны быть целыми числами")
            enabled = bool(body.get("enabled", False))
            if price < 0 or knife_weight < 0 or knife_weight >= 200 or any(v < 0 for v in odds.values()):
                raise HTTPException(400, "Цена и шансы должны быть неотрицательными; шанс ножей должен быть меньше 2%.")
            if enabled and (price <= 0 or sum(odds.values()) + knife_weight != 10000):
                raise HTTPException(400, "Для включения кейса задай цену и сумму весов ровно 10000 (включая шанс ножей).")
            definitions[case_id].update({"price": price, "knife_weight": knife_weight, "odds": odds, "enabled": enabled})
            await db.execute("UPDATE runtime_settings SET value=$1,updated_at=NOW() WHERE key='case_definitions_v1'",
                json.dumps(definitions, ensure_ascii=False))
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'case_config_save',$2::jsonb)",
                admin_id, json.dumps({"case_id": case_id, "enabled": enabled, "price": price}, ensure_ascii=False))
        return {"cases": [{"id": key, **definitions[key]} for key in CASE_DISPLAY_ORDER if key in definitions]}


@app.post("/api/admin/market")
async def admin_market(request: Request):
    body, admin_id = await require_owner(request)
    action=str(body.get("action","list"))
    async with pool.acquire() as db:
        if action=="toggle_market":
            current = str(await db.fetchval("SELECT value FROM runtime_settings WHERE key='market_enabled'") or 'true').lower() == 'true'
            market_enabled = not current
            await db.execute("INSERT INTO runtime_settings(key,value,updated_at) VALUES('market_enabled',$1,NOW()) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()", 'true' if market_enabled else 'false')
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'market_master_toggle',$2::jsonb)",admin_id,json.dumps({"enabled":market_enabled}))
        elif action=="toggle":
            item_id=int(body.get("id",0))
            await db.execute("UPDATE market_items SET enabled=NOT enabled,updated_at=NOW() WHERE id=$1",item_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id) VALUES($1,'market_toggle',$2)",admin_id,item_id)
        elif action=="delete":
            item_id=int(body.get("id",0))
            owned=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM player_inventory WHERE item_id=$1)
                OR EXISTS(SELECT 1 FROM daily_showcase_days WHERE item_id=$1)
                OR EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1)
                OR EXISTS(SELECT 1 FROM trade_offers WHERE offered_item_id=$1 OR requested_item_id=$1)""",item_id)
            if owned:
                await db.execute("UPDATE market_items SET enabled=FALSE,updated_at=NOW() WHERE id=$1",item_id)
            else:
                await db.execute("DELETE FROM market_items WHERE id=$1",item_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'market_delete',$2,$3::jsonb)",admin_id,item_id,json.dumps({"archived":bool(owned)}))
        elif action=="save":
            item_id=int(body.get("id",0) or 0)
            name=str(body.get("name","")).strip()[:100]
            description=str(body.get("description","")).strip()[:500]
            rarity=str(body.get("rarity","Обычный")).strip()[:40]
            item_type=str(body.get("item_type","collectible")).strip()
            case_id=str(body.get("case_id","")).strip()[:60]
            game_model=str(body.get("game_model","")).strip()[:100]
            skin_name=str(body.get("skin_name","")).strip()[:120]
            try: drop_weight=max(1,min(100000,int(body.get("drop_weight",100))))
            except (TypeError,ValueError): raise HTTPException(400,"Вес выпадения должен быть числом")
            effect_value=str(body.get("effect_value","")).strip()[:120]
            image_url=str(body.get("image_url","")).strip()[:1000]
            auctionable=bool(body.get("auctionable",True)); tradable=bool(body.get("tradable",True))
            if image_url and not image_url.startswith(("https://","http://","/static/items/")): raise HTTPException(400,"Изображение должно быть ссылкой HTTP(S) или локальным файлом каталога предметов")
            if item_type not in {"weapon_skin","knife_skin","glove_skin","charm","sticker"}: raise HTTPException(400,"Разрешены только предметы Standoff 2")
            if item_type in {"weapon_skin","knife_skin","glove_skin","charm","sticker"}:
                known_cases = await load_case_definitions(db)
                if case_id not in known_cases: raise HTTPException(400,"Выбери корректный кейс для предмета Standoff 2")
                if not game_model or not skin_name or not image_url: raise HTTPException(400,"Для предмета Standoff 2 нужны модель, название скина и ссылка на изображение")
            elif case_id or game_model or skin_name:
                raise HTTPException(400,"Поля Standoff 2 доступны только для игровых скинов, брелоков и наклеек")
            if item_type=="avatar" and not image_url and not effect_value: raise HTTPException(400,"Для аватара укажи ссылку на изображение")
            if item_type=="nickname_font" and effect_value not in {"default","serif","rounded","mono","display"}: raise HTTPException(400,"Выбери один из доступных шрифтов ника")
            if item_type=="nickname_color" and effect_value not in {"gold","fire","ice","neon","rainbow","emerald","violet","crimson","ocean","aurora","silver","toxic","sunset"} and not re.match(r"^#[0-9a-fA-F]{3,8}$",effect_value): raise HTTPException(400,"Для цвета/эффекта ника укажи HEX-код или один из эффектов: gold, fire, ice, neon, rainbow, emerald, violet, crimson, ocean, aurora, silver, toxic, sunset")
            if item_type=="decoration" and not effect_value and not image_url: raise HTTPException(400,"Для украшения укажи символ или ссылку на изображение")
            if item_type=="prefix" and (not effect_value or not description): raise HTTPException(400,"Для префикса укажи символ в значении эффекта и пояснение в описании")
            if item_type=="frame" and (len(effect_value) not in {4,7,9} or not effect_value.startswith("#") or any(ch not in "0123456789abcdefABCDEF" for ch in effect_value[1:])):
                raise HTTPException(400,"Для рамки укажи HEX-цвет, например #ffcc66")
            try: gold=int(body.get("price_gold",0)); stars=int(body.get("price_stars",0))
            except (TypeError,ValueError): raise HTTPException(400,"Цена должна быть числом")
            enabled=bool(body.get("enabled",True))
            if not name or gold<0 or stars<0: raise HTTPException(400,"Проверь название и цены")
            if item_id:
                await db.execute("""UPDATE market_items SET name=$1,description=$2,price_gold=$3,price_stars=$4,rarity=$5,enabled=$6,item_type=$7,effect_value=$8,image_url=$9,auctionable=$10,tradable=$11,case_id=$12,game_model=$13,skin_name=$14,drop_weight=$15,updated_at=NOW() WHERE id=$16""",name,description,str(gold),stars,rarity,enabled,item_type,effect_value,image_url,auctionable,tradable,case_id,game_model,skin_name,drop_weight,item_id)
            else:
                await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,image_url,auctionable,tradable,case_id,game_model,skin_name,drop_weight) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)""",name,description,str(gold),stars,rarity,enabled,item_type,effect_value,image_url,auctionable,tradable,case_id,game_model,skin_name,drop_weight)
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'market_save',$2::jsonb)",admin_id,json.dumps({"id":item_id,"name":name}))
        market_enabled = str(await db.fetchval("SELECT value FROM runtime_settings WHERE key='market_enabled'") or 'true').lower() == 'true'
        rows=await db.fetch("""SELECT id,name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,image_url,auctionable,tradable,case_id,game_model,skin_name,drop_weight
            FROM market_items WHERE item_type IN ('weapon_skin','knife_skin','charm','sticker') ORDER BY id DESC""")
    return {"items":[{"id":r["id"],"name":r["name"],"description":r["description"],"price_gold":str(gold_to_int(r["price_gold"])),"price_stars":r["price_stars"],"rarity":r["rarity"],"enabled":r["enabled"],"type":r["item_type"],"effect_value":r["effect_value"],"image_url":r["image_url"],"auctionable":r["auctionable"],"tradable":r["tradable"],"case_id":r["case_id"],"game_model":r["game_model"],"skin_name":r["skin_name"],"drop_weight":r["drop_weight"]} for r in rows],"market_enabled":market_enabled}


@app.post("/api/admin/broadcast")
async def admin_broadcast(request: Request):
    body, admin_id = await require_owner(request)
    message_text = str(body.get("message", "")).strip()
    if not message_text or len(message_text) > 3500:
        raise HTTPException(400, "Сообщение должно содержать от 1 до 3500 символов")
    if not bot:
        raise HTTPException(503, "Telegram-бот не настроен")
    ids = await pool.fetch("SELECT telegram_id FROM players ORDER BY telegram_id")
    sent = 0
    failed = 0
    for row in ids:
        try:
            await bot.send_message(chat_id=row["telegram_id"], text=message_text)
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.04)
    async with pool.acquire() as db:
        await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'broadcast',$2::jsonb)",
            admin_id, json.dumps({"message":message_text[:500],"sent":sent,"failed":failed}))
    return {"sent":sent,"failed":failed,"total":len(ids)}





@app.post("/api/avatar/upload")
async def upload_avatar(request: Request):
    body,tid=await authenticated_user(request)
    data=str(body.get("data_url","")).strip()
    match=re.fullmatch(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)",data)
    if not match: raise HTTPException(400,"Поддерживаются только PNG, JPG и WEBP")
    try: raw=base64.b64decode(match.group(2),validate=True)
    except Exception: raise HTTPException(400,"Файл изображения повреждён")
    if len(raw)>400*1024: raise HTTPException(413,"Размер аватара не должен превышать 400 КБ")
    mime=match.group(1)
    valid=(mime=="png" and raw.startswith(b"\x89PNG\r\n\x1a\n")) or (mime=="jpeg" and raw.startswith(b"\xff\xd8\xff")) or (mime=="webp" and raw.startswith(b"RIFF") and raw[8:12]==b"WEBP")
    if not valid: raise HTTPException(400,"Формат файла не соответствует изображению")
    await pool.execute("UPDATE players SET avatar=$1 WHERE telegram_id=$2",data,tid)
    return {"success":True,"avatar":data}


@app.post("/api/account/delete")
async def delete_account(request: Request):
    _, telegram_id = await authenticated_user(request)
    if ADMIN_TELEGRAM_ID and str(telegram_id) == ADMIN_TELEGRAM_ID:
        raise HTTPException(400, "Владелец не может удалить аккаунт через эту функцию")
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow("SELECT is_deleted FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Аккаунт не найден")
            if player["is_deleted"]:
                return {"success": True}
            await db.execute("UPDATE players SET is_deleted=TRUE,deleted_at=NOW() WHERE telegram_id=$1", telegram_id)
            await db.execute("UPDATE trade_offers SET status='cancelled',updated_at=NOW() WHERE status='pending' AND (from_user=$1 OR to_user=$1)",telegram_id)
            await db.execute("UPDATE auction_listings SET status='cancelled' WHERE seller_id=$1 AND status='active' AND highest_bidder IS NULL",telegram_id)
            await db.execute("UPDATE auction_listings SET ends_at=NOW() WHERE seller_id=$1 AND status='active' AND highest_bidder IS NOT NULL",telegram_id)
            bids=await db.fetch("SELECT id,current_bid FROM auction_listings WHERE highest_bidder=$1 AND status='active' FOR UPDATE",telegram_id)
            for bid_row in bids:
                amount=gold_to_int(bid_row["current_bid"])
                if amount:
                    current=await db.fetchval("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
                    balance=gold_to_int(current)+amount
                    await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(balance),telegram_id)
                    await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Возврат ставки при удалении аккаунта',$4)",telegram_id,str(amount),"G"+str(balance),"auction:delete-refund:"+str(bid_row["id"])+":"+secrets.token_hex(4))
                await db.execute("UPDATE auction_listings SET highest_bidder=NULL,current_bid='0' WHERE id=$1",bid_row["id"])
            await db.execute("INSERT INTO account_events(telegram_id,event) VALUES($1,'deleted')", telegram_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'account_deleted',$2,'{}'::jsonb)", int(ADMIN_TELEGRAM_ID or 0), telegram_id)
    return {"success": True, "message": "Аккаунт удалён. Для восстановления обратись к владельцу."}


@app.post("/api/admin/deleted-accounts")
async def admin_deleted_accounts(request: Request):
    _, admin_id = await require_owner(request)
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT telegram_id,player_id,username,first_name,deleted_at
            FROM players WHERE is_deleted=TRUE ORDER BY deleted_at DESC LIMIT 100""")
    return {"players":[{"telegram_id":r["telegram_id"],"player_id":r["player_id"],"username":r["username"],
        "first_name":r["first_name"],"deleted_at":r["deleted_at"].isoformat() if r["deleted_at"] else None} for r in rows]}


@app.post("/api/admin/account/restore")
async def admin_restore_account(request: Request):
    body, admin_id = await require_owner(request)
    try: target_id=int(body.get("telegram_id",0))
    except (TypeError,ValueError): raise HTTPException(400,"Некорректный Telegram ID")
    async with pool.acquire() as db:
        async with db.transaction():
            row=await db.fetchrow("SELECT is_deleted FROM players WHERE telegram_id=$1 FOR UPDATE",target_id)
            if not row: raise HTTPException(404,"Аккаунт не найден")
            if not row["is_deleted"]: raise HTTPException(409,"Аккаунт уже активен")
            await db.execute("UPDATE players SET is_deleted=FALSE,deleted_at=NULL WHERE telegram_id=$1",target_id)
            await db.execute("INSERT INTO account_events(telegram_id,event,details) VALUES($1,'restored',$2::jsonb)",target_id,json.dumps({"admin_id":admin_id}))
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'account_restored',$2,'{}'::jsonb)",admin_id,target_id)
    return {"success":True,"message":"Аккаунт восстановлен. Прогресс и баланс сохранены."}


@app.post("/api/admin/account/reset")
async def admin_reset_account(request: Request):
    body, admin_id = await require_owner(request)
    scope = str(body.get("scope", "")).strip().lower()
    confirmation = str(body.get("confirmation", "")).strip()
    if scope == "player":
        try:
            target_id = int(body.get("target_id", 0))
        except (TypeError, ValueError):
            raise HTTPException(400, "Некорректный Telegram ID")
        if target_id <= 0:
            raise HTTPException(400, "Некорректный Telegram ID")
        if confirmation != "ОБНУЛИТЬ АККАУНТ " + str(target_id):
            raise HTTPException(400, "Подтверждение не совпадает. Аккаунт не изменён.")
    elif scope == "all":
        target_id = None
        if confirmation != "ОБНУЛИТЬ ВСЕ АККАУНТЫ":
            raise HTTPException(400, "Подтверждение не совпадает. Аккаунты не изменены.")
    else:
        raise HTTPException(400, "Неизвестный режим сброса")

    async with pool.acquire() as db:
        async with db.transaction():
            if scope == "player":
                player = await db.fetchrow(
                    "SELECT telegram_id FROM players WHERE telegram_id=$1 FOR UPDATE", target_id
                )
                if not player:
                    raise HTTPException(404, "Игрок не найден")
                target_ids = [target_id]
                # Cancel marketplace activity involving this player without creating refunds.
                await db.execute("""UPDATE trade_offers SET status='cancelled',updated_at=NOW()
                    WHERE status='pending' AND (from_user=$1 OR to_user=$1)""", target_id)
                await db.execute("""UPDATE auction_listings
                    SET status=CASE WHEN seller_id=$1 THEN 'cancelled' ELSE status END,
                        highest_bidder=CASE WHEN highest_bidder=$1 THEN NULL ELSE highest_bidder END,
                        current_bid=CASE WHEN highest_bidder=$1 THEN '0' ELSE current_bid END
                    WHERE status='active' AND (seller_id=$1 OR highest_bidder=$1)""", target_id)
            else:
                target_ids = [int(row["telegram_id"]) for row in await db.fetch(
                    "SELECT telegram_id FROM players ORDER BY telegram_id FOR UPDATE"
                )]
                await db.execute("UPDATE trade_offers SET status='cancelled',updated_at=NOW() WHERE status='pending'")
                await db.execute("""UPDATE auction_listings SET status='cancelled',
                    highest_bidder=NULL,current_bid='0' WHERE status='active'""")

            # Remove all player-owned history and progress. Shared catalog/settings remain untouched.
            player_tables = (
                "slot_games", "casino_games", "crash_bets", "transactions",
                "daily_claims", "progress_claims", "player_task_titles", "player_equipped_titles",
                "player_inventory", "player_equipped_case_items", "promo_code_claims", "global_chat_messages", "chat_mutes",
            )
            for table in player_tables:
                if scope == "all":
                    await db.execute(f"DELETE FROM {table}")
                else:
                    await db.execute(f"DELETE FROM {table} WHERE telegram_id=$1", target_id)

            if scope == "all":
                await db.execute("""UPDATE players SET gold='G1000',xp=0,level=1,
                    is_banned=FALSE,is_deleted=FALSE,deleted_at=NULL,ban_reason='',ban_until=NULL,
                    warning_count=0,is_vip=FALSE,avatar='',profile_frame='',nickname_color='',
                    profile_prefix_item_id=NULL,profile_nickname_font='default',
                    profile_nickname_effect='',profile_decoration_item_id=NULL""")
                await db.execute("""UPDATE player_records SET gold_balance=1000,games_played=0,wins=0,
                    biggest_win=0,updated_at=NOW()""")
                await db.execute("UPDATE promo_codes SET used_count=0")
                await db.execute("""INSERT INTO admin_actions(admin_id,action,details)
                    VALUES($1,'accounts_reset_all',$2::jsonb)""",
                    admin_id, json.dumps({"accounts": len(target_ids), "preserved": ["telegram_id", "player_id", "admin_users", "identity"]}))
            else:
                await db.execute("""UPDATE players SET gold='G1000',xp=0,level=1,
                    is_banned=FALSE,is_deleted=FALSE,deleted_at=NULL,ban_reason='',ban_until=NULL,
                    warning_count=0,is_vip=FALSE,avatar='',profile_frame='',nickname_color='',
                    profile_prefix_item_id=NULL,profile_nickname_font='default',
                    profile_nickname_effect='',profile_decoration_item_id=NULL
                    WHERE telegram_id=$1""", target_id)
                await db.execute("""UPDATE player_records SET gold_balance=1000,games_played=0,wins=0,
                    biggest_win=0,updated_at=NOW() WHERE telegram_id=$1""", target_id)
                await db.execute("""UPDATE promo_codes SET used_count=(
                    SELECT COUNT(*) FROM promo_code_claims WHERE code_id=promo_codes.id)""")
                await db.execute("""INSERT INTO account_events(telegram_id,event,details)
                    VALUES($1,'account_reset',$2::jsonb)""",
                    target_id, json.dumps({"admin_id": admin_id}))
                await db.execute("""INSERT INTO admin_actions(admin_id,action,target_id,details)
                    VALUES($1,'account_reset',$2,$3::jsonb)""",
                    admin_id, target_id, json.dumps({"scope": "player"}))

    return {"success": True, "scope": scope, "accounts": len(target_ids),
        "message": ("Все аккаунты возвращены к начальному состоянию." if scope == "all" else "Аккаунт игрока возвращён к начальному состоянию.") +
        " Telegram-привязки и постоянные ID сохранены."}


@app.post("/api/activity")
async def activity_history(request: Request):
    body, telegram_id = await authenticated_user(request)
    category=str(body.get("category","all"))
    date_from=str(body.get("date_from",""))[:10] or None
    date_to=str(body.get("date_to",""))[:10] or None
    async with pool.acquire() as db:
        tx=await db.fetch("""SELECT kind AS category,amount::numeric AS amount,description,created_at
            FROM transactions WHERE telegram_id=$1 AND kind<>'game'
            AND ($2='all' OR ($2='purchases' AND kind IN ('market','purchase')) OR
                 ($2='spending' AND amount::numeric<0) OR ($2='credits' AND amount::numeric>0) OR
                 ($2='trades' AND kind='trade') OR ($2='auction' AND kind='auction'))
            AND ($3::date IS NULL OR created_at >= $3::date)
            AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            ORDER BY created_at DESC LIMIT 100""",telegram_id,category,date_from,date_to)
        games=await db.fetch("""SELECT 'game' AS category,net::numeric AS amount,
            CASE WHEN net::numeric>0 THEN 'Выигрыш · '||game ELSE 'Проигрыш · '||game END AS description,created_at
            FROM casino_games WHERE telegram_id=$1 AND
            ($2='all' OR ($2='wins' AND net::numeric>0) OR ($2='losses' AND net::numeric<0))
            AND ($3::date IS NULL OR created_at >= $3::date) AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            UNION ALL
            SELECT 'game',net::numeric,CASE WHEN net::numeric>0 THEN 'Выигрыш · Слоты' ELSE 'Проигрыш · Слоты' END,created_at
            FROM slot_games WHERE telegram_id=$1 AND
            ($2='all' OR ($2='wins' AND net::numeric>0) OR ($2='losses' AND net::numeric<0))
            AND ($3::date IS NULL OR created_at >= $3::date) AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            ORDER BY created_at DESC LIMIT 100""",telegram_id,category,date_from,date_to)
    items=[{"category":r["category"],"amount":int(r["amount"]),"description":r["description"],"created_at":r["created_at"].isoformat()} for r in list(tx)+list(games)]
    items.sort(key=lambda x:x["created_at"],reverse=True)
    return {"items":items[:150]}


@app.post("/api/promo/redeem")
async def redeem_promo(request: Request):
    body, telegram_id = await authenticated_user(request)
    code=str(body.get("code","")).strip().upper()[:40]
    if not code: raise HTTPException(400,"Введи промокод")
    async with pool.acquire() as db:
        async with db.transaction():
            promo=await db.fetchrow("SELECT * FROM promo_codes WHERE code=$1 AND enabled=TRUE AND (expires_at IS NULL OR expires_at>NOW()) FOR UPDATE",code)
            if not promo: raise HTTPException(404,"Промокод не найден или срок его действия истёк")
            if promo["max_uses"]>0 and promo["used_count"]>=promo["max_uses"]: raise HTTPException(409,"Лимит активаций промокода исчерпан")
            already=await db.fetchval("SELECT EXISTS(SELECT 1 FROM promo_code_claims WHERE code_id=$1 AND telegram_id=$2)",promo["id"],telegram_id)
            if already: raise HTTPException(409,"Ты уже активировал этот промокод")
            player=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
            amount=gold_to_int(promo["reward_gold"]); balance=gold_to_int(player["gold"])+amount
            await db.execute("INSERT INTO promo_code_claims(code_id,telegram_id) VALUES($1,$2)",promo["id"],telegram_id)
            await db.execute("UPDATE promo_codes SET used_count=used_count+1 WHERE id=$1",promo["id"])
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(balance),telegram_id)
            await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'promo',$2,$3,$4,$5)",telegram_id,str(amount),"G"+str(balance),"Промокод: "+code,"promo:"+str(promo["id"])+":"+str(telegram_id))
    return {"success":True,"amount":amount,"balance":str(balance),"message":"Промокод активирован!"}


@app.post("/api/admin/promos")
async def admin_promos(request: Request):
    body, admin_id=await require_owner(request)
    action=str(body.get("action","list"))
    async with pool.acquire() as db:
        if action=="save":
            promo_id=int(body.get("id",0) or 0)
            code=str(body.get("code","")).strip().upper()[:40]
            try: reward=int(body.get("reward_gold",0)); limit=int(body.get("max_uses",0))
            except (TypeError,ValueError): raise HTTPException(400,"Награда и лимит должны быть числами")
            if not code or not code.replace("_","").isalnum() or reward<=0 or limit<0: raise HTTPException(400,"Проверь код, награду и лимит")
            expires_raw=str(body.get("expires_at","")).strip()
            expires=datetime.fromisoformat(expires_raw.replace("Z","+00:00")) if expires_raw else None
            if expires and expires.tzinfo is None: expires=expires.replace(tzinfo=timezone.utc)
            if promo_id:
                await db.execute("UPDATE promo_codes SET code=$1,reward_gold=$2,max_uses=$3,expires_at=$4,enabled=$5 WHERE id=$6",code,str(reward),limit,expires,bool(body.get("enabled",True)),promo_id)
            else:
                await db.execute("INSERT INTO promo_codes(code,reward_gold,max_uses,expires_at) VALUES($1,$2,$3,$4)",code,str(reward),limit,expires)
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'promo_save',$2::jsonb)",admin_id,json.dumps({"code":code,"reward":reward,"max_uses":limit}))
        elif action=="toggle":
            promo_id=int(body.get("id",0))
            await db.execute("UPDATE promo_codes SET enabled=NOT enabled WHERE id=$1",promo_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id) VALUES($1,'promo_toggle',$2)",admin_id,promo_id)
        elif action=="delete":
            promo_id=int(body.get("id",0))
            await db.execute("DELETE FROM promo_code_claims WHERE code_id=$1",promo_id)
            await db.execute("DELETE FROM promo_codes WHERE id=$1",promo_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id) VALUES($1,'promo_delete',$2)",admin_id,promo_id)
        rows=await db.fetch("SELECT id,code,reward_gold,max_uses,used_count,enabled,expires_at FROM promo_codes ORDER BY id DESC")
    return {"promos":[{"id":r["id"],"code":r["code"],"reward_gold":str(gold_to_int(r["reward_gold"])),"max_uses":r["max_uses"],"used_count":r["used_count"],"enabled":r["enabled"],"expires_at":r["expires_at"].isoformat() if r["expires_at"] else None} for r in rows]}


@app.post("/api/daily-showcase")
async def daily_showcase(request: Request):
    _, telegram_id=await authenticated_user(request)
    async with pool.acquire() as db:
        async with db.transaction():
            day=await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
            chosen=await db.fetchval("SELECT item_id FROM daily_showcase_days WHERE show_date=$1",day)
            if chosen is None:
                count=await db.fetchval("SELECT COUNT(*) FROM market_items WHERE enabled=TRUE")
                if count:
                    offset=await db.fetchval("SELECT (EXTRACT(EPOCH FROM $1::date)::bigint / 86400) % $2",day,count)
                    candidate=await db.fetchval("SELECT id FROM market_items WHERE enabled=TRUE ORDER BY id OFFSET $1 LIMIT 1",int(offset))
                    if candidate is not None:
                        await db.execute("INSERT INTO daily_showcase_days(show_date,item_id) VALUES($1,$2) ON CONFLICT(show_date) DO NOTHING",day,candidate)
                        chosen=await db.fetchval("SELECT item_id FROM daily_showcase_days WHERE show_date=$1",day)
            row=await db.fetchrow("""SELECT id,name,description,price_gold,price_stars,rarity,item_type,effect_value,image_url,
                EXISTS(SELECT 1 FROM player_inventory i WHERE i.telegram_id=$2 AND i.item_id=market_items.id) AS owned
                FROM market_items WHERE id=$1""",chosen,telegram_id) if chosen else None
            if row:
                item={"id":row["id"],"name":row["name"],"description":row["description"],"price_gold":str(gold_to_int(row["price_gold"])),"price_stars":row["price_stars"],"rarity":row["rarity"],"type":row["item_type"],"effect_value":row["effect_value"],"image_url":row["image_url"],"owned":bool(row["owned"])}
            else:
                item=None
        leaders=await db.fetch("""WITH daily AS (
            SELECT telegram_id,SUM(net::numeric) AS net FROM (
                SELECT telegram_id,net,created_at FROM slot_games
                UNION ALL SELECT telegram_id,net,created_at FROM casino_games
            ) g WHERE created_at >= (NOW() AT TIME ZONE 'UTC')::date
            GROUP BY telegram_id HAVING COUNT(*)>0
        ) SELECT p.player_id,p.first_name,p.username,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,d.net,
          CASE WHEN p.telegram_id::text=$1 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE((SELECT string_agg(et.title,' · ' ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),COALESCE(mi.effect_value,'')) END AS prefix_value,
          CASE WHEN p.telegram_id::text=$1 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' ELSE COALESCE(mi.description,'') END AS prefix_description
          FROM daily d JOIN players p ON p.telegram_id=d.telegram_id
          LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
          LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
          WHERE p.is_deleted=FALSE ORDER BY d.net DESC LIMIT 3""",OWNER_TELEGRAM_ID)
    return {"item":item,"leaders":[{"id":r["player_id"],"name":r["first_name"] or r["username"] or "Игрок","prefix":r["prefix_value"] or "","prefix_description":r["prefix_description"] or "","nickname_color":r["nickname_color"] or "","nickname_font":r["profile_nickname_font"] or "default","nickname_effect":r["profile_nickname_effect"] or "","net":str(int(r["net"]))} for r in leaders],"refresh_at":"00:00 UTC"}



async def dynamic_skin_price_loop():
    """Move every priced skin independently; rarity never affects direction or frequency."""
    rng = random.SystemRandom()
    while True:
        try:
            async with pool.acquire() as db:
                async with db.transaction():
                    due = await db.fetch("""SELECT id,price_gold,base_price_gold,price_min_gold,price_max_gold
                        FROM market_items
                        WHERE item_type=ANY($1::text[])
                          AND enabled=TRUE
                          AND regexp_replace(price_gold,'[^0-9]','','g') ~ '^[1-9][0-9]*    while True:
        try: await settle_expired_auctions()
        except Exception: log.exception("Auction settlement failed")
        await asyncio.sleep(30)


async def settle_expired_auctions():
    async with pool.acquire() as db:
        async with db.transaction():
            rows=await db.fetch("SELECT id,seller_id,item_id,current_bid,highest_bidder FROM auction_listings WHERE status='active' AND ends_at<=NOW() FOR UPDATE SKIP LOCKED")
            for r in rows:
                if r["highest_bidder"] and gold_to_int(r["current_bid"])>0:
                    amount=gold_to_int(r["current_bid"])
                    seller=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",r["seller_id"])
                    if seller:
                        bal=gold_to_int(seller["gold"])+amount
                        await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(bal),r["seller_id"])
                        await db.execute("UPDATE player_inventory SET telegram_id=$1 WHERE telegram_id=$2 AND item_id=$3",r["highest_bidder"],r["seller_id"],r["item_id"])
                        await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Продажа предмета на аукционе',$4)",r["seller_id"],str(amount),"G"+str(bal),"auction:seller:"+str(r["id"]))
                await db.execute("UPDATE auction_listings SET status='finished' WHERE id=$1",r["id"])


@app.post("/api/auction")
async def auction_api(request: Request):
    body,tid=await authenticated_user(request)
    action=str(body.get("action","list"))
    if action != "list":
        raise HTTPException(503, "Аукцион временно закрыт вместе с рынком")
    async with pool.acquire() as db:
        if action=="create":
            try: item_id=int(body.get("item_id",0)); start=int(body.get("starting_price",0)); hours=int(body.get("hours",24))
            except (TypeError,ValueError): raise HTTPException(400,"Проверь цену и срок")
            if start<10000 or not 1<=hours<=72: raise HTTPException(400,"Минимум 10 000 GOLD, срок 1–72 часа")
            async with db.transaction():
                item=await db.fetchrow("SELECT m.auctionable FROM market_items m JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2 FOR UPDATE",tid,item_id)
                if not item or not item["auctionable"]: raise HTTPException(403,"Предмет нельзя выставить на аукцион")
                locked=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1 AND status='active')
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=$1 OR requested_item_id=$1))""",item_id)
                if locked: raise HTTPException(409,"Предмет уже участвует в другой операции")
                await db.execute("INSERT INTO auction_listings(seller_id,item_id,starting_price,ends_at) VALUES($1,$2,$3,NOW()+($4::text||' hours')::interval)",tid,item_id,str(start),hours)
        elif action=="bid":
            try: lid=int(body.get("listing_id",0)); bid=int(body.get("bid",0))
            except (TypeError,ValueError): raise HTTPException(400,"Некорректная ставка")
            async with db.transaction():
                a=await db.fetchrow("SELECT * FROM auction_listings WHERE id=$1 AND status='active' FOR UPDATE",lid)
                if not a or a["ends_at"]<=datetime.now(timezone.utc): raise HTTPException(404,"Аукцион завершён")
                if a["seller_id"]==tid: raise HTTPException(400,"Нельзя делать ставку на свой предмет")
                already_owns=await db.fetchval("SELECT EXISTS(SELECT 1 FROM player_inventory WHERE telegram_id=$1 AND item_id=$2)",tid,a["item_id"])
                if already_owns: raise HTTPException(409,"У тебя уже есть этот предмет")
                minimum=max(gold_to_int(a["starting_price"]),gold_to_int(a["current_bid"])+1)
                if bid<minimum: raise HTTPException(400,"Минимальная ставка: "+str(minimum)+" GOLD")
                p=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",tid)
                if gold_to_int(p["gold"])<bid: raise HTTPException(400,"Недостаточно GOLD")
                bal=gold_to_int(p["gold"])-bid
                await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(bal),tid)
                await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Ставка на аукционе',$4)",tid,str(-bid),"G"+str(bal),"auction:bid:"+str(lid)+":"+str(tid)+":"+secrets.token_hex(4))
                if a["highest_bidder"]:
                    oldid=a["highest_bidder"]; oldbid=gold_to_int(a["current_bid"])
                    old=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",oldid)
                    if old:
                        oldbal=gold_to_int(old["gold"])+oldbid
                        await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(oldbal),oldid)
                        await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Возврат перебитой ставки',$4)",oldid,str(oldbid),"G"+str(oldbal),"auction:refund:"+str(lid)+":"+str(oldid)+":"+secrets.token_hex(4))
                await db.execute("UPDATE auction_listings SET current_bid=$1,highest_bidder=$2 WHERE id=$3",str(bid),tid,lid)
        elif action=="cancel":
            lid=int(body.get("listing_id",0))
            await db.execute("UPDATE auction_listings SET status='cancelled' WHERE id=$1 AND seller_id=$2 AND status='active' AND highest_bidder IS NULL",lid,tid)
        elif action!="list": raise HTTPException(400,"Неизвестное действие")
    await settle_expired_auctions()
    async with pool.acquire() as db:
        rows=await db.fetch("""SELECT a.id,a.item_id,a.starting_price,a.current_bid,a.highest_bidder,a.ends_at,m.name,m.rarity,m.image_url,
            p.player_id AS seller_player_id,p.first_name AS seller_name FROM auction_listings a
            JOIN market_items m ON m.id=a.item_id JOIN players p ON p.telegram_id=a.seller_id
            WHERE a.status='active' ORDER BY a.ends_at LIMIT 100""")
    balance=await pool.fetchval("SELECT gold FROM players WHERE telegram_id=$1",tid)
    return {"balance":str(gold_to_int(balance)),"auctions":[{"id":r["id"],"item_id":r["item_id"],"name":r["name"],"rarity":r["rarity"],"image_url":r["image_url"],
        "starting_price":gold_to_int(r["starting_price"]),"current_bid":gold_to_int(r["current_bid"]),
        "has_bid":bool(r["highest_bidder"]),"seller_id":r["seller_player_id"],"seller_name":r["seller_name"] or "Игрок",
        "ends_at":r["ends_at"].isoformat()} for r in rows]}


@app.post("/api/trades")
async def trades_api(request: Request):
    body,tid=await authenticated_user(request)
    action=str(body.get("action","list"))
    if action != "list":
        raise HTTPException(503, "Обмены временно закрыты вместе с рынком")
    async with pool.acquire() as db:
        if action=="create":
            try: to_id=int(body.get("to_player_id",0)); offered=int(body.get("offered_item_id",0)); requested=int(body.get("requested_item_id",0))
            except (TypeError,ValueError): raise HTTPException(400,"Проверь ID игрока и предметы")
            target=await db.fetchval("SELECT telegram_id FROM players WHERE player_id=$1 AND is_deleted=FALSE",to_id)
            if not target or target==tid: raise HTTPException(404,"Игрок не найден")
            async with db.transaction():
                valid=offered>0 and requested>0 and offered!=requested and await db.fetchval("SELECT COUNT(*)=2 AND COALESCE(BOOL_AND(tradable),FALSE) FROM market_items WHERE id=ANY($1::bigint[])",[offered,requested])
                if not valid:
                    raise HTTPException(400,"Один из выбранных предметов не разрешён для обмена")
                locked_rows=await db.fetch("SELECT telegram_id,item_id FROM player_inventory WHERE (telegram_id=$1 AND item_id=$2) OR (telegram_id=$3 AND item_id=$4) FOR UPDATE",tid,offered,target,requested)
                owned={(int(row["telegram_id"]),int(row["item_id"])) for row in locked_rows}
                if (int(tid),offered) not in owned or (int(target),requested) not in owned:
                    raise HTTPException(409,"Проверь: твой предмет и предмет игрока должны быть в их инвентарях")
                locked=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE status='active' AND item_id=ANY($1::bigint[]))
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=ANY($1::bigint[]) OR requested_item_id=ANY($1::bigint[])))""",[offered,requested])
                if locked: raise HTTPException(409,"Один из предметов уже участвует в сделке")
                await db.execute("INSERT INTO trade_offers(from_user,to_user,offered_item_id,requested_item_id) VALUES($1,$2,$3,$4)",tid,target,offered,requested)
        elif action=="accept":
            offer_id=int(body.get("offer_id",0))
            async with db.transaction():
                o=await db.fetchrow("SELECT * FROM trade_offers WHERE id=$1 AND to_user=$2 AND status='pending' FOR UPDATE",offer_id,tid)
                if not o: raise HTTPException(404,"Предложение не найдено")
                owned_rows=await db.fetch("SELECT telegram_id,item_id FROM player_inventory WHERE (telegram_id=$1 AND item_id=$2) OR (telegram_id=$3 AND item_id=$4) FOR UPDATE",o["from_user"],o["offered_item_id"],tid,o["requested_item_id"])
                if len(owned_rows)!=2: raise HTTPException(409,"Предмет больше не принадлежит участнику")
                item_ids=[o["offered_item_id"],o["requested_item_id"]]
                tradable=await db.fetchval("SELECT COUNT(*)=2 AND COALESCE(BOOL_AND(tradable),FALSE) FROM market_items WHERE id=ANY($1::bigint[])",item_ids)
                if not tradable: raise HTTPException(409,"Один из предметов больше нельзя обменивать")
                locked=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE status='active' AND item_id=ANY($1::bigint[]))
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND id<>$2 AND (offered_item_id=ANY($1::bigint[]) OR requested_item_id=ANY($1::bigint[])))""",item_ids,offer_id)
                if locked: raise HTTPException(409,"Один из предметов уже участвует в другой сделке")
                await db.execute("DELETE FROM player_inventory WHERE (telegram_id=$1 AND item_id=$2) OR (telegram_id=$3 AND item_id=$4)",o["from_user"],o["offered_item_id"],tid,o["requested_item_id"])
                await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2),($3,$4)",o["from_user"],o["requested_item_id"],tid,o["offered_item_id"])
                await db.execute("UPDATE trade_offers SET status='accepted',updated_at=NOW() WHERE id=$1",offer_id)
                await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'trade','0',(SELECT gold FROM players WHERE telegram_id=$1),'Обмен предметами',$2)",o["from_user"],"trade:"+str(offer_id)+":from")
                await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'trade','0',(SELECT gold FROM players WHERE telegram_id=$1),'Обмен предметами',$2)",tid,"trade:"+str(offer_id)+":to")
        elif action=="reject":
            await db.execute("UPDATE trade_offers SET status='rejected',updated_at=NOW() WHERE id=$1 AND to_user=$2 AND status='pending'",int(body.get("offer_id",0)),tid)
        elif action=="cancel":
            await db.execute("UPDATE trade_offers SET status='cancelled',updated_at=NOW() WHERE id=$1 AND from_user=$2 AND status='pending'",int(body.get("offer_id",0)),tid)
        elif action!="list": raise HTTPException(400,"Неизвестное действие")
    async with pool.acquire() as db:
        me=await db.fetchval("SELECT player_id FROM players WHERE telegram_id=$1",tid)
        rows=await db.fetch("""SELECT t.id,t.from_user,t.to_user,t.offered_item_id,t.requested_item_id,t.status,t.created_at,
            p1.player_id AS from_player,p1.first_name AS from_name,p2.player_id AS to_player,p2.first_name AS to_name,
            m1.name AS offered_name,m2.name AS requested_name FROM trade_offers t
            JOIN players p1 ON p1.telegram_id=t.from_user JOIN players p2 ON p2.telegram_id=t.to_user
            JOIN market_items m1 ON m1.id=t.offered_item_id JOIN market_items m2 ON m2.id=t.requested_item_id
            WHERE t.from_user=$1 OR t.to_user=$1 ORDER BY t.id DESC LIMIT 100""",tid)
    return {"offers":[{"id":r["id"],"from_player":r["from_player"],"from_name":r["from_name"] or "Игрок",
        "to_player":r["to_player"],"to_name":r["to_name"] or "Игрок","offered_item_id":r["offered_item_id"],
        "requested_item_id":r["requested_item_id"],"offered_name":r["offered_name"],"requested_name":r["requested_name"],
        "status":r["status"],"incoming":r["to_player"]==me,"created_at":r["created_at"].isoformat()} for r in rows]}


@app.post("/api/chat")
async def global_chat(request: Request):
    body,tid=await authenticated_user(request)
    action=str(body.get("action","list"))
    async with pool.acquire() as db:
        if action=="send":
            mute = await db.fetchrow("SELECT muted_until,reason FROM chat_mutes WHERE telegram_id=$1",tid)
            if mute and mute["muted_until"] > datetime.now(timezone.utc):
                remaining = max(1, int((mute["muted_until"]-datetime.now(timezone.utc)).total_seconds()/60))
                raise HTTPException(403,"Ты не можешь писать в чате. Осталось примерно "+str(remaining)+" мин. Причина: "+(mute["reason"] or "Нарушение правил"))
            message=str(body.get("message","")).strip()
            if not message or len(message)>400: raise HTTPException(400,"Сообщение должно содержать от 1 до 400 символов")
            last=await db.fetchval("SELECT created_at FROM global_chat_messages WHERE telegram_id=$1 ORDER BY id DESC LIMIT 1",tid)
            if last and (datetime.now(timezone.utc)-last).total_seconds()<2: raise HTTPException(429,"Подожди немного перед следующим сообщением")
            await db.execute("INSERT INTO global_chat_messages(telegram_id,message) VALUES($1,$2)",tid,message)
        rows=await db.fetch("""SELECT c.id,p.player_id,p.first_name,p.username,c.message,c.created_at,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,
            COALESCE((SELECT array_agg(et.title ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),ARRAY[]::text[]) AS task_titles,
            CASE WHEN p.telegram_id::text=$1 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE(mi.effect_value,'') END AS prefix_value,
            CASE WHEN p.telegram_id::text=$1 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' ELSE COALESCE(mi.description,'') END AS prefix_description
            FROM global_chat_messages c JOIN players p ON p.telegram_id=c.telegram_id
            LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
            LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
            WHERE p.is_deleted=FALSE ORDER BY c.id DESC LIMIT 50""",OWNER_TELEGRAM_ID)
        mute_state=await db.fetchrow("SELECT muted_until,reason FROM chat_mutes WHERE telegram_id=$1 AND muted_until>NOW()",tid)
    return {"muted_until":mute_state["muted_until"].isoformat() if mute_state else None,
        "messages":[{"id":r["id"],"player_id":r["player_id"],"name":r["first_name"] or r["username"] or "Игрок",
        "message":r["message"],"prefix":r["prefix_value"] or "","prefix_description":r["prefix_description"] or "","task_titles":r["task_titles"] or [],"nickname_color":r["nickname_color"] or "","nickname_font":r["profile_nickname_font"] or "default","nickname_effect":r["profile_nickname_effect"] or "", "created_at":r["created_at"].isoformat()} for r in reversed(rows)]}


@app.post("/api/presence")
async def update_presence(request: Request):
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        await db.execute("UPDATE players SET last_seen=NOW() WHERE telegram_id=$1 AND is_deleted=FALSE", telegram_id)
        online = await db.fetchval("SELECT COUNT(*) FROM players WHERE is_deleted=FALSE AND is_banned=FALSE AND last_seen > NOW() - INTERVAL '2 minutes'")
    return {"online": int(online or 0)}


@app.get("/api/config")
async def config():
    return {"name": "TOKYONIX PROJECT", "currency": "GOLD", "stage": "multi-game", "games": ["slots", "roulette", "blackjack", "dice", "coin", "crash"]}
              AND (base_price_gold='0' OR next_price_change_at IS NULL)""")
        await db.execute("""DO $market_migration$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM runtime_settings WHERE key='market_trade_auction_defaults_v1') THEN
                UPDATE market_items SET auctionable=TRUE,tradable=TRUE;
                INSERT INTO runtime_settings(key,value) VALUES('market_trade_auction_defaults_v1','done')
                ON CONFLICT(key) DO NOTHING;
            END IF;
        END $market_migration$""")
        await db.execute("""CREATE TABLE IF NOT EXISTS auction_listings (
            id BIGSERIAL PRIMARY KEY, seller_id BIGINT NOT NULL, item_id BIGINT NOT NULL REFERENCES market_items(id),
            starting_price TEXT NOT NULL, current_bid TEXT NOT NULL DEFAULT '0', highest_bidder BIGINT,
            ends_at TIMESTAMPTZ NOT NULL, status TEXT NOT NULL DEFAULT 'active', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS trade_offers (
            id BIGSERIAL PRIMARY KEY, from_user BIGINT NOT NULL, to_user BIGINT NOT NULL,
            offered_item_id BIGINT NOT NULL REFERENCES market_items(id), requested_item_id BIGINT NOT NULL REFERENCES market_items(id),
            status TEXT NOT NULL DEFAULT 'pending', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS global_chat_messages (
            id BIGSERIAL PRIMARY KEY, telegram_id BIGINT NOT NULL, message TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS chat_mutes (
            telegram_id BIGINT PRIMARY KEY, muted_by BIGINT NOT NULL, reason TEXT NOT NULL DEFAULT '',
            muted_until TIMESTAMPTZ NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("CREATE INDEX IF NOT EXISTS auction_active_idx ON auction_listings(status,ends_at)")
        await db.execute("CREATE INDEX IF NOT EXISTS global_chat_recent_idx ON global_chat_messages(id DESC)")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS effect_value TEXT NOT NULL DEFAULT ''")
        await db.execute("UPDATE market_items SET item_type='decoration' WHERE item_type='avatar'")
        await db.execute("""CREATE TABLE IF NOT EXISTS player_inventory (
            telegram_id BIGINT NOT NULL, item_id BIGINT NOT NULL REFERENCES market_items(id) ON DELETE CASCADE,
            acquired_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY(telegram_id,item_id))""")
        await db.execute("CREATE INDEX IF NOT EXISTS player_inventory_user_idx ON player_inventory(telegram_id)")
        await db.execute("""CREATE TABLE IF NOT EXISTS player_equipped_case_items (
            telegram_id BIGINT NOT NULL, item_id BIGINT NOT NULL REFERENCES market_items(id) ON DELETE CASCADE,
            item_type TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY(telegram_id,item_type))""")
        await db.execute("""CREATE TABLE IF NOT EXISTS case_openings (
            id BIGSERIAL PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
            telegram_id BIGINT NOT NULL, case_id TEXT NOT NULL,
            paid_gold NUMERIC NOT NULL, item_id BIGINT REFERENCES market_items(id),
            result_json JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("CREATE INDEX IF NOT EXISTS case_openings_user_idx ON case_openings(telegram_id,created_at DESC)")
        await db.execute("""CREATE TABLE IF NOT EXISTS player_records (
            telegram_id BIGINT PRIMARY KEY, gold_balance NUMERIC NOT NULL DEFAULT 0,
            games_played BIGINT NOT NULL DEFAULT 0, wins BIGINT NOT NULL DEFAULT 0,
            biggest_win NUMERIC NOT NULL DEFAULT 0, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS daily_showcase_days (
            show_date DATE PRIMARY KEY, item_id BIGINT NOT NULL REFERENCES market_items(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE OR REPLACE FUNCTION tokyonix_sync_gold_record() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN
                INSERT INTO player_records(telegram_id,gold_balance) VALUES(NEW.telegram_id,substring(NEW.gold from 2)::numeric)
                ON CONFLICT(telegram_id) DO UPDATE SET gold_balance=EXCLUDED.gold_balance,updated_at=NOW();
                RETURN NEW;
            END;'""")
        await db.execute("DROP TRIGGER IF EXISTS players_gold_record_sync ON players")
        await db.execute("CREATE TRIGGER players_gold_record_sync AFTER INSERT OR UPDATE OF gold ON players FOR EACH ROW EXECUTE FUNCTION tokyonix_sync_gold_record()")
        await db.execute("""CREATE TABLE IF NOT EXISTS promo_codes (
            id BIGSERIAL PRIMARY KEY, code TEXT NOT NULL UNIQUE, reward_gold TEXT NOT NULL,
            max_uses INTEGER NOT NULL DEFAULT 0, used_count INTEGER NOT NULL DEFAULT 0,
            enabled BOOLEAN NOT NULL DEFAULT TRUE, expires_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS promo_code_claims (
            code_id BIGINT NOT NULL REFERENCES promo_codes(id), telegram_id BIGINT NOT NULL,
            claimed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY(code_id,telegram_id))""")
        await db.execute("""CREATE TABLE IF NOT EXISTS account_events (
            id BIGSERIAL PRIMARY KEY, telegram_id BIGINT NOT NULL, event TEXT NOT NULL,
            details JSONB NOT NULL DEFAULT '{}'::jsonb, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""INSERT INTO market_items
            (name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value)
            SELECT v.name,v.description,v.price_gold,v.price_stars,v.rarity,TRUE,v.item_type,v.effect_value
            FROM (VALUES
                ('Золотая корона','Аватар для тех, кто играет по-крупному.','25000',0,'Редкий','avatar','👑'),
                ('Джекпот','Игровой автомат в твоём профиле.','15000',0,'Необычный','avatar','🎰'),
                ('Аметистовая рамка','Фиолетовая рамка профиля.','20000',0,'Редкий','frame','#a65cff'),
                ('Золотая рамка','Золотое оформление профиля.','50000',0,'Эпический','frame','#f2c56b'),
                ('Ледяной ник','Холодный голубой цвет ника.','12000',0,'Необычный','nickname_color','#8fe4ff'),
                ('Рубиновый ник','Яркий рубиновый цвет ника.','12000',0,'Необычный','nickname_color','#ff6688')
            ) AS v(name,description,price_gold,price_stars,rarity,item_type,effect_value)
            WHERE NOT EXISTS (SELECT 1 FROM market_items)""")
        await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,auctionable,tradable)
            SELECT v.name,v.description,v.price_gold,0,v.rarity,TRUE,v.item_type,v.effect_value,FALSE,FALSE
            FROM (VALUES
                ('Префикс · Новичок','Стартовый статус.','500000','Обычный','prefix','[NEW]'),
                ('Префикс · Игрок','Для тех, кто уже освоился.','2000000','Необычный','prefix','[PLAYER]'),
                ('Префикс · Ветеран','Знак большого игрового опыта.','10000000','Редкий','prefix','[VETERAN]'),
                ('Префикс · Элитный','Статус для серьёзных игроков.','50000000','Эпический','prefix','[ELITE]'),
                ('Префикс · Легенда','Редкий статус легендарного игрока.','250000000','Легендарный','prefix','[LEGEND]'),
                ('Префикс · Титан','Для крупных победителей.','1000000000','Легендарный','prefix','[TITAN]'),
                ('Префикс · Император','Высший статус рынка.','10000000000','Мифический','prefix','[EMPEROR]'),
                ('Префикс · Повелитель','Статус почти недостижимого уровня.','100000000000','Мифический','prefix','[OVERLORD]'),
                ('Префикс · Абсолют','Префикс для самых состоятельных.','1000000000000','Эксклюзивный','prefix','[ABSOLUTE]'),
                ('Префикс · Трансцендент','Эксклюзивный статус.','10000000000000','Эксклюзивный','prefix','[TRANSCENDENT]'),
                ('Префикс · Вечность','Максимальный уровень статуса.','100000000000000','Уникальный','prefix','[ETERNAL]'),
                ('Обсидиановая рамка','Тёмная рамка с обсидиановым оттенком.','85000','Эпический','frame','#55446f'),
                ('Аура победителя','Золотой эффект ника.','125000','Эпический','nickname_effect','gold'),
                ('Пламенный ник','Огненный эффект ника.','175000','Легендарный','nickname_effect','fire'),
                ('Кристалл удачи','Коллекционный символ удачи.','65000','Редкий','collectible','💠'),
                ('Золотой жетон','Коллекционный жетон TOKYONIX.','250000','Эпический','collectible','🪙')
            ) AS v(name,description,price_gold,rarity,item_type,effect_value)
            WHERE NOT EXISTS (SELECT 1 FROM market_items m WHERE m.name=v.name)""")
        await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,auctionable,tradable)
            SELECT 'Префикс · Администратор','Служебный префикс администратора TOKYONIX PROJECT. Выдаётся только владельцем.',0,0,'Эксклюзивный',FALSE,'prefix','[ADMIN]',FALSE,FALSE
            WHERE NOT EXISTS(SELECT 1 FROM market_items WHERE name='Префикс · Администратор')""")
        await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,auctionable,tradable)
            SELECT 'Префикс · Разработчик','Постоянный служебный статус создателя TOKYONIX PROJECT.',0,0,'Уникальный',FALSE,'prefix','[DEVELOPER]',FALSE,FALSE
            WHERE NOT EXISTS(SELECT 1 FROM market_items WHERE name='Префикс · Разработчик')""")
        await db.execute("UPDATE market_items SET item_type='prefix',effect_value='[ADMIN]',enabled=FALSE,tradable=FALSE,auctionable=FALSE WHERE name='Префикс · Администратор'")
        await db.execute("UPDATE market_items SET item_type='prefix',effect_value='[DEVELOPER]',enabled=FALSE,tradable=FALSE,auctionable=FALSE WHERE name='Префикс · Разработчик'")
        await db.execute("UPDATE market_items SET enabled=FALSE,auctionable=FALSE,tradable=FALSE WHERE name IN ('Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд','Ледяной ник')")
        await db.execute("DELETE FROM player_inventory WHERE item_id IN (SELECT id FROM market_items WHERE name IN ('Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд','Ледяной ник'))")
        await db.execute("UPDATE players SET nickname_color=CASE WHEN nickname_color='#58d9ff' THEN '' ELSE nickname_color END,profile_nickname_effect=CASE WHEN profile_nickname_effect='ice' THEN '' ELSE profile_nickname_effect END,profile_prefix_item_id=CASE WHEN profile_prefix_item_id IN (SELECT id FROM market_items WHERE name IN ('Префикс · Новичок')) THEN NULL ELSE profile_prefix_item_id END")
        await db.execute("UPDATE market_items SET item_type='nickname_color' WHERE item_type='nickname_effect'")
        await db.execute("""INSERT INTO player_inventory(telegram_id,item_id)
            SELECT au.telegram_id,mi.id FROM admin_users au CROSS JOIN market_items mi
            WHERE mi.name='Префикс · Администратор' ON CONFLICT DO NOTHING""")
        await db.execute("""UPDATE players SET is_admin=TRUE,
            profile_prefix_item_id=(SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1)
            WHERE telegram_id IN (SELECT telegram_id FROM admin_users)""")
        await db.execute("""UPDATE players SET profile_prefix_item_id=(SELECT id FROM market_items WHERE name='Префикс · Разработчик' ORDER BY id LIMIT 1)
            WHERE telegram_id::text=$1""",OWNER_TELEGRAM_ID)
        await db.execute("UPDATE market_items SET enabled=FALSE WHERE item_type IN ('avatar','decoration')")
        await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,auctionable,tradable)
            SELECT v.name,v.description,v.price_gold,0,v.rarity,TRUE,v.item_type,v.effect_value,FALSE,FALSE
            FROM (VALUES
                ('Рамка · Аметистовый ореол','Глубокая фиолетовая рамка с мягким свечением.','145000','Редкий','frame','#a65cff'),
                ('Рамка · Изумрудный контур','Изумрудная окантовка профиля.','185000','Эпический','frame','#42e6a4'),
                ('Рамка · Рубиновый контур','Насыщенная рубиновая рамка.','210000','Эпический','frame','#ff496c'),
                ('Рамка · Лунное серебро','Холодное серебряное сияние.','260000','Эпический','frame','#d8e6ff'),
                ('Рамка · Королевское золото','Золотая рамка высокого статуса.','390000','Легендарный','frame','#f5c85b'),
                ('Рамка · Космическая пыль','Космический фиолетово-синий оттенок.','450000','Легендарный','frame','#8e8bff'),
                ('Рамка · Северное сияние','Переливы северного сияния.','520000','Легендарный','frame','#65f0d0'),
                ('Рамка · Чёрный бриллиант','Почти чёрная рамка с холодным блеском.','680000','Мифический','frame','#9da7c5'),
                ('Рамка · Императорская','Редкая императорская отделка профиля.','950000','Мифический','frame','#ffcf70'),
                ('Цвет ника · Лазурь','Чистый лазурный цвет текста ника.','45000','Обычный','nickname_color','#58d9ff'),
                ('Цвет ника · Мята','Свежий мятный оттенок.','45000','Обычный','nickname_color','#62efbd'),
                ('Цвет ника · Лаванда','Мягкий лавандовый цвет.','55000','Необычный','nickname_color','#bd9aff'),
                ('Цвет ника · Рубин','Глубокий рубиновый оттенок.','75000','Редкий','nickname_color','#ff5577'),
                ('Цвет ника · Янтарь','Тёплый янтарный цвет.','75000','Редкий','nickname_color','#ffb347'),
                ('Эффект ника · Золото','Градиентный золотой эффект текста.','180000','Эпический','nickname_color','gold'),
                ('Эффект ника · Пламя','Огненный градиент ника.','240000','Легендарный','nickname_color','fire'),
                ('Эффект ника · Лёд','Ледяной градиент ника.','240000','Легендарный','nickname_color','ice'),
                ('Эффект ника · Неон','Яркий неоновый градиент.','290000','Легендарный','nickname_color','neon'),
                ('Эффект ника · Радуга','Многоцветный переливающийся эффект.','420000','Мифический','nickname_color','rainbow'),
                ('Эффект ника · Изумруд','Глубокий изумрудный градиент с ярким зелёным свечением.','330000','Эпический','nickname_color','emerald'),
                ('Эффект ника · Аметист','Насыщенный фиолетовый градиент с мягким сиянием.','350000','Эпический','nickname_color','violet'),
                ('Эффект ника · Кровавый рубин','Контрастный ало-красный градиент.','370000','Легендарный','nickname_color','crimson'),
                ('Эффект ника · Океан','Холодный бирюзово-синий градиент.','390000','Легендарный','nickname_color','ocean'),
                ('Эффект ника · Аврора','Переливы зелёного, бирюзового и лавандового.','480000','Легендарный','nickname_color','aurora'),
                ('Эффект ника · Серебро','Светлый металлический серебряный градиент.','520000','Мифический','nickname_color','silver'),
                ('Эффект ника · Токсин','Кислотный лаймово-зелёный градиент.','560000','Мифический','nickname_color','toxic'),
                ('Эффект ника · Закат','Тёплый градиент от янтарного до фиолетового.','590000','Эксклюзивный','nickname_color','sunset'),
                ('Предмет · Слиток TOKYONIX','Коллекционный золотой слиток.','95000','Необычный','collectible','🪙'),
                ('Предмет · Кристалл удачи','Кристалл, символизирующий удачу.','125000','Редкий','collectible','💎'),
                ('Предмет · Руна фортуны','Редкая руна казино.','165000','Редкий','collectible','ᛟ'),
                ('Предмет · Карта джокера','Коллекционная карта джокера.','185000','Эпический','collectible','🃏'),
                ('Предмет · Королевский кубок','Трофей за крупные победы.','240000','Эпический','collectible','🏆'),
                ('Предмет · Звезда удачи','Сияющая коллекционная звезда.','275000','Эпический','collectible','🌟'),
                ('Предмет · Драгоценный рубин','Редкий красный самоцвет.','320000','Легендарный','collectible','🔴'),
                ('Предмет · Лунный артефакт','Артефакт с загадочной историей.','390000','Легендарный','collectible','🌙'),
                ('Предмет · Золотая маска','Коллекционная маска победителя.','450000','Легендарный','collectible','🎭'),
                ('Предмет · Печать императора','Знак высшего игрового статуса.','650000','Мифический','collectible','🔱'),
                ('Предмет · Сердце казино','Редкий символ TOKYONIX.','780000','Мифический','collectible','❤️‍🔥'),
                ('Префикс · Стратег','Префикс для расчётливых игроков.','850000','Эпический','prefix','[STRATEGIST]'),
                ('Префикс · Хищник','Для игроков, которые идут за победой.','1600000','Эпический','prefix','[PREDATOR]'),
                ('Префикс · Феникс','Символ возвращения после поражения.','3200000','Легендарный','prefix','[PHOENIX]'),
                ('Префикс · Аристократ','Статус сдержанной роскоши.','8500000','Легендарный','prefix','[NOBLE]'),
                ('Префикс · Мастер','Для настоящих мастеров игры.','25000000','Мифический','prefix','[MASTER]')
            ) AS v(name,description,price_gold,rarity,item_type,effect_value)
            WHERE NOT EXISTS(SELECT 1 FROM market_items m WHERE m.name=v.name)""")
        # Retire old cosmetic catalogue entries without touching player ownership or transaction records.
        await db.execute("""UPDATE market_items SET enabled=FALSE,updated_at=NOW()
            WHERE name IN ('Золотая корона','Джекпот','Аметистовая рамка','Золотая рамка','Ледяной ник','Рубиновый ник','Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд','Рамка · Императорская')""")
        # Retire the previous cosmetic catalog (55 legacy entries): keep only the unified
        # Standoff 2 case drops; participant prefixes are now earned through progress. Existing ownership/history rows stay intact.
        await db.execute("""UPDATE market_items SET enabled=FALSE,auctionable=FALSE,tradable=FALSE,updated_at=NOW()
            WHERE item_type NOT IN ('weapon_skin','knife_skin','glove_skin','charm','sticker')""")
        for key, value in {
            "daily_reward": "1000", "min_bet": "10", "max_bet": "1000000000",
            "stars_rate": "10000", "game_slots_enabled": "true",
            "game_roulette_enabled": "true", "game_blackjack_enabled": "true",
            "game_dice_enabled": "true", "game_coin_enabled": "true", "game_crash_enabled": "true", "market_enabled": "true"
        }.items():
            await db.execute("INSERT INTO runtime_settings(key,value) VALUES($1,$2) ON CONFLICT(key) DO NOTHING", key, value)
    await migrate_legacy_sqlite()

    # Permanently remove the retired casino cosmetics after legacy SQLite import.
    # Only Standoff 2 skins and the two reserved staff prefixes remain as market items.
    allowed_item_types = ("weapon_skin", "knife_skin", "glove_skin", "charm", "sticker")
    reserved_prefix_names = ("Префикс · Разработчик", "Префикс · Администратор")
    async with pool.acquire() as db:
        async with db.transaction():
            legacy_ids = """SELECT id FROM market_items
                WHERE COALESCE(item_type,'') NOT IN ('weapon_skin','knife_skin','glove_skin','charm','sticker')
                  AND name NOT IN ('Префикс · Разработчик','Префикс · Администратор')"""
            await db.execute(f"DELETE FROM auction_listings WHERE item_id IN ({legacy_ids})")
            await db.execute(f"DELETE FROM trade_offers WHERE offered_item_id IN ({legacy_ids}) OR requested_item_id IN ({legacy_ids})")
            await db.execute(f"DELETE FROM daily_showcase_days WHERE item_id IN ({legacy_ids})")
            await db.execute(f"UPDATE case_openings SET item_id=NULL WHERE item_id IN ({legacy_ids})")
            await db.execute(f"DELETE FROM player_equipped_case_items WHERE item_id IN ({legacy_ids})")
            await db.execute(f"DELETE FROM player_inventory WHERE item_id IN ({legacy_ids})")
            await db.execute(f"""UPDATE players SET
                profile_prefix_item_id=CASE WHEN profile_prefix_item_id IN ({legacy_ids}) THEN NULL ELSE profile_prefix_item_id END,
                profile_decoration_item_id=CASE WHEN profile_decoration_item_id IN ({legacy_ids}) THEN NULL ELSE profile_decoration_item_id END,
                avatar='',profile_frame='',nickname_color='',profile_nickname_effect=''""")
            await db.execute(f"DELETE FROM market_items WHERE id IN ({legacy_ids})")
            await db.execute("""UPDATE market_items SET enabled=FALSE,auctionable=FALSE,tradable=FALSE
                WHERE name IN ('Префикс · Разработчик','Префикс · Администратор')""")
    # Remove legacy Fandom drops from case pools. Keep referenced rows only as disabled
    # historical records so existing inventory/auction/trade history remains intact. Keep referenced rows only as disabled
    # historical records so existing inventory/auction/trade history remains intact.
    legacy_asset = "(description ILIKE '%Fandom%' OR image_url LIKE '/static/next-engine/skins/%')"
    async with pool.acquire() as db:
        await db.execute(f"""UPDATE market_items m SET enabled=FALSE,auctionable=FALSE,tradable=FALSE,updated_at=NOW()
            WHERE {legacy_asset} AND (
                EXISTS(SELECT 1 FROM player_inventory i WHERE i.item_id=m.id)
                OR EXISTS(SELECT 1 FROM player_equipped_case_items ei WHERE ei.item_id=m.id)
                OR EXISTS(SELECT 1 FROM daily_showcase_days d WHERE d.item_id=m.id)
                OR EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id)
                OR EXISTS(SELECT 1 FROM trade_offers t WHERE t.offered_item_id=m.id OR t.requested_item_id=m.id)
            )""")
        await db.execute(f"""DELETE FROM market_items m WHERE {legacy_asset} AND NOT (
                EXISTS(SELECT 1 FROM player_inventory i WHERE i.item_id=m.id)
                OR EXISTS(SELECT 1 FROM player_equipped_case_items ei WHERE ei.item_id=m.id)
                OR EXISTS(SELECT 1 FROM daily_showcase_days d WHERE d.item_id=m.id)
                OR EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id)
                OR EXISTS(SELECT 1 FROM trade_offers t WHERE t.offered_item_id=m.id OR t.requested_item_id=m.id)
            )""")
    # Retire the old image-less 60-knife placeholder pool. The full KnifeDrop
    # catalogue is synced from the checked-in manifest when the cases API is used.
    await pool.execute("""UPDATE market_items SET enabled=FALSE,auctionable=FALSE,tradable=FALSE,updated_at=NOW()
        WHERE case_id=ANY(ARRAY['starter','premium','elite']::text[])
          AND item_type='knife_skin' AND image_url='' AND external_key=''""")
    async with pool.acquire() as db:
        await sync_case_skin_catalog(db)
    log.info("Connected to persistent Neon PostgreSQL database")



async def migrate_legacy_sqlite():
    """Import an old Render SQLite database if it still exists; never overwrite PostgreSQL rows."""
    if not DB_PATH or not os.path.isfile(DB_PATH):
        log.info("No legacy SQLite database found at configured DB_PATH; skipping import")
        return
    try:
        old = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        old.row_factory = sqlite3.Row
        tables = {r["name"] for r in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        async with pool.acquire() as db:
            if "players" in tables:
                for row in old.execute("SELECT * FROM players"):
                    keys = set(row.keys())
                    tid = int(row["telegram_id"])
                    gold = str(row["gold"])
                    if not gold.startswith("G"):
                        gold = "G" + gold
                    await db.execute("""INSERT INTO players
                        (telegram_id, username, first_name, gold, xp, level)
                        VALUES ($1,$2,$3,$4,$5,$6) ON CONFLICT (telegram_id) DO NOTHING""",
                        tid, row["username"] if "username" in keys else None,
                        (row["first_name"] or "Игрок") if "first_name" in keys else "Игрок",
                        gold, int(row["xp"] or 0) if "xp" in keys else 0,
                        int(row["level"] or 1) if "level" in keys else 1)
            if "slot_games" in tables:
                for row in old.execute("SELECT * FROM slot_games"):
                    await db.execute("""INSERT INTO slot_games
                        (request_id, telegram_id, bet, symbols, multiplier, payout, net, balance_after)
                        VALUES ($1,$2,$3,$4,$5,$6,$7,$8) ON CONFLICT (request_id) DO NOTHING""",
                        str(row["request_id"]), int(row["telegram_id"]), str(row["bet"]),
                        str(row["symbols"]), str(row["multiplier"]), str(row["payout"]),
                        str(row["net"]), str(row["balance_after"]))
            if "casino_games" in tables:
                for row in old.execute("SELECT * FROM casino_games"):
                    await db.execute("""INSERT INTO casino_games
                        (request_id, telegram_id, game, bet, choice, result_json, payout, net, balance_after)
                        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT (request_id) DO NOTHING""",
                        str(row["request_id"]), int(row["telegram_id"]), str(row["game"]),
                        str(row["bet"]), str(row["choice"]), str(row["result_json"]),
                        str(row["payout"]), str(row["net"]), str(row["balance_after"]))
        old.close()
        log.info("Legacy SQLite data import attempted; existing PostgreSQL player rows were preserved")
    except Exception:
        log.exception("Legacy SQLite import failed; PostgreSQL data was left intact")


def validate_telegram_init_data(init_data: str, bot_token: str):
    if not init_data or not bot_token:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = pairs.pop("hash", None)
        if not received_hash:
            return None
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        calculated = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calculated, received_hash):
            return None
        user_data = json.loads(pairs.get("user", "{}"))
        return user_data if user_data.get("id") else None
    except Exception:
        return None


async def authenticated_user(request: Request, allow_deleted: bool = False, allow_restricted: bool = False):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Некорректный запрос")
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    if not user:
        raise HTTPException(401, "Не удалось подтвердить Telegram-профиль")
    telegram_id = int(user["id"])
    if pool and str(telegram_id) != OWNER_TELEGRAM_ID:
        app_locked = await pool.fetchval("SELECT value FROM runtime_settings WHERE key='app_locked'")
        if str(app_locked or "false").lower() == "true":
            raise HTTPException(503, "APP_LOCKED: TOKYONIX PROJECT временно закрыт администрацией. Попробуй зайти позже.")
    is_privileged = str(telegram_id) in {OWNER_TELEGRAM_ID, ADMIN_TELEGRAM_ID}
    if pool and not is_privileged:
        is_privileged = bool(await pool.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)", telegram_id))
    if pool and not is_privileged:
        state = await pool.fetchrow("SELECT is_banned,is_deleted,ban_reason,ban_until FROM players WHERE telegram_id=$1", telegram_id)
        now_utc=datetime.now(timezone.utc)
        if state and state["is_banned"] and state["ban_until"] and state["ban_until"] <= now_utc:
            await pool.execute("UPDATE players SET is_banned=FALSE,ban_reason='',ban_until=NULL WHERE telegram_id=$1",telegram_id)
            state = await pool.fetchrow("SELECT is_banned,is_deleted,ban_reason,ban_until FROM players WHERE telegram_id=$1", telegram_id)
        if state and state["is_deleted"] and not allow_deleted:
            raise HTTPException(403, "Аккаунт удалён. Восстановить его может только владелец.")
        if state and state["is_banned"] and not allow_restricted:
            raise HTTPException(403, state["ban_reason"] or "Доступ к аккаунту ограничен администрацией")
    return body, telegram_id


async def require_admin(request: Request):
    body, telegram_id = await authenticated_user(request)
    if str(telegram_id) == OWNER_TELEGRAM_ID or (ADMIN_TELEGRAM_ID and str(telegram_id) == ADMIN_TELEGRAM_ID):
        return body, telegram_id
    if pool:
        is_admin = await pool.fetchval("""SELECT
            EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1)
            OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)""", telegram_id)
        if is_admin:
            return body, telegram_id
    raise HTTPException(403, "Роль администратора не найдена. Попроси владельца повторно выдать права этому аккаунту.")


async def require_owner(request: Request):
    body, telegram_id = await authenticated_user(request)
    if str(telegram_id) != OWNER_TELEGRAM_ID:
        raise HTTPException(403, "Управлять правами администраторов может только владелец")
    return body, telegram_id


async def runtime_setting(key: str, default: str):
    if not pool:
        return default
    value = await pool.fetchval("SELECT value FROM runtime_settings WHERE key=$1", key)
    return default if value is None else str(value)


ADMIN_ACTION_LABELS = {
    "player_update": "Изменение данных игрока",
    "inventory_manage": "Управление инвентарём",
    "admin_role_change": "Изменение роли администратора",
    "player_warning": "Предупреждение игроку",
    "player_ban": "Блокировка игрока",
    "chat_mute": "Выдача или снятие мута",
    "settings_update": "Изменение настроек экономики",
    "game_toggle": "Изменение доступности игры",
    "market_delete": "Удаление предмета рынка",
    "market_save": "Сохранение предмета рынка",
    "broadcast": "Рассылка игрокам",
    "account_deleted": "Удаление аккаунта",
    "account_restored": "Восстановление аккаунта",
    "account_reset": "Сброс аккаунта",
    "accounts_reset_all": "Сброс всех аккаунтов",
    "promo_save": "Создание промокода",
    "promo_toggle": "Изменение промокода",
}
ADMIN_DETAIL_LABELS = {
    "gold": "Баланс GOLD", "xp": "Опыт XP", "level": "Уровень",
    "banned": "Заблокирован", "vip": "VIP", "reason": "Причина",
    "hours": "Срок (часы)", "minutes": "Срок (минуты)",
    "warning_count": "Количество предупреждений", "blocked": "Автоблокировка",
    "action": "Действие", "item_id": "ID предмета", "item_type": "Тип предмета",
    "items_removed": "Удалено предметов", "enabled": "Включено",
    "game": "Игра", "archived": "Предмет архивирован", "name": "Название",
    "sent": "Отправлено", "failed": "Ошибок", "message": "Текст рассылки",
    "accounts": "Количество аккаунтов", "scope": "Область сброса",
    "code": "Промокод", "reward": "Награда GOLD", "max_uses": "Лимит активаций",
    "preserved": "Сохранённые данные",
}


def format_admin_log(row):
    admin_name = row["admin_name"] or "Неизвестный администратор"
    target_name = row["target_name"] or ""
    action = ADMIN_ACTION_LABELS.get(row["action"], row["action"])
    lines = [
        "<b>🛡️ ДЕЙСТВИЕ АДМИНИСТРАТОРА</b>",
        "<b>Действие:</b> " + html.escape(action),
        "<b>Администратор:</b> " + html.escape(admin_name) + " <code>(" + str(row["admin_id"]) + ")</code>",
    ]
    if row["target_id"] is not None:
        target_label = "Игрок / объект"
        if row["action"] in ("market_delete", "promo_toggle"):
            target_label = "ID объекта"
        target = (html.escape(target_name) + " " if target_name else "") + "<code>(" + str(row["target_id"]) + ")</code>"
        lines.append("<b>" + target_label + ":</b> " + target)
    details = row["details"] or {}
    if isinstance(details, str):
        try:
            details = json.loads(details)
        except Exception:
            details = {"details": details}
    if details:
        rendered = []
        for key, value in details.items():
            label = ADMIN_DETAIL_LABELS.get(str(key), str(key))
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            rendered.append(label + ": " + str(value))
        detail_text = "\n".join(rendered)
        if len(detail_text) > 2500:
            detail_text = detail_text[:2490] + "…"
        lines.append("<b>Подробности:</b>\n<pre>" + html.escape(detail_text) + "</pre>")
    created_at = row["created_at"]
    lines.append("<b>Время:</b> " + created_at.strftime("%d.%m.%Y %H:%M:%S UTC"))
    lines.append("<code>Запись #" + str(row["id"]) + "</code>")
    return "\n".join(lines)[:3900]


async def admin_log_forwarder():
    if not bot or not ADMIN_LOG_CHANNEL:
        return
    try:
        stored_id = await pool.fetchval("SELECT value FROM runtime_settings WHERE key='admin_log_last_id'")
        if stored_id is None:
            current_id = await pool.fetchval("SELECT COALESCE(MAX(id),0) FROM admin_actions")
            await pool.execute("""INSERT INTO runtime_settings(key,value) VALUES('admin_log_last_id',$1)
                ON CONFLICT(key) DO NOTHING""", str(current_id))
            last_id = int(current_id or 0)
        else:
            last_id = int(stored_id)
    except Exception:
        log.exception("Could not initialize Telegram admin log cursor")
        return

    while True:
        try:
            rows = await pool.fetch("""SELECT a.id,a.admin_id,a.action,a.target_id,a.details,a.created_at,
                COALESCE(NULLIF(ad.first_name,''),NULLIF(ad.username,''),'') AS admin_name,
                COALESCE(NULLIF(t.first_name,''),NULLIF(t.username,''),'') AS target_name
                FROM admin_actions a
                LEFT JOIN players ad ON ad.telegram_id=a.admin_id
                LEFT JOIN players t ON t.telegram_id=a.target_id
                WHERE a.id>$1 ORDER BY a.id ASC LIMIT 20""", last_id)
            if not rows:
                await asyncio.sleep(2)
                continue
            for row in rows:
                await bot.send_message(
                    chat_id=ADMIN_LOG_CHANNEL,
                    text=format_admin_log(row),
                    disable_web_page_preview=True,
                )
                last_id = int(row["id"])
                await pool.execute("""INSERT INTO runtime_settings(key,value,updated_at)
                    VALUES('admin_log_last_id',$1,NOW())
                    ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",
                    str(last_id))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Telegram admin log delivery failed; will retry")
            await asyncio.sleep(15)


@dp.message(Command("next"))
async def next_engine_handler(message: Message):
    if not WEBAPP_URL:
        await message.answer("🧪 Предпросмотр TOKYONIX NEXT пока не настроен: отсутствует WEBAPP_URL.")
        return
    next_url = WEBAPP_URL.rstrip("/") + "/static/next-engine/index.html"
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🧪 Открыть TOKYONIX NEXT", web_app=WebAppInfo(url=next_url))
    ]])
    await message.answer(
        "🧪 <b>TOKYONIX NEXT — тестовый стенд</b>\n\n"
        "Это отдельный прототип нового интерфейсного движка. Текущий аккаунт, баланс и игровые данные здесь пока не используются.",
        reply_markup=keyboard,
    )


@dp.message(CommandStart())
async def start_handler(message: Message):
    if not WEBAPP_URL:
        await message.answer("🎰 <b>TOKYONIX PROJECT</b>\n\nMini App пока настраивается. Владелец должен добавить WEBAPP_URL в переменные окружения.")
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🎰 Открыть TOKYONIX", web_app=WebAppInfo(url=WEBAPP_URL))]])
    await message.answer("🎰 <b>Добро пожаловать в TOKYONIX PROJECT!</b>\n\nТвоя игровая площадка уже ждёт тебя. Нажми кнопку ниже, чтобы открыть казино.", reply_markup=keyboard)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    task = asyncio.create_task(dp.start_polling(bot)) if bot else None
    admin_log_task = asyncio.create_task(admin_log_forwarder()) if bot and ADMIN_LOG_CHANNEL else None
    auction_task = asyncio.create_task(auction_settlement_loop())
    if not bot:
        log.warning("BOT_TOKEN is not set; bot polling is disabled.")
    try:
        yield
    finally:
        auction_task.cancel()
        if admin_log_task:
            admin_log_task.cancel()
            try:
                await admin_log_task
            except asyncio.CancelledError:
                pass
        try:
            await auction_task
        except asyncio.CancelledError:
            pass
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if bot:
            await bot.session.close()
        if pool:
            await pool.close()


app = FastAPI(title="TOKYONIX PROJECT", lifespan=lifespan)


@app.middleware("http")
async def prevent_stale_frontend_html_cache(request: Request, call_next):
    response = await call_next(request)
    if request.url.path in {"/", "/static/next-engine/index.html"}:
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/skins", StaticFiles(directory=str(Path(__file__).resolve().parent / "frontend-next" / "public" / "skins")), name="skins")


@app.get("/", response_class=HTMLResponse)
async def home():
    with open("static/index.html", "r", encoding="utf-8") as f:
        return f.read()


@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    database = "disconnected"
    if pool:
        try:
            # Touch PostgreSQL so the external uptime monitor also keeps Neon warm.
            await pool.fetchval("SELECT 1")
            database = "connected"
        except Exception:
            database = "unavailable"
            raise HTTPException(503, "Database unavailable")
    return {"status": "ok", "app": "TOKYONIX PROJECT", "database": database}

@app.post("/api/app-status")
async def app_status(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Некорректный запрос")
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    if not user:
        raise HTTPException(401, "Не удалось подтвердить Telegram-профиль")
    locked = False
    if pool and str(int(user["id"])) != OWNER_TELEGRAM_ID:
        value = await pool.fetchval("SELECT value FROM runtime_settings WHERE key='app_locked'")
        locked = str(value or "false").lower() == "true"
    return {"locked": locked}





_RADIO_TRACK_CACHE = {}
_MUSICBRAINZ_LOCK = threading.Lock()
_MUSICBRAINZ_LAST_REQUEST = 0.0

def _is_public_https_url(url: str) -> bool:
    try:
        parsed = urlsplit(str(url or ""))
        if parsed.scheme != "https" or not parsed.hostname:
            return False
        port = parsed.port or 443
        addresses = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
        return bool(addresses) and all(ipaddress.ip_address(item[4][0]).is_global for item in addresses)
    except Exception:
        return False


class _PublicHttpsRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_public_https_url(newurl):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_icy_track(stream_url: str):
    if not _is_public_https_url(stream_url):
        return None
    opener = urllib.request.build_opener(_PublicHttpsRedirect())
    request = urllib.request.Request(
        stream_url,
        headers={"Icy-MetaData": "1", "User-Agent": "TOKYONIX-CASINO/1.0", "Accept-Encoding": "identity"},
    )
    try:
        with opener.open(request, timeout=5) as response:
            metaint = int(response.headers.get("icy-metaint", "0") or 0)
            if metaint <= 0 or metaint > 262144:
                return None
            remaining = metaint
            while remaining:
                chunk = response.read(min(remaining, 16384))
                if not chunk:
                    return None
                remaining -= len(chunk)
            size_byte = response.read(1)
            if not size_byte:
                return None
            metadata_size = size_byte[0] * 16
            if metadata_size <= 0:
                return None
            metadata = response.read(metadata_size).decode("utf-8", "replace").strip("\x00 ")
            match = re.search(r"""StreamTitle\s*=\s*['"]([^'"]*)['"]""", metadata, re.I)
            if not match:
                return None
            title = re.sub(r"\s+", " ", match.group(1)).strip()
            if not title or title.lower() in {"unknown", "untitled", "no title"}:
                return None
            if " - " in title:
                artist, track = title.split(" - ", 1)
            else:
                artist, track = "", title
            return {"title": track.strip(), "artist": artist.strip(), "raw": title}
    except Exception as exc:
        log.info("Radio ICY metadata unavailable: %s", exc)
        return None


def _musicbrainz_json(url, headers):
    global _MUSICBRAINZ_LAST_REQUEST
    with _MUSICBRAINZ_LOCK:
        wait = 1.1 - (time.monotonic() - _MUSICBRAINZ_LAST_REQUEST)
        if wait > 0:
            time.sleep(wait)
        _MUSICBRAINZ_LAST_REQUEST = time.monotonic()
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read(500000).decode("utf-8", "replace"))


def _lookup_musicbrainz_tags(track):
    title = str(track.get("title") or "").strip()
    artist = str(track.get("artist") or "").strip()
    if not title:
        return []
    query = f'recording:"{title}"'
    if artist:
        query += f' AND artist:"{artist}"'
    search_url = "https://musicbrainz.org/ws/2/recording/?" + urlencode({"query": query, "fmt": "json", "limit": 3})
    headers = {"User-Agent": "TOKYONIX-CASINO/1.0 (radio track genre lookup)", "Accept": "application/json"}
    try:
        payload = _musicbrainz_json(search_url, headers)
        recordings = payload.get("recordings") or []
        if not recordings:
            return []
        best = recordings[0]
        if int(best.get("score") or 0) < 70 or not best.get("id"):
            return []
        detail_url = "https://musicbrainz.org/ws/2/recording/" + str(best["id"]) + "?" + urlencode({"inc": "tags", "fmt": "json"})
        detail = _musicbrainz_json(detail_url, headers)
        return [str(item.get("name") or "").lower() for item in (detail.get("tags") or []) if item.get("name")]
    except Exception as exc:
        log.info("MusicBrainz track genre lookup unavailable: %s", exc)
        return []


def _classify_track_tags(tags):
    words = set()
    for tag in tags:
        words.update(re.findall(r"[a-z0-9]+", str(tag).lower()))
    if "uptempo" in words:
        return "uptempo"
    if "jumpstyle" in words or "hardstyle" in words or "frenchcore" in words:
        return "jumpstyle"
    if "phonk" in words or ("drift" in words and "phonk" in words):
        return "phonk"
    if "hardcore" in words or "gabber" in words or "speedcore" in words or "terrorcore" in words:
        return "hardcore"
    return None


def _get_radio_track_info(station_uuid: str):
    now = datetime.now(timezone.utc).timestamp()
    cached = _RADIO_TRACK_CACHE.get(station_uuid)
    if cached and now - cached[0] < 8:
        return cached[1]
    try:
        station_url = "https://de1.api.radio-browser.info/json/stations/byuuid/" + station_uuid
        request = urllib.request.Request(station_url, headers={"User-Agent": "TOKYONIX-CASINO/1.0", "Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=4) as response:
            rows = json.loads(response.read(200000).decode("utf-8", "replace"))
        station = rows[0] if isinstance(rows, list) and rows else None
        if not station or not station.get("url_resolved"):
            result = {"status": "unavailable", "message": "Не удалось получить поток станции."}
        else:
            track = _read_icy_track(str(station["url_resolved"]))
            if not track:
                result = {"status": "unavailable", "message": "Станция не передаёт метаданные текущего трека."}
            else:
                tags = _lookup_musicbrainz_tags(track)
                result = {
                    "status": "ok",
                    "title": track["title"],
                    "artist": track["artist"],
                    "genre": _classify_track_tags(tags),
                    "tags": tags[:8],
                    "message": "Трек получен из эфира; жанр определён по музыкальным тегам." if tags else "Трек получен из эфира, но жанровые теги для него не найдены.",
                }
    except Exception as exc:
        log.info("Radio track lookup failed: %s", exc)
        result = {"status": "unavailable", "message": "Сейчас не удалось проверить трек станции."}
    if result.get("status") == "ok":
        _RADIO_TRACK_CACHE[station_uuid] = (now, result)
    else:
        _RADIO_TRACK_CACHE.pop(station_uuid, None)
    return result


@app.post("/api/radio/track")
async def radio_track_info(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    station_uuid = str(body.get("stationuuid") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f-]{36}", station_uuid):
        raise HTTPException(400, "Некорректный идентификатор радиостанции")
    return await asyncio.to_thread(_get_radio_track_info, station_uuid)


@app.post("/api/login")
async def login(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request, allow_deleted=True, allow_restricted=True)
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    async with pool.acquire() as db:
        await db.execute("""INSERT INTO players (telegram_id, username, first_name)
            VALUES ($1,$2,$3) ON CONFLICT (telegram_id) DO UPDATE
            SET username=EXCLUDED.username, first_name=EXCLUDED.first_name, last_seen=NOW()
            WHERE players.is_deleted=FALSE""",
            telegram_id, user.get("username"), user.get("first_name") or "Игрок")
        row = await db.fetchrow("SELECT telegram_id, player_id, username, first_name, gold, xp, level, is_vip, is_deleted, is_banned, ban_reason, ban_until FROM players WHERE telegram_id=$1", telegram_id)
    deleted=bool(row["is_deleted"])
    banned=bool(row["is_banned"] and (not row["ban_until"] or row["ban_until"] > __import__("datetime").datetime.now(__import__("datetime").timezone.utc)))
    return {"player": {"id": row["player_id"], "telegram_id": row["telegram_id"], "username": row["username"], "first_name": row["first_name"], "gold": str(gold_to_int(row["gold"])), "xp": row["xp"], "level": min(MAX_PLAYER_LEVEL, int(row["level"])), "vip": row["is_vip"]}, "is_admin": bool(ADMIN_TELEGRAM_ID and str(telegram_id) == ADMIN_TELEGRAM_ID), "account_deleted":deleted,"banned":banned,"ban_reason":row["ban_reason"],"ban_until":row["ban_until"].isoformat() if row["ban_until"] else None}


SYMBOLS = ["🍒", "🍋", "🍇", "🔔", "💎", "7️⃣"]
MULTIPLIERS = {"🍒": 3, "🍋": 4, "🍇": 5, "🔔": 8, "💎": 15, "7️⃣": 30}
WEIGHTS = [32, 27, 20, 12, 7, 2]


@app.post("/api/slots/play")
async def play_slots(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    try:
        bet = int(body.get("bet", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Ставка должна быть числом")
    min_bet = int(await runtime_setting("min_bet", str(MIN_BET)))
    max_bet = int(await runtime_setting("max_bet", str(MAX_BET)))
    if (await runtime_setting("game_slots_enabled", "true")).lower() != "true":
        raise HTTPException(403, "Слоты временно отключены администрацией")
    if bet < min_bet or bet > max_bet:
        raise HTTPException(400, f"Ставка должна быть от {min_bet} до {max_bet:,} GOLD".replace(",", " "))
    request_id = str(body.get("requestId", ""))
    if len(request_id) < 12 or len(request_id) > 80:
        raise HTTPException(400, "Некорректный идентификатор игры")
    async with pool.acquire() as db:
        async with db.transaction():
            previous = await db.fetchrow("""SELECT bet, symbols, multiplier, payout, net, balance_after
                FROM slot_games WHERE request_id=$1 AND telegram_id=$2""", request_id, telegram_id)
            if previous:
                return {"bet": gold_to_int(previous["bet"]), "symbols": json.loads(previous["symbols"]),
                    "multiplier": gold_to_int(previous["multiplier"]), "payout": gold_to_int(previous["payout"]),
                    "net": gold_to_int(previous["net"]), "balance": str(gold_to_int(previous["balance_after"])), "duplicate": True}
            player = await db.fetchrow("SELECT gold,xp,level FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            current_balance = gold_to_int(player["gold"])
            if current_balance < bet:
                raise HTTPException(400, "Недостаточно GOLD для этой ставки")
            symbols = secrets.SystemRandom().choices(SYMBOLS, weights=WEIGHTS, k=3)
            multiplier = MULTIPLIERS[symbols[0]] if symbols[0] == symbols[1] == symbols[2] else 0
            payout = bet * multiplier
            net = payout - bet
            base_balance = current_balance + net
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'game',$2,$3,$4,$5) ON CONFLICT (reference_id) DO NOTHING""",
                telegram_id,str(net),"G"+str(base_balance),"Слоты · ставка "+str(bet),"slot:"+request_id)
            progress = await apply_xp_progress(db, telegram_id, player, base_balance, 1)
            balance = progress["balance"]
            await db.execute("""INSERT INTO slot_games
                (request_id, telegram_id, bet, symbols, multiplier, payout, net, balance_after)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8)""",
                request_id, telegram_id, str(bet), json.dumps(symbols, ensure_ascii=False),
                str(multiplier), str(payout), str(net), "G" + str(balance))
    return {"bet": bet, "symbols": symbols, "multiplier": multiplier, "payout": payout, "net": net,
        "balance": str(balance), "xp": progress["xp"], "level": progress["level"],
        "level_rewards": progress["level_rewards"], "duplicate": False}


def draw_card():
    rank = secrets.choice(["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"])
    return {"rank": rank, "value": 11 if rank == "A" else (10 if rank in ("J", "Q", "K") else int(rank))}


def hand_value(cards):
    total = sum(c["value"] for c in cards)
    aces = sum(1 for c in cards if c["rank"] == "A")
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def resolve_game(game, choice):
    rng = secrets.SystemRandom()
    if game == "roulette":
        if choice not in ("red", "black", "green") and not (choice.isdigit() and 0 <= int(choice) <= 36):
            raise HTTPException(400, "Выбери цвет или число от 0 до 36")
        number = rng.randrange(37)
        red_numbers = {1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36}
        color = "green" if number == 0 else ("red" if number in red_numbers else "black")
        win = (choice == color) if choice in ("red", "black", "green") else (choice.isdigit() and int(choice) == number)
        multiplier = 36 if choice.isdigit() else (14 if choice == "green" else 2)
        return {"number": number, "color": color, "label": f"{number} · {color.upper()}", "win": win, "multiplier": multiplier if win else 0}, (multiplier if win else 0)
    if game == "dice":
        if choice not in ("low", "high"):
            raise HTTPException(400, "Выбери 1–3 или 4–6")
        roll = rng.randint(1, 6)
        win = (roll <= 3) if choice == "low" else (roll >= 4)
        return {"roll": roll, "label": f"🎲 Выпало {roll}", "win": win, "multiplier": 2 if win else 0}, (2 if win else 0)
    if game == "coin":
        if choice not in ("heads", "tails"):
            raise HTTPException(400, "Выбери орла или решку")
        side = rng.choice(["heads", "tails"])
        win = side == choice
        return {"side": side, "label": "🪙 " + ("ОРЁЛ" if side == "heads" else "РЕШКА"), "win": win, "multiplier": 2 if win else 0}, (2 if win else 0)
    if game == "blackjack":
        player = [draw_card(), draw_card()]
        dealer = [draw_card(), draw_card()]
        player_total = hand_value(player)
        dealer_total = hand_value(dealer)
        natural = player_total == 21
        while player_total < 17:
            player.append(draw_card())
            player_total = hand_value(player)
        while dealer_total < 17:
            dealer.append(draw_card())
            dealer_total = hand_value(dealer)
        if player_total > 21:
            outcome, multiplier = "loss", 0
        elif dealer_total > 21 or player_total > dealer_total:
            outcome, multiplier = "win", (2.5 if natural else 2)
        elif player_total == dealer_total:
            outcome, multiplier = "push", 1
        else:
            outcome, multiplier = "loss", 0
        return {"player": [c["rank"] for c in player], "dealer": [c["rank"] for c in dealer], "player_total": player_total, "dealer_total": dealer_total, "outcome": outcome, "label": f"Твои {player_total} · дилер {dealer_total}", "multiplier": multiplier}, multiplier
    raise HTTPException(400, "Неизвестная игра")


@app.post("/api/games/play")
async def play_game(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    game = str(body.get("game", ""))
    choice = str(body.get("choice", ""))
    try:
        bet = int(body.get("bet", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Ставка должна быть числом")
    min_bet = int(await runtime_setting("min_bet", str(MIN_BET)))
    max_bet = int(await runtime_setting("max_bet", str(MAX_BET)))
    game_setting_key = {"roulette":"game_roulette_enabled","blackjack":"game_blackjack_enabled","dice":"game_dice_enabled","coin":"game_coin_enabled","crash":"game_crash_enabled"}.get(game, "")
    if game_setting_key and (await runtime_setting(game_setting_key, "true")).lower() != "true":
        raise HTTPException(403, "Эта игра временно отключена администрацией")
    if bet < min_bet or bet > max_bet:
        raise HTTPException(400, f"Ставка должна быть от {min_bet} до {max_bet:,} GOLD".replace(",", " "))
    request_id = str(body.get("requestId", ""))
    if len(request_id) < 12 or len(request_id) > 80:
        raise HTTPException(400, "Некорректный идентификатор игры")
    if game not in ("roulette", "dice", "coin", "blackjack"):
        raise HTTPException(400, "Неизвестная игра")
    async with pool.acquire() as db:
        async with db.transaction():
            previous = await db.fetchrow("""SELECT game, bet, choice, result_json, payout, net, balance_after
                FROM casino_games WHERE request_id=$1 AND telegram_id=$2""", request_id, telegram_id)
            if previous:
                return {"game": previous["game"], "bet": gold_to_int(previous["bet"]), "choice": previous["choice"],
                    "result": json.loads(previous["result_json"]), "payout": gold_to_int(previous["payout"]),
                    "net": gold_to_int(previous["net"]), "balance": str(gold_to_int(previous["balance_after"])), "duplicate": True}
            player = await db.fetchrow("SELECT gold,xp,level FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            current_balance = gold_to_int(player["gold"])
            if current_balance < bet:
                raise HTTPException(400, "Недостаточно GOLD для этой ставки")
            result, multiplier = resolve_game(game, choice)
            payout = int(bet * multiplier)
            net = payout - bet
            base_balance = current_balance + net
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'game',$2,$3,$4,$5) ON CONFLICT (reference_id) DO NOTHING""",
                telegram_id,str(net),"G"+str(base_balance),game+" · ставка "+str(bet),"game:"+request_id)
            progress = await apply_xp_progress(db, telegram_id, player, base_balance, 1)
            balance = progress["balance"]
            await db.execute("""INSERT INTO casino_games
                (request_id, telegram_id, game, bet, choice, result_json, payout, net, balance_after)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
                request_id, telegram_id, game, str(bet), choice, json.dumps(result, ensure_ascii=False),
                str(payout), str(net), "G" + str(balance))
    return {"game": game, "bet": bet, "choice": choice, "result": result, "payout": payout, "net": net,
        "balance": str(balance), "xp": progress["xp"], "level": progress["level"],
        "level_rewards": progress["level_rewards"], "duplicate": False}





CRASH_GROWTH_RATE = 0.12
CRASH_BETTING_SECONDS = 6
CRASH_ADVISORY_LOCK = 781234567890


def crash_multiplier(started_at, now):
    elapsed = max(0.0, (now - started_at).total_seconds())
    return round(math.exp(elapsed * CRASH_GROWTH_RATE), 2)


async def advance_crash_round(db):
    """Lock and advance the shared round; outcomes use PostgreSQL time."""
    await db.execute("SELECT pg_advisory_xact_lock($1)", CRASH_ADVISORY_LOCK)
    now = await db.fetchval("SELECT clock_timestamp()")
    current = await db.fetchrow("SELECT * FROM crash_rounds ORDER BY id DESC LIMIT 1 FOR UPDATE")
    if not current or current["status"] == "crashed":
        random_value = secrets.randbelow(990001) / 1000000
        crash_at = max(1.0, round(0.99 / (1 - random_value), 2))
        return await db.fetchrow("""INSERT INTO crash_rounds(status,betting_ends_at,crash_at)
            VALUES('betting',clock_timestamp()+($1 * INTERVAL '1 second'),$2) RETURNING *""",
            CRASH_BETTING_SECONDS, str(crash_at))
    if current["status"] == "betting" and now >= current["betting_ends_at"]:
        current = await db.fetchrow("""UPDATE crash_rounds SET status='running',started_at=betting_ends_at
            WHERE id=$1 RETURNING *""", current["id"])
    if current["status"] == "running":
        crash_seconds = math.log(max(1.0, float(current["crash_at"]))) / CRASH_GROWTH_RATE
        if now >= current["started_at"] + timedelta(seconds=crash_seconds):
            current = await db.fetchrow("""UPDATE crash_rounds SET status='crashed',crashed_at=clock_timestamp()
                WHERE id=$1 RETURNING *""", current["id"])
            pending = await db.fetch("""SELECT * FROM crash_bets
                WHERE round_id=$1 AND status='pending' ORDER BY id FOR UPDATE""", current["id"])
            for wager in pending:
                player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", wager["telegram_id"])
                balance = gold_to_int(player["gold"]) if player else 0
                result = {"crash_at": float(current["crash_at"]), "label": "Краш на x" + str(float(current["crash_at"]))}
                await db.execute("""INSERT INTO casino_games
                    (request_id,telegram_id,game,bet,choice,result_json,payout,net,balance_after)
                    VALUES($1,$2,'crash',$3,'lost',$4,'0',$5,$6)
                    ON CONFLICT(request_id) DO NOTHING""",
                    "crash:" + wager["request_id"], wager["telegram_id"], wager["bet"],
                    json.dumps(result, ensure_ascii=False), "-" + str(gold_to_int(wager["bet"])), "G" + str(balance))
                await db.execute("""UPDATE crash_bets SET status='lost',payout='0',net=$1,balance_after=$2
                    WHERE id=$3 AND status='pending'""",
                    "-" + str(gold_to_int(wager["bet"])), "G" + str(balance), wager["id"])
    return current


@app.post("/api/crash/state")
async def crash_state(request: Request):
    _, telegram_id = await authenticated_user(request)
    if (await runtime_setting("game_crash_enabled", "true")).lower() != "true":
        raise HTTPException(403, "Crash временно отключён администрацией")
    async with pool.acquire() as db:
        # State polling is frequent. Avoid taking the global round-advance lock on
        # every poll; acquire it only when a round actually needs a transition.
        current = await db.fetchrow("SELECT * FROM crash_rounds ORDER BY id DESC LIMIT 1")
        now = await db.fetchval("SELECT clock_timestamp()")
        needs_advance = current is None or current["status"] == "crashed"
        if current and current["status"] == "betting":
            needs_advance = now >= current["betting_ends_at"]
        elif current and current["status"] == "running":
            crash_seconds = math.log(max(1.0, float(current["crash_at"]))) / CRASH_GROWTH_RATE
            needs_advance = now >= current["started_at"] + timedelta(seconds=crash_seconds)
        if needs_advance:
            async with db.transaction():
                current = await advance_crash_round(db)
                now = await db.fetchval("SELECT clock_timestamp()")
        wager = await db.fetchrow("SELECT * FROM crash_bets WHERE round_id=$1 AND telegram_id=$2",
            current["id"], telegram_id)
        player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1", telegram_id)
        multiplier = 1.0
        elapsed = 0.0
        if current["status"] == "running":
            elapsed = max(0.0, (now - current["started_at"]).total_seconds())
            multiplier = min(float(current["crash_at"]), crash_multiplier(current["started_at"], now))
        remaining = max(0.0, (current["betting_ends_at"] - now).total_seconds()) if current["status"] == "betting" else 0.0
        return {"round_id": current["id"], "status": current["status"],
            "betting_remaining": round(remaining, 2), "multiplier": multiplier,
            "elapsed": round(elapsed, 2),
            "crash_at": float(current["crash_at"]) if current["status"] == "crashed" else None,
            "bet": ({"status": wager["status"], "amount": gold_to_int(wager["bet"]),
                "payout": gold_to_int(wager["payout"]), "net": gold_to_int(wager["net"]),
                "cashout_multiplier": float(wager["cashout_multiplier"]) if wager["cashout_multiplier"] else None}
                if wager else None),
            "balance": str(gold_to_int(player["gold"])) if player else "0"}


@app.post("/api/crash/bet")
async def crash_place_bet(request: Request):
    body, telegram_id = await authenticated_user(request)
    if (await runtime_setting("game_crash_enabled", "true")).lower() != "true":
        raise HTTPException(403, "Crash временно отключён администрацией")
    try:
        bet = int(body.get("bet", 0))
        request_id = str(body.get("requestId", ""))
    except (TypeError, ValueError):
        raise HTTPException(400, "Проверь размер ставки")
    min_bet = 1
    max_bet = int(await runtime_setting("max_bet", str(MAX_BET)))
    if bet < min_bet or bet > max_bet:
        raise HTTPException(400, f"Ставка должна быть от {min_bet} до {max_bet:,} GOLD".replace(",", " "))
    if len(request_id) < 12 or len(request_id) > 80:
        raise HTTPException(400, "Некорректный идентификатор ставки")
    async with pool.acquire() as db:
        async with db.transaction():
            current = await advance_crash_round(db)
            previous = await db.fetchrow("SELECT * FROM crash_bets WHERE request_id=$1 AND telegram_id=$2", request_id, telegram_id)
            if previous:
                player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1", telegram_id)
                return {"round_id": previous["round_id"], "bet": gold_to_int(previous["bet"]), "balance": str(gold_to_int(player["gold"])), "duplicate": True}
            if current["status"] != "betting":
                raise HTTPException(409, "Приём ставок на этот раунд уже закрыт")
            existing = await db.fetchrow("SELECT id FROM crash_bets WHERE round_id=$1 AND telegram_id=$2", current["id"], telegram_id)
            if existing:
                raise HTTPException(409, "Ты уже сделал ставку в этом раунде")
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Профиль не найден")
            balance = gold_to_int(player["gold"])
            if balance < bet:
                raise HTTPException(400, "Недостаточно GOLD")
            new_balance = balance - bet
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G" + str(new_balance), telegram_id)
            await db.execute("""INSERT INTO crash_bets(round_id,telegram_id,request_id,bet)
                VALUES($1,$2,$3,$4)""", current["id"], telegram_id, request_id, str(bet))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'game',$2,$3,$4,$5) ON CONFLICT(reference_id) DO NOTHING""",
                telegram_id, "-" + str(bet), "G" + str(new_balance), "Crash · ставка в раунде #" + str(current["id"]), "crash-bet:" + request_id)
            return {"round_id": current["id"], "bet": bet, "balance": str(new_balance), "duplicate": False}


@app.post("/api/crash/cashout")
async def crash_cashout(request: Request):
    # Timestamp the request before authentication, pool acquisition, or SQL work.
    # This prevents database/network processing time from turning an on-time click
    # into a late cashout.
    request_received_at = datetime.now(timezone.utc)
    body, telegram_id = await authenticated_user(request)
    try:
        round_id = int(body.get("roundId", 0))
        click_elapsed = float(body.get("clickElapsed", -1))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный раунд")
    if not math.isfinite(click_elapsed) or click_elapsed < 0:
        raise HTTPException(400, "Некорректное время нажатия")
    async with pool.acquire() as db:
        async with db.transaction():
            round_row = await db.fetchrow("SELECT * FROM crash_rounds WHERE id=$1", round_id)
            if not round_row:
                raise HTTPException(404, "Раунд не найден")
            wager = await db.fetchrow(
                "SELECT * FROM crash_bets WHERE round_id=$1 AND telegram_id=$2 FOR UPDATE",
                round_id, telegram_id)
            if not wager:
                raise HTTPException(404, "Ставка в этом раунде не найдена")
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            balance = gold_to_int(player["gold"]) if player else 0
            if wager["status"] == "cashed_out":
                return {"status": "cashed_out", "multiplier": float(wager["cashout_multiplier"]),
                    "payout": gold_to_int(wager["payout"]), "net": gold_to_int(wager["net"]),
                    "balance": str(balance), "duplicate": True}
            if wager["status"] not in ("pending", "lost") or not round_row["started_at"]:
                raise HTTPException(409, "Вывод уже недоступен в этом раунде")
            crash_seconds = math.log(max(1.0, float(round_row["crash_at"]))) / CRASH_GROWTH_RATE
            server_elapsed = max(0.0, (request_received_at - round_row["started_at"]).total_seconds())
            # The browser timestamps the physical click against the last server
            # state anchor. This preserves an on-time click across mobile/network
            # latency, while rejecting client timestamps that are in the future.
            if click_elapsed > server_elapsed + 0.35:
                raise HTTPException(409, "Некорректное время нажатия")
            if click_elapsed >= crash_seconds:
                raise HTTPException(409, "Слишком поздно — раунд уже закончился")
            click_at = round_row["started_at"] + timedelta(seconds=click_elapsed)
            multiplier = min(float(round_row["crash_at"]),
                crash_multiplier(round_row["started_at"], click_at))
            payout = int(gold_to_int(wager["bet"]) * multiplier)
            net = payout - gold_to_int(wager["bet"])
            new_balance = balance + payout
            result = {"cashout_at": multiplier, "label": "Успешный вывод на x" + str(multiplier)}
            updated = await db.fetchrow("""UPDATE crash_bets SET status='cashed_out',payout=$1,net=$2,
                cashout_multiplier=$3,balance_after=$4 WHERE id=$5 AND status IN ('pending','lost')
                RETURNING id""",
                str(payout), str(net), str(multiplier), "G" + str(new_balance), wager["id"])
            if not updated:
                raise HTTPException(409, "Ставка уже обработана")
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2",
                "G" + str(new_balance), telegram_id)
            await db.execute("""INSERT INTO casino_games
                (request_id,telegram_id,game,bet,choice,result_json,payout,net,balance_after)
                VALUES($1,$2,'crash',$3,$4,$5,$6,$7,$8)
                ON CONFLICT(request_id) DO UPDATE SET choice=EXCLUDED.choice,
                    result_json=EXCLUDED.result_json,payout=EXCLUDED.payout,
                    net=EXCLUDED.net,balance_after=EXCLUDED.balance_after""",
                "crash:" + wager["request_id"], telegram_id, wager["bet"], str(multiplier),
                json.dumps(result, ensure_ascii=False), str(payout), str(net), "G" + str(new_balance))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'game',$2,$3,$4,$5) ON CONFLICT(reference_id) DO NOTHING""",
                telegram_id, str(payout), "G" + str(new_balance), "Crash · вывод x" + str(multiplier),
                "crash-payout:" + wager["request_id"])
            return {"status": "cashed_out", "multiplier": multiplier, "payout": payout,
                "net": net, "balance": str(new_balance), "duplicate": False}

@app.post("/api/crash/play")
async def play_crash_legacy(request: Request):
    raise HTTPException(410, "Crash теперь работает через общие раунды: используй новый интерфейс.")


@app.post("/api/games/history")
async def games_history(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT game, bet, result_json, payout, net, created_at
            FROM casino_games WHERE telegram_id=$1 ORDER BY id DESC LIMIT 20""", telegram_id)
    return {"games": [{"game": r["game"], "bet": gold_to_int(r["bet"]), "result": json.loads(r["result_json"]),
        "payout": gold_to_int(r["payout"]), "net": gold_to_int(r["net"]), "created_at": r["created_at"].isoformat()} for r in rows]}


@app.post("/api/slots/history")
async def slots_history(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT bet, symbols, multiplier, payout, net, created_at
            FROM slot_games WHERE telegram_id=$1 ORDER BY id DESC LIMIT 10""", telegram_id)
    return {"games": [{"bet": gold_to_int(r["bet"]), "symbols": json.loads(r["symbols"]),
        "multiplier": gold_to_int(r["multiplier"]), "payout": gold_to_int(r["payout"]),
        "net": gold_to_int(r["net"]), "created_at": r["created_at"].isoformat()} for r in rows]}




DAILY_REWARD = 1000

@app.post("/api/daily/claim")
async def claim_daily_reward(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        async with db.transaction():
            # Read player, VIP, reward setting and today's claim in one round trip.
            player = await db.fetchrow("""SELECT p.gold,p.xp,p.level,p.is_vip,
                    (NOW() AT TIME ZONE 'UTC')::date AS claim_date,
                    (SELECT amount FROM daily_claims d
                     WHERE d.telegram_id=p.telegram_id
                       AND d.claim_date=(NOW() AT TIME ZONE 'UTC')::date) AS claimed_amount,
                    (SELECT value FROM runtime_settings WHERE key='daily_reward') AS configured_reward
                FROM players p WHERE p.telegram_id=$1 FOR UPDATE OF p""", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            if player["claimed_amount"] is not None:
                return {"claimed": False, "amount": gold_to_int(player["claimed_amount"]),
                    "balance": str(gold_to_int(player["gold"])),
                    "message": "Ежедневная награда уже получена сегодня"}
            is_vip = bool(player["is_vip"])
            amount = int(player["configured_reward"] or DAILY_REWARD)
            if is_vip:
                amount *= 2
            today = player["claim_date"]
            base_balance = gold_to_int(player["gold"]) + amount
            await db.execute("INSERT INTO daily_claims (telegram_id,claim_date,amount) VALUES ($1,$2,$3)",
                telegram_id,today,str(amount))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'daily',$2,$3,'Ежедневная награда',$4)""",
                telegram_id,str(amount),"G"+str(base_balance),"daily:"+str(telegram_id)+":"+str(today))
            progress = await apply_xp_progress(db, telegram_id, player, base_balance, 10 if is_vip else 5)
            balance = progress["balance"]
    return {"claimed": True, "amount": amount, "balance": str(balance), "xp": progress["xp"],
        "level": progress["level"], "level_rewards": progress["level_rewards"], "message": "Ежедневная награда начислена"}

@app.post("/api/profile/stats")
async def profile_stats(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        if str(telegram_id) == OWNER_TELEGRAM_ID:
            developer_prefix_id = await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Разработчик' ORDER BY id LIMIT 1")
            if developer_prefix_id:
                await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING",telegram_id,developer_prefix_id)
                await db.execute("UPDATE players SET profile_prefix_item_id=$1 WHERE telegram_id=$2",developer_prefix_id,telegram_id)
        else:
            is_admin_role = await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)",telegram_id)
            if is_admin_role:
                admin_prefix_id = await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1")
                if admin_prefix_id:
                    await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING",telegram_id,admin_prefix_id)
                    await db.execute("UPDATE players SET profile_prefix_item_id=$1 WHERE telegram_id=$2",admin_prefix_id,telegram_id)
        player = await db.fetchrow("""SELECT p.player_id,p.telegram_id,p.username,p.first_name,p.gold,p.xp,p.level,p.is_vip,p.avatar,p.profile_frame,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,p.created_at,
            CASE WHEN p.telegram_id::text=$2 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE((SELECT string_agg(et.title,' · ' ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),COALESCE(mi.effect_value,'')) END AS prefix_value,
            CASE WHEN p.telegram_id::text=$2 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' WHEN EXISTS(SELECT 1 FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id) THEN 'Префикс участника' ELSE COALESCE(mi.description,'') END AS prefix_description,
            deco.effect_value AS decoration_value,deco.image_url AS decoration_image_url
            FROM players p LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
            LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
            LEFT JOIN market_items deco ON deco.id=p.profile_decoration_item_id AND EXISTS(SELECT 1 FROM player_inventory di WHERE di.telegram_id=p.telegram_id AND di.item_id=deco.id)
            WHERE p.telegram_id=$1""", telegram_id, OWNER_TELEGRAM_ID)
        if not player:
            raise HTTPException(404, "Профиль не найден")
        slot = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(net::numeric),0) AS net FROM slot_games WHERE telegram_id=$1", telegram_id)
        other = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(net::numeric),0) AS net FROM casino_games WHERE telegram_id=$1", telegram_id)
        outcome = await db.fetchrow("""SELECT COUNT(*) FILTER (WHERE net::numeric < 0) AS losses,
            COALESCE(MAX(GREATEST(net::numeric,0)),0) AS biggest_win
            FROM (SELECT net FROM slot_games WHERE telegram_id=$1 UNION ALL
                  SELECT net FROM casino_games WHERE telegram_id=$1) g""", telegram_id)
        wins = await db.fetchval("SELECT COUNT(*) FROM (SELECT net FROM slot_games WHERE telegram_id=$1 UNION ALL SELECT net FROM casino_games WHERE telegram_id=$1) g WHERE net::numeric > 0", telegram_id)
        task_titles = await db.fetch("SELECT title FROM player_task_titles WHERE telegram_id=$1 ORDER BY created_at,title",telegram_id)
        equipped_titles = await db.fetch("SELECT title FROM player_equipped_titles WHERE telegram_id=$1 ORDER BY position,created_at",telegram_id)
    unlocked_titles = list(dict.fromkeys(str(r["title"]) for r in task_titles if r["title"]))
    if telegram_id == int(OWNER_TELEGRAM_ID) and "Разработчик" not in unlocked_titles:
        unlocked_titles.insert(0, "Разработчик")
    if player["is_vip"] and "VIP" not in unlocked_titles:
        unlocked_titles.append("VIP")
    title_list = [str(r["title"]) for r in equipped_titles if str(r["title"]) in unlocked_titles][:3]
    return {"player":{"id":player["player_id"],"username":player["username"],"first_name":player["first_name"],"gold":str(gold_to_int(player["gold"])),"xp":player["xp"],"level":player["level"],"vip":player["is_vip"],"avatar":player["avatar"],"frame":player["profile_frame"],"nickname_color":player["nickname_color"],"nickname_font":player["profile_nickname_font"],"nickname_effect":player["profile_nickname_effect"],"decoration_value":player["decoration_value"] or "","decoration_image_url":player["decoration_image_url"] or "","prefix":player["prefix_value"] or "","prefix_description":player["prefix_description"] or "","task_titles":title_list,"unlocked_titles":unlocked_titles,"created_at":player["created_at"].isoformat()},"stats":{"games":int(slot["games"])+int(other["games"]),"wins":int(wins),"losses":int(outcome["losses"]),"win_rate":round(int(wins)*100/(int(slot["games"])+int(other["games"])),1) if int(slot["games"])+int(other["games"]) else 0,"biggest_win":str(int(outcome["biggest_win"])),"wagered":str(int(slot["wagered"])+int(other["wagered"])),"net":str(int(slot["net"])+int(other["net"]))}}



@app.post("/api/profile/titles")
async def update_equipped_titles(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    raw_titles = body.get("titles", [])
    if not isinstance(raw_titles, list) or len(raw_titles) > 3 or any(not isinstance(t, str) for t in raw_titles):
        raise HTTPException(400, "Можно выбрать не более трёх префиксов")
    titles = list(dict.fromkeys(t.strip() for t in raw_titles if t.strip()))
    if len(titles) > 3:
        raise HTTPException(400, "Можно выбрать не более трёх титулов")
    async with pool.acquire() as db:
        async with db.transaction():
            rows = await db.fetch("SELECT title FROM player_task_titles WHERE telegram_id=$1", telegram_id)
            unlocked = {str(row["title"]) for row in rows if row["title"]}
            if str(telegram_id) == OWNER_TELEGRAM_ID:
                unlocked.add("Разработчик")
            is_vip = await db.fetchval("SELECT is_vip FROM players WHERE telegram_id=$1", telegram_id)
            if is_vip:
                unlocked.add("VIP")
            if any(title not in unlocked for title in titles):
                raise HTTPException(403, "Можно применять только открытые префиксы")
            await db.execute("DELETE FROM player_equipped_titles WHERE telegram_id=$1", telegram_id)
            for position, title in enumerate(titles):
                await db.execute("INSERT INTO player_equipped_titles(telegram_id,title,position) VALUES($1,$2,$3)",telegram_id,title,position)
            prefix_value = " · ".join(titles)
            prefix_description = "Префиксы участника" if titles else ""
            await db.execute("UPDATE players SET prefix_value=$1,prefix_description=$2 WHERE telegram_id=$3",prefix_value,prefix_description,telegram_id)
    return {"success":True,"titles":titles,"message":"Префиксы обновлены"}

@app.post("/api/player/profile")
async def public_player_profile(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, viewer_id = await authenticated_user(request)
    try:
        public_id = int(body.get("player_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный ID игрока")
    if public_id <= 0:
        raise HTTPException(400, "Некорректный ID игрока")
    async with pool.acquire() as db:
        player = await db.fetchrow("""SELECT p.player_id,p.username,p.first_name,p.xp,p.level,p.is_vip,p.avatar,p.profile_frame,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,p.created_at,
            CASE WHEN p.telegram_id::text=$2 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE((SELECT string_agg(et.title,' · ' ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),COALESCE(mi.effect_value,'')) END AS prefix_value,
            CASE WHEN p.telegram_id::text=$2 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' WHEN EXISTS(SELECT 1 FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id) THEN 'Префикс участника' ELSE COALESCE(mi.description,'') END AS prefix_description,
            deco.effect_value AS decoration_value,deco.image_url AS decoration_image_url
            FROM players p LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
            LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
            LEFT JOIN market_items deco ON deco.id=p.profile_decoration_item_id AND EXISTS(SELECT 1 FROM player_inventory di WHERE di.telegram_id=p.telegram_id AND di.item_id=deco.id) WHERE p.player_id=$1""", public_id, OWNER_TELEGRAM_ID)
        if not player:
            raise HTTPException(404, "Игрок не найден")
        target_telegram_id=await db.fetchval("SELECT telegram_id FROM players WHERE player_id=$1",public_id)
        task_title_rows=await db.fetch("SELECT title FROM player_task_titles WHERE telegram_id=$1 ORDER BY created_at,title",target_telegram_id)
        equipped_title_rows=await db.fetch("SELECT title FROM player_equipped_titles WHERE telegram_id=$1 ORDER BY position,created_at",target_telegram_id)
        tradable_rows=await db.fetch("""SELECT m.id,m.name,m.rarity,m.item_type,m.effect_value,m.image_url
            FROM player_inventory i JOIN market_items m ON m.id=i.item_id
            WHERE i.telegram_id=$1 AND m.tradable=TRUE
              AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
              AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
            ORDER BY i.acquired_at DESC""",target_telegram_id)
        totals = await db.fetchrow("""WITH all_games AS (
            SELECT bet::numeric AS bet, net::numeric AS net FROM slot_games WHERE telegram_id=(SELECT telegram_id FROM players WHERE player_id=$1)
            UNION ALL
            SELECT bet::numeric AS bet, net::numeric AS net FROM casino_games WHERE telegram_id=(SELECT telegram_id FROM players WHERE player_id=$1)
        )
        SELECT COUNT(*) AS games, COUNT(*) FILTER (WHERE net > 0) AS wins,
            COUNT(*) FILTER (WHERE net < 0) AS losses, COALESCE(SUM(bet),0) AS wagered,
            COALESCE(SUM(net),0) AS net, COALESCE(MAX(net),0) AS biggest_win FROM all_games""", public_id)
    games, wins = int(totals["games"]), int(totals["wins"])
    unlocked_public_titles=list(dict.fromkeys(str(row["title"]) for row in task_title_rows if row["title"]))
    if int(target_telegram_id) == int(OWNER_TELEGRAM_ID) and "Разработчик" not in unlocked_public_titles:
        unlocked_public_titles.insert(0,"Разработчик")
    if player["is_vip"] and "VIP" not in unlocked_public_titles:
        unlocked_public_titles.append("VIP")
    public_titles=[str(row["title"]) for row in equipped_title_rows if str(row["title"]) in unlocked_public_titles][:3]
    return {"can_trade":viewer_id != target_telegram_id,
        "player":{"id":int(player["player_id"]),"username":player["username"],
        "first_name":player["first_name"] or "Игрок","xp":int(player["xp"]),
        "level":int(player["level"]),"vip":bool(player["is_vip"]),
        "avatar":player["avatar"],"frame":player["profile_frame"],"nickname_color":player["nickname_color"],"nickname_font":player["profile_nickname_font"],"nickname_effect":player["profile_nickname_effect"],
        "decoration_value":player["decoration_value"] or "","decoration_image_url":player["decoration_image_url"] or "",
        "prefix":player["prefix_value"] or "","prefix_description":player["prefix_description"] or "",
        "task_titles":public_titles,"unlocked_titles":unlocked_public_titles,"created_at":player["created_at"].isoformat()},
        "tradable_items":[{"id":int(r["id"]),"name":r["name"],"rarity":r["rarity"],"type":r["item_type"],
            "effect_value":r["effect_value"],"image_url":r["image_url"]} for r in tradable_rows],
        "stats":{"games":games,"wins":wins,"losses":int(totals["losses"]),
        "win_rate":round(wins*100/games,1) if games else 0,
        "wagered":str(int(totals["wagered"])),"net":str(int(totals["net"])),
        "biggest_win":str(int(totals["biggest_win"]))}}

@app.post("/api/balance")
async def balance_snapshot(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        row = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1", telegram_id)
    if not row:
        raise HTTPException(404, "Профиль не найден")
    return {"balance": str(gold_to_int(row["gold"]))}


@app.post("/api/transactions")
async def transaction_history(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        rows = await db.fetch("SELECT kind,amount,balance_after,description,created_at FROM transactions WHERE telegram_id=$1 ORDER BY id DESC LIMIT 50", telegram_id)
    return {"transactions":[{"kind":r["kind"],"amount":gold_to_int(r["amount"]),"balance":str(gold_to_int(r["balance_after"])),"description":r["description"],"created_at":r["created_at"].isoformat()} for r in rows]}

@app.post("/api/leaderboard")
async def leaderboard(request: Request):
    body, telegram_id = await authenticated_user(request)
    record_type=str(body.get("record_type","gold"))
    columns={"gold":"r.gold_balance","level":"p.level"}
    if record_type not in columns: raise HTTPException(400,"Неизвестный тип рекорда")
    column=columns[record_type]
    async with pool.acquire() as db:
        await db.execute("""WITH game_totals AS (
            SELECT telegram_id,COUNT(*) AS games,COUNT(*) FILTER (WHERE net::numeric>0) AS wins,
                COALESCE(MAX(net::numeric),0) AS biggest_win
            FROM (SELECT telegram_id,net FROM slot_games UNION ALL SELECT telegram_id,net FROM casino_games) g
            GROUP BY telegram_id
        )
        INSERT INTO player_records(telegram_id,gold_balance,games_played,wins,biggest_win,updated_at)
        SELECT p.telegram_id,substring(p.gold from 2)::numeric,COALESCE(g.games,0),COALESCE(g.wins,0),COALESCE(g.biggest_win,0),NOW()
        FROM players p LEFT JOIN game_totals g ON g.telegram_id=p.telegram_id WHERE p.is_deleted=FALSE
        ON CONFLICT(telegram_id) DO UPDATE SET gold_balance=EXCLUDED.gold_balance,games_played=EXCLUDED.games_played,
            wins=EXCLUDED.wins,biggest_win=EXCLUDED.biggest_win,updated_at=NOW()""")
        rows=await db.fetch(f"""SELECT p.player_id,p.username,p.first_name,p.level,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,r.gold_balance,r.biggest_win,r.wins,r.games_played,
            CASE WHEN p.telegram_id::text=$1 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE((SELECT string_agg(et.title,' · ' ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),COALESCE(mi.effect_value,'')) END AS prefix_value,
            CASE WHEN p.telegram_id::text=$1 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' ELSE COALESCE(mi.description,'') END AS prefix_description
            FROM player_records r JOIN players p ON p.telegram_id=r.telegram_id
            LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
            LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
            WHERE p.is_deleted=FALSE ORDER BY {column} DESC,p.xp DESC LIMIT 10""",OWNER_TELEGRAM_ID)
        if record_type == "level":
            place=await db.fetchval("""SELECT COUNT(*)+1 FROM players p WHERE p.is_deleted=FALSE
                AND (p.level>(SELECT level FROM players WHERE telegram_id=$1)
                  OR (p.level=(SELECT level FROM players WHERE telegram_id=$1) AND p.xp>(SELECT xp FROM players WHERE telegram_id=$1)))""",telegram_id)
        else:
            place=await db.fetchval("""SELECT COUNT(*)+1 FROM player_records r JOIN players p ON p.telegram_id=r.telegram_id
                WHERE p.is_deleted=FALSE AND r.gold_balance>(SELECT gold_balance FROM player_records WHERE telegram_id=$1)""",telegram_id)
    labels={"gold":"GOLD на балансе","level":"Топ по уровню"}
    return {"record_type":record_type,"record_label":labels[record_type],"players":[
        {"id":r["player_id"],"username":r["username"],"first_name":r["first_name"],"level":r["level"],
         "prefix":r["prefix_value"] or "","prefix_description":r["prefix_description"] or "","nickname_color":r["nickname_color"] or "","nickname_font":r["profile_nickname_font"] or "default","nickname_effect":r["profile_nickname_effect"] or "",
         "gold":str(int(r["gold_balance"])),"value":str(int(r["gold_balance"]) if record_type=="gold" else int(r["level"]))} for r in rows],"place":int(place)}


@app.post("/api/progress")
async def progress_status(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        # Collect all-time, daily and weekly game counters in one aggregate query.
        stats = await db.fetchrow("""WITH game_rows AS (
                SELECT created_at, net::numeric AS net, bet::numeric AS bet
                FROM slot_games WHERE telegram_id=$1
                UNION ALL
                SELECT created_at, net::numeric AS net, bet::numeric AS bet
                FROM casino_games WHERE telegram_id=$1
            )
            SELECT
                COUNT(*)::bigint AS total_games,
                COUNT(*) FILTER (WHERE net>0)::bigint AS total_wins,
                COALESCE(SUM(bet),0)::numeric AS total_wagered,
                COUNT(*) FILTER (WHERE created_at >= (NOW() AT TIME ZONE 'UTC')::date)::bigint AS daily_games,
                COUNT(*) FILTER (WHERE net>0 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date)::bigint AS daily_wins,
                COALESCE(SUM(bet) FILTER (WHERE created_at >= (NOW() AT TIME ZONE 'UTC')::date),0)::numeric AS daily_wagered,
                COUNT(*) FILTER (WHERE created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC'))::bigint AS weekly_games,
                COUNT(*) FILTER (WHERE net>0 AND created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC'))::bigint AS weekly_wins,
                COALESCE(SUM(bet) FILTER (WHERE created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC')),0)::numeric AS weekly_wagered
            FROM game_rows""", telegram_id)
        player = await db.fetchrow("""SELECT gold,xp,level,
                (NOW() AT TIME ZONE 'UTC')::date AS today,
                date_trunc('week',NOW() AT TIME ZONE 'UTC')::date AS week_start,
                EXISTS(SELECT 1 FROM daily_claims d WHERE d.telegram_id=$1
                    AND d.claim_date=(NOW() AT TIME ZONE 'UTC')::date) AS daily_reward_claimed
            FROM players WHERE telegram_id=$1""", telegram_id)
        if not player:
            raise HTTPException(404, "Профиль не найден")
        claims = await db.fetch("SELECT reward_key,claim_date FROM progress_claims WHERE telegram_id=$1",telegram_id)
    today=player["today"]
    week_start=player["week_start"]
    claimed={(r["reward_key"],str(r["claim_date"])) for r in claims}
    metric_values={
        ("permanent","games"):int(stats["total_games"]),
        ("permanent","wins"):int(stats["total_wins"]),
        ("permanent","wagered"):int(stats["total_wagered"]),
        ("daily","games"):int(stats["daily_games"]),
        ("daily","wins"):int(stats["daily_wins"]),
        ("daily","wagered"):int(stats["daily_wagered"]),
        ("weekly","games"):int(stats["weekly_games"]),
        ("weekly","wins"):int(stats["weekly_wins"]),
        ("weekly","wagered"):int(stats["weekly_wagered"]),
        ("permanent","level"):int(player["level"]),
        ("daily","daily_reward"):1 if player["daily_reward_claimed"] else 0,
    }
    definitions = {
        "first_game":("permanent","Первый запуск","Сыграй первую игру","games",1,0,25,""),
        "games_10":("permanent","Игрок","Сыграй 10 игр","games",10,0,50,""),
        "wins_5":("permanent","Везунчик","Одержи 5 побед","wins",5,0,75,""),
        "wagered_10000":("permanent","Большая игра","Поставь суммарно 10 000 GOLD","wagered",10000,0,100,""),
        "level_5":("permanent","Опытный игрок","Достигни 5 уровня","level",5,0,100,""),
        "w_a_games_20":("weekly","Неделя в игре","Сыграй 20 игр за неделю","games",20,500,0,""),
        "w_a_wins_5":("weekly","Неделя побед","Одержи 5 побед за неделю","wins",5,700,0,""),
        "w_a_wager_5000":("weekly","Большой оборот","Поставь 5 000 GOLD за неделю","wagered",5000,900,0,""),
        "d_t_play_3":("daily","Три раунда","Сделай 3 ставки сегодня","games",3,150,0,""),
        "d_t_win_1":("daily","Поймай выигрыш","Получи хотя бы один выигрыш сегодня","wins",1,200,0,""),
        "d_t_wager_1000":("daily","Активный день","Поставь 1 000 GOLD сегодня","wagered",1000,250,0,""),
        "d_t_daily_reward":("daily","Забери подарок","Получи ежедневную награду","daily_reward",1,100,0,""),
        "w_t_play_10":("weekly","Игровая неделя","Сыграй 10 раз за неделю","games",10,350,0,""),
        "w_t_win_3":("weekly","Три победы","Одержи 3 победы за неделю","wins",3,450,0,""),
        "w_t_wager_3000":("weekly","Недельный оборот","Поставь 3 000 GOLD за неделю","wagered",3000,550,0,""),
        "p_t_play_50":("permanent","Постоянный игрок","Сыграй 50 игр за всё время","games",50,0,150,""),
        "p_t_win_25":("permanent","Серия побед","Одержи 25 побед за всё время","wins",25,0,200,""),
        "p_t_wager_50000":("permanent","Крупный игрок","Поставь 50 000 GOLD за всё время","wagered",50000,0,250,""),
        "p_t_games_100":("permanent","Сотня раундов","Сыграй 100 игр за всё время","games",100,2000,300,"Титул «Активный игрок»"),
        "p_t_wins_50":("permanent","Пятьдесят побед","Одержи 50 побед за всё время","wins",50,3000,400,"Титул «Везунчик»"),
        "p_t_wager_250000":("permanent","Большой оборот","Поставь суммарно 250 000 GOLD","wagered",250000,0,600,""),
        "p_t_level_25":("permanent","Ветеран казино","Достигни 25 уровня","level",25,5000,500,"Титул «Ветеран»"),
        "p_t_games_500":("permanent","Пятьсот игр","Сыграй 500 игр за всё время","games",500,0,750,""),
        "p_t_wager_1000000":("permanent","Миллионный оборот","Поставь суммарно 1 000 000 GOLD","wagered",1000000,0,1200,""),
        "p_t_wins_250":("permanent","Легендарная серия","Одержи 250 побед за всё время","wins",250,10000,1000,"Титул «Легенда»"),
        "p_t_level_50":("permanent","Элита TOKYONIX","Достигни 50 уровня","level",50,15000,1200,"Титул «Элита»"),
        "p_t_level_100":("permanent","Мастер TOKYONIX","Достигни 100 уровня","level",100,25000,1500,"Титул «Мастер TOKYONIX»"),
    }
    groups = {"daily_tasks":[],"weekly_tasks":[],"permanent_tasks":[]}
    scope_dates = {"daily":str(today),"weekly":str(week_start),"permanent":"2000-01-01"}
    for key,(scope,title,description,metric,target,reward_gold,reward_xp,special_reward) in definitions.items():
        value = metric_values[(scope,metric)]
        date_key = scope_dates[scope]
        legacy_key = {"d_t_play_3":"play_3","d_t_win_1":"win_1","d_t_wager_1000":"wager_1000","d_t_daily_reward":"daily_reward"}.get(key)
        was_claimed = (key,date_key) in claimed or bool(legacy_key and (legacy_key,date_key) in claimed)
        item = {"id":key,"title":title,"description":description,"progress":min(value,target),"target":target,
            "reward_gold":reward_gold,"reward_xp":reward_xp,"special_reward":special_reward,
            "completed":value>=target,"claimed":was_claimed}
        groups[scope+"_tasks"].append(item)
    return {**groups,"date":str(today),"week_start":str(week_start)}


@app.post("/api/progress/claim")
async def claim_progress_reward(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    reward_key = str(body.get("id", ""))
    definitions = {
        "first_game":("permanent","games",1,0,25,""),"games_10":("permanent","games",10,0,50,""),
        "wins_5":("permanent","wins",5,0,75,""),"wagered_10000":("permanent","wagered",10000,0,100,""),
        "level_5":("permanent","level",5,0,100,""),
        "w_a_games_20":("weekly","games",20,500,0,""),"w_a_wins_5":("weekly","wins",5,700,0,""),"w_a_wager_5000":("weekly","wagered",5000,900,0,""),
        "d_t_play_3":("daily","games",3,150,0,""),"d_t_win_1":("daily","wins",1,200,0,""),"d_t_wager_1000":("daily","wagered",1000,250,0,""),"d_t_daily_reward":("daily","daily_reward",1,100,0,""),
        "w_t_play_10":("weekly","games",10,350,0,""),"w_t_win_3":("weekly","wins",3,450,0,""),"w_t_wager_3000":("weekly","wagered",3000,550,0,""),
        "p_t_play_50":("permanent","games",50,0,150,""),"p_t_win_25":("permanent","wins",25,0,200,""),"p_t_wager_50000":("permanent","wagered",50000,0,250,""),
        "p_t_games_100":("permanent","games",100,2000,300,"Титул «Активный игрок»"),
        "p_t_wins_50":("permanent","wins",50,3000,400,"Титул «Везунчик»"),
        "p_t_wager_250000":("permanent","wagered",250000,0,600,""),
        "p_t_level_25":("permanent","level",25,5000,500,"Титул «Ветеран»"),
        "p_t_games_500":("permanent","games",500,0,750,""),
        "p_t_wager_1000000":("permanent","wagered",1000000,0,1200,""),
        "p_t_wins_250":("permanent","wins",250,10000,1000,"Титул «Легенда»"),
        "p_t_level_50":("permanent","level",50,15000,1200,"Титул «Элита»"),
        "p_t_level_100":("permanent","level",100,25000,1500,"Титул «Мастер TOKYONIX»"),
    }
    if reward_key not in definitions:
        raise HTTPException(400, "Неизвестная награда")
    scope,metric,target,reward_gold,reward_xp,special_reward = definitions[reward_key]
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow("SELECT gold,xp,level FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
            if not player:
                raise HTTPException(404,"Профиль не найден")
            today = await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
            week_start = await db.fetchval("SELECT date_trunc('week',NOW() AT TIME ZONE 'UTC')::date")
            claim_date = today if scope=="daily" else week_start if scope=="weekly" else await db.fetchval("SELECT DATE '2000-01-01'")
            legacy_key = {"d_t_play_3":"play_3","d_t_win_1":"win_1","d_t_wager_1000":"wager_1000","d_t_daily_reward":"daily_reward"}.get(reward_key)
            already = await db.fetchval("SELECT EXISTS(SELECT 1 FROM progress_claims WHERE telegram_id=$1 AND (reward_key=$2 OR reward_key=$4) AND claim_date=$3)",telegram_id,reward_key,claim_date,legacy_key or reward_key)
            if already:
                raise HTTPException(409,"Эта награда уже получена")
            if metric=="level":
                value = int(player["level"])
            elif metric=="daily_reward":
                value = int(await db.fetchval("SELECT EXISTS(SELECT 1 FROM daily_claims WHERE telegram_id=$1 AND claim_date=$2)",telegram_id,today))
            elif scope=="permanent":
                sql = {"games":"SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1)","wins":"SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND net::numeric>0)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND net::numeric>0)","wagered":"SELECT (SELECT COALESCE(SUM(bet::numeric),0) FROM slot_games WHERE telegram_id=$1)+(SELECT COALESCE(SUM(bet::numeric),0) FROM casino_games WHERE telegram_id=$1)"}[metric]
                value = int(await db.fetchval(sql,telegram_id))
            else:
                period_end = claim_date + timedelta(days=1 if scope=="daily" else 7)
                if metric=="games":
                    sql = "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date)"
                elif metric=="wins":
                    sql = "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND net::numeric>0 AND created_at >= $2::date AND created_at < $3::date)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND net::numeric>0 AND created_at >= $2::date AND created_at < $3::date)"
                else:
                    sql = "SELECT (SELECT COALESCE(SUM(bet::numeric),0) FROM slot_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date)+(SELECT COALESCE(SUM(bet::numeric),0) FROM casino_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date)"
                value = int(await db.fetchval(sql,telegram_id,claim_date,period_end))
            if value < target:
                raise HTTPException(400,"Задание ещё не выполнено")
            progress = await apply_xp_progress(db,telegram_id,player,gold_to_int(player["gold"]),reward_xp)
            balance = progress["balance"] + reward_gold
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(balance),telegram_id)
            await db.execute("INSERT INTO progress_claims (telegram_id,reward_key,claim_date,amount,reward_xp,special_reward) VALUES ($1,$2,$3,$4,$5,$6)",
                telegram_id,reward_key,claim_date,str(reward_gold),reward_xp,special_reward)
            if special_reward:
                await db.execute("INSERT INTO player_task_titles(telegram_id,reward_key,title) VALUES($1,$2,$3) ON CONFLICT(telegram_id,reward_key) DO NOTHING",
                    telegram_id,reward_key,special_reward)
            if reward_gold:
                await db.execute("""INSERT INTO transactions (telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES ($1,'reward',$2,$3,$4,$5)""",telegram_id,str(reward_gold),"G"+str(balance),"Награда за задание: "+reward_key,"progress:"+str(telegram_id)+":"+reward_key+":"+str(claim_date))
    return {"claimed":True,"amount":reward_gold,"xp":reward_xp,"level":progress["level"],"level_rewards":progress["level_rewards"],
        "special_reward":special_reward,"balance":str(balance),"message":"Награда за задание получена!"}


# ------------------------- OWNER ADMIN PANEL -------------------------
@app.post("/api/admin/check")
async def admin_check(request: Request):
    _, admin_id = await require_admin(request)
    return {"authorized": True, "admin_id": admin_id, "owner": str(admin_id) == OWNER_TELEGRAM_ID}


@app.post("/api/admin/overview")
async def admin_overview(request: Request):
    _, admin_id = await require_owner(request)
    async with pool.acquire() as db:
        players = await db.fetchrow("""SELECT COUNT(*) AS total,
            COUNT(*) FILTER (WHERE last_seen > NOW() - INTERVAL '15 minutes') AS active,
            COALESCE(SUM(substring(gold from 2)::numeric),0) AS gold FROM players""")
        slot = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(payout::numeric),0) AS payouts FROM slot_games")
        casino = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(payout::numeric),0) AS payouts FROM casino_games")
    return {"players": int(players["total"]), "active": int(players["active"]),
        "gold": str(int(players["gold"])), "games": int(slot["games"])+int(casino["games"]),
        "wagered": str(int(slot["wagered"])+int(casino["wagered"])),
        "payouts": str(int(slot["payouts"])+int(casino["payouts"]))}


@app.post("/api/admin/players")
async def admin_players(request: Request):
    body, admin_id = await require_admin(request)
    query = str(body.get("query","")).strip()[:100]
    if query.startswith("@"):
        query = query[1:].strip()
    try:
        offset=max(0,min(int(body.get("offset",0)),1000000))
    except (TypeError,ValueError):
        offset=0
    limit=50
    async with pool.acquire() as db:
        if query:
            rows = await db.fetch("""SELECT telegram_id,player_id,username,first_name,gold,xp,level,is_banned,is_vip,warning_count,ban_reason,ban_until,created_at,last_seen,
                (players.is_admin OR EXISTS(SELECT 1 FROM admin_users au WHERE au.telegram_id=players.telegram_id)) AS is_admin
                FROM players WHERE telegram_id::text ILIKE $1 OR player_id::text ILIKE $1 OR COALESCE(username,'') ILIKE $1 OR COALESCE(first_name,'') ILIKE $1
                ORDER BY last_seen DESC LIMIT $2 OFFSET $3""", "%"+query+"%", limit+1, offset)
        else:
            rows = await db.fetch("""SELECT telegram_id,player_id,username,first_name,gold,xp,level,is_banned,is_vip,warning_count,ban_reason,ban_until,created_at,last_seen,
                (players.is_admin OR EXISTS(SELECT 1 FROM admin_users au WHERE au.telegram_id=players.telegram_id)) AS is_admin
                FROM players ORDER BY last_seen DESC LIMIT $1 OFFSET $2""", limit+1, offset)
    has_more=len(rows)>limit
    rows=rows[:limit]
    is_owner = str(admin_id) == OWNER_TELEGRAM_ID
    result_players=[]
    for r in rows:
        player_data={"id":r["telegram_id"],"player_id":r["player_id"],"username":r["username"],"first_name":r["first_name"],
            "banned":bool(r["is_banned"]),"warning_count":int(r["warning_count"]),"is_admin":bool(r["is_admin"])}
        if is_owner:
            player_data.update({"gold":str(gold_to_int(r["gold"])),"xp":r["xp"],"level":r["level"],"vip":r["is_vip"],
                "ban_reason":r["ban_reason"],"ban_until":r["ban_until"].isoformat() if r["ban_until"] else None,
                "created_at":r["created_at"].isoformat(),"last_seen":r["last_seen"].isoformat()})
        result_players.append(player_data)
    return {"players":result_players,"has_more":has_more,"next_offset":offset+len(rows)}


@app.post("/api/admin/player/update")
async def admin_update_player(request: Request):
    body, admin_id = await require_owner(request)
    try: target_id = int(body.get("target_id",0))
    except (TypeError,ValueError): raise HTTPException(400,"Некорректный Telegram ID")
    if target_id <= 0:
        raise HTTPException(400,"Некорректный Telegram ID")
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow("SELECT gold,xp,level,is_banned,is_vip FROM players WHERE telegram_id=$1 FOR UPDATE",target_id)
            if not player: raise HTTPException(404,"Игрок не найден")
            new_gold = gold_to_int(player["gold"])
            if "gold" in body:
                try: new_gold=int(str(body["gold"]).strip())
                except (TypeError,ValueError): raise HTTPException(400,"Баланс должен быть целым числом")
                if new_gold < 0: raise HTTPException(400,"Баланс не может быть отрицательным")
            try:
                xp = int(body.get("xp",player["xp"]))
                level = int(body.get("level",player["level"]))
            except (TypeError,ValueError): raise HTTPException(400,"XP и уровень должны быть числами")
            if xp < 0 or level < 1 or level > MAX_PLAYER_LEVEL: raise HTTPException(400,"Уровень должен быть от 1 до 250, XP не могут быть отрицательными")
            banned = bool(body.get("banned",player["is_banned"]))
            vip = bool(body.get("vip",player["is_vip"]))
            ban_reason=str(body.get("ban_reason","")).strip()[:500]
            try: ban_hours=int(body.get("ban_hours",0))
            except (TypeError,ValueError): raise HTTPException(400,"Срок блокировки должен быть числом")
            try: warning_count=int(body.get("warning_count",0))
            except (TypeError,ValueError): raise HTTPException(400,"Количество предупреждений должно быть числом")
            if ban_hours<0 or warning_count<0: raise HTTPException(400,"Значения не могут быть отрицательными")
            ban_until=(datetime.now(timezone.utc)+timedelta(hours=ban_hours)) if banned and ban_hours>0 else None
            if target_id == admin_id and banned:
                raise HTTPException(400,"Владелец не может заблокировать собственный аккаунт")
            await db.execute("UPDATE players SET gold=$1,xp=$2,level=$3,is_banned=$4,is_vip=$5,ban_reason=$6,ban_until=$7,warning_count=$8 WHERE telegram_id=$9",
                "G"+str(new_gold),xp,level,banned,vip,ban_reason if banned else "",ban_until,warning_count,target_id)
            diff=new_gold-gold_to_int(player["gold"])
            if diff:
                await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES($1,'admin',$2,$3,$4,$5)""",target_id,str(diff),"G"+str(new_gold),
                    "Изменение баланса администратором","admin:"+str(admin_id)+":"+str(target_id)+":"+secrets.token_hex(8))
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,$2,$3,$4::jsonb)",
                admin_id,"player_update",target_id,json.dumps({"gold":str(new_gold),"xp":xp,"level":level,"banned":banned,"vip":vip}))
    async with pool.acquire() as db:
        updated = await db.fetchrow("SELECT telegram_id,username,first_name,gold,xp,level,is_banned,is_vip FROM players WHERE telegram_id=$1", target_id)
    return {"success":True,"player":{"id":updated["telegram_id"],"username":updated["username"],"first_name":updated["first_name"],"gold":str(gold_to_int(updated["gold"])),"xp":updated["xp"],"level":updated["level"],"banned":updated["is_banned"],"vip":updated["is_vip"]}}




@app.post("/api/admin/player/inventory")
async def admin_player_inventory(request: Request):
    body, admin_id = await require_owner(request)
    try:
        target_id = int(body.get("target_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный Telegram ID")
    if target_id <= 0:
        raise HTTPException(400, "Некорректный Telegram ID")
    async with pool.acquire() as db:
        player = await db.fetchrow("SELECT telegram_id,player_id,username,first_name FROM players WHERE telegram_id=$1", target_id)
        if not player:
            raise HTTPException(404, "Игрок не найден")
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.effect_value,m.image_url,
            i.acquired_at,
            CASE WHEN m.item_type='prefix' THEN p.profile_prefix_item_id=m.id
                 WHEN m.item_type='decoration' THEN p.profile_decoration_item_id=m.id
                 WHEN m.item_type='avatar' THEN p.avatar=m.image_url OR p.avatar=m.effect_value
                 WHEN m.item_type='frame' THEN p.profile_frame=m.effect_value
                 WHEN m.item_type='nickname_color' THEN p.nickname_color=m.effect_value
                 WHEN m.item_type='nickname_font' THEN p.profile_nickname_font=m.effect_value
                 WHEN m.item_type='nickname_effect' THEN p.profile_nickname_effect=m.effect_value
                 ELSE FALSE END AS equipped
            FROM player_inventory i JOIN market_items m ON m.id=i.item_id
            JOIN players p ON p.telegram_id=i.telegram_id
            WHERE i.telegram_id=$1 ORDER BY i.acquired_at DESC""", target_id)
    return {"player":{"id":player["telegram_id"],"player_id":player["player_id"],"name":player["first_name"] or player["username"] or "Игрок"},
        "items":[{"id":r["id"],"name":r["name"],"description":r["description"],"rarity":r["rarity"],"type":r["item_type"],
            "effect_value":r["effect_value"],"image_url":r["image_url"],"equipped":bool(r["equipped"]),"acquired_at":r["acquired_at"].isoformat()} for r in rows]}


@app.post("/api/admin/player/inventory/manage")
async def admin_manage_player_inventory(request: Request):
    body, admin_id = await require_owner(request)
    try:
        target_id=int(body.get("target_id",0))
        item_id=int(body.get("item_id",0) or 0)
    except (TypeError,ValueError):
        raise HTTPException(400,"Некорректный ID игрока или предмета")
    action=str(body.get("action","")).strip().lower()
    if target_id<=0 or action not in {"remove","clear"}:
        raise HTTPException(400,"Некорректное действие")
    if action=="clear" and body.get("confirmation")!="ОЧИСТИТЬ ИНВЕНТАРЬ "+str(target_id):
        raise HTTPException(400,"Не подтверждено полное удаление инвентаря")
    if target_id==int(OWNER_TELEGRAM_ID):
        raise HTTPException(403,"Нельзя изменять инвентарь владельца проекта")
    async with pool.acquire() as db:
        async with db.transaction():
            player=await db.fetchrow("SELECT telegram_id FROM players WHERE telegram_id=$1 FOR UPDATE",target_id)
            if not player:
                raise HTTPException(404,"Игрок не найден")
            busy=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE seller_id=$1 AND status='active')
                OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (from_user=$1 OR to_user=$1))""",target_id)
            if busy:
                raise HTTPException(409,"Сначала заверши или отмени активные аукционы и обмены игрока.")
            if action=="clear":
                count=await db.fetchval("SELECT COUNT(*) FROM player_inventory WHERE telegram_id=$1",target_id)
                await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1",target_id)
                await db.execute("""UPDATE players SET avatar='',profile_frame='',nickname_color='',profile_prefix_item_id=NULL,
                    profile_nickname_font='default',profile_nickname_effect='',profile_decoration_item_id=NULL WHERE telegram_id=$1""",target_id)
                details={"action":"clear","items_removed":int(count)}
            else:
                if item_id<=0:
                    raise HTTPException(400,"Не выбран предмет")
                item=await db.fetchrow("""SELECT m.id,m.item_type,m.effect_value,m.image_url FROM player_inventory i
                    JOIN market_items m ON m.id=i.item_id WHERE i.telegram_id=$1 AND i.item_id=$2 FOR UPDATE""",target_id,item_id)
                if not item:
                    raise HTTPException(404,"Предмет не найден в инвентаре игрока")
                kind=item["item_type"]
                if kind=="prefix":
                    await db.execute("UPDATE players SET profile_prefix_item_id=NULL WHERE telegram_id=$1 AND profile_prefix_item_id=$2",target_id,item_id)
                elif kind=="decoration":
                    await db.execute("UPDATE players SET profile_decoration_item_id=NULL WHERE telegram_id=$1 AND profile_decoration_item_id=$2",target_id,item_id)
                elif kind=="avatar":
                    await db.execute("UPDATE players SET avatar='' WHERE telegram_id=$1 AND (avatar=$2 OR avatar=$3)",target_id,item["image_url"],item["effect_value"])
                elif kind=="frame":
                    await db.execute("UPDATE players SET profile_frame='' WHERE telegram_id=$1 AND profile_frame=$2",target_id,item["effect_value"])
                elif kind=="nickname_color":
                    await db.execute("UPDATE players SET nickname_color=CASE WHEN nickname_color=$2 THEN '' ELSE nickname_color END,profile_nickname_effect=CASE WHEN profile_nickname_effect=$2 THEN '' ELSE profile_nickname_effect END WHERE telegram_id=$1",target_id,item["effect_value"])
                elif kind=="nickname_font":
                    await db.execute("UPDATE players SET profile_nickname_font='default' WHERE telegram_id=$1 AND profile_nickname_font=$2",target_id,item["effect_value"])
                elif kind=="nickname_effect":
                    await db.execute("UPDATE players SET profile_nickname_effect='' WHERE telegram_id=$1 AND profile_nickname_effect=$2",target_id,item["effect_value"])
                await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2",target_id,item_id)
                details={"action":"remove","item_id":item_id,"item_type":kind}
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'inventory_manage',$2,$3::jsonb)",admin_id,target_id,json.dumps(details))
    return {"success":True,"removed":details.get("items_removed",1),"message":"Инвентарь полностью очищен." if action=="clear" else "Предмет удалён из инвентаря."}


@app.post("/api/admin/player/admin-role")
async def admin_player_admin_role(request: Request):
    body, owner_id = await require_owner(request)
    try:
        target_id = int(body.get("target_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный Telegram ID")
    enabled = bool(body.get("enabled", False))
    if target_id <= 0 or target_id == owner_id:
        raise HTTPException(400, "Нельзя менять права владельца")
    async with pool.acquire() as db:
        exists = await db.fetchval("SELECT EXISTS(SELECT 1 FROM players WHERE telegram_id=$1)", target_id)
        if not exists:
            raise HTTPException(404, "Игрок не найден")
        async with db.transaction():
            if enabled:
                await db.execute("INSERT INTO admin_users(telegram_id,granted_by) VALUES($1,$2) ON CONFLICT(telegram_id) DO NOTHING", target_id, owner_id)
                await db.execute("UPDATE players SET is_admin=TRUE WHERE telegram_id=$1",target_id)
                admin_prefix_id=await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1")
                if admin_prefix_id:
                    await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING",target_id,admin_prefix_id)
                    await db.execute("UPDATE players SET profile_prefix_item_id=$1 WHERE telegram_id=$2",admin_prefix_id,target_id)
            else:
                await db.execute("DELETE FROM admin_users WHERE telegram_id=$1", target_id)
                await db.execute("UPDATE players SET is_admin=FALSE WHERE telegram_id=$1",target_id)
                admin_prefix_id=await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1")
                if admin_prefix_id:
                    await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2",target_id,admin_prefix_id)
                    await db.execute("""UPDATE players SET profile_prefix_item_id=(SELECT i.item_id FROM player_inventory i JOIN market_items m ON m.id=i.item_id WHERE i.telegram_id=$1 AND m.item_type='prefix' ORDER BY i.acquired_at DESC LIMIT 1) WHERE telegram_id=$1 AND profile_prefix_item_id=$2""",target_id,admin_prefix_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,$2,$3,$4::jsonb)",
                owner_id, "admin_role_change", target_id, json.dumps({"enabled":enabled}))
    return {"success":True,"enabled":enabled}


@app.post("/api/admin/player/warning")
async def admin_player_warning(request: Request):
    body, admin_id=await require_admin(request)
    try: target_id=int(body.get("target_id",0))
    except (TypeError,ValueError): raise HTTPException(400,"Некорректный Telegram ID")
    if target_id<=0 or target_id==admin_id: raise HTTPException(400,"Нельзя выдать предупреждение этому аккаунту")
    async with pool.acquire() as db:
        is_target_admin = bool(await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)",target_id)) or (bool(ADMIN_TELEGRAM_ID) and str(target_id)==ADMIN_TELEGRAM_ID)
        if target_id == int(OWNER_TELEGRAM_ID) or (is_target_admin and admin_id != int(OWNER_TELEGRAM_ID)):
            raise HTTPException(403,"Нельзя выдать предупреждение владельцу или администратору")
        if target_id == admin_id:
            raise HTTPException(400,"Нельзя выдать предупреждение самому себе")
        async with db.transaction():
            player=await db.fetchrow("SELECT warning_count FROM players WHERE telegram_id=$1 FOR UPDATE",target_id)
            if not player: raise HTTPException(404,"Игрок не найден")
            count=int(player["warning_count"])+1
            blocked=count>=3
            await db.execute("""UPDATE players SET warning_count=$1,
                is_banned=CASE WHEN $2 THEN TRUE ELSE is_banned END,
                ban_reason=CASE WHEN $2 THEN 'Автоматическая блокировка: получено 3 предупреждения' ELSE ban_reason END,
                ban_until=CASE WHEN $2 THEN NULL ELSE ban_until END WHERE telegram_id=$3""",count,blocked,target_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'player_warning',$2,$3::jsonb)",admin_id,target_id,json.dumps({"warning_count":count,"blocked":blocked}))
    return {"warning_count":count,"blocked":blocked,"message":"Игрок заблокирован: получено 3 предупреждения." if blocked else "Предупреждение выдано."}





@app.post("/api/admin/player/moderation-ban")
async def admin_player_moderation_ban(request: Request):
    body, admin_id = await require_admin(request)
    try:
        target_id = int(body.get("target_id", 0))
        hours = int(body.get("hours", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный игрок или срок блокировки")
    reason = str(body.get("reason", "")).strip()[:500] or "Нарушение правил чата"
    if target_id <= 0 or target_id == admin_id or target_id == int(OWNER_TELEGRAM_ID):
        raise HTTPException(400, "Нельзя заблокировать этот аккаунт")
    if hours < 0 or hours > 87600:
        raise HTTPException(400, "Срок должен быть от 0 до 87600 часов")
    async with pool.acquire() as db:
        target_admin = bool(await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)", target_id)) or (bool(ADMIN_TELEGRAM_ID) and str(target_id)==ADMIN_TELEGRAM_ID)
        if target_admin and admin_id != int(OWNER_TELEGRAM_ID):
            raise HTTPException(403, "Администратор не может блокировать другого администратора")
        exists = await db.fetchval("SELECT EXISTS(SELECT 1 FROM players WHERE telegram_id=$1)", target_id)
        if not exists:
            raise HTTPException(404, "Игрок не найден")
        until = datetime.now(timezone.utc) + timedelta(hours=hours) if hours else None
        await db.execute("UPDATE players SET is_banned=TRUE,ban_reason=$1,ban_until=$2 WHERE telegram_id=$3", reason, until, target_id)
        await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'player_ban',$2,$3::jsonb)", admin_id, target_id, json.dumps({"reason":reason,"hours":hours}))
    return {"success":True,"message":"Игрок заблокирован."}


@app.post("/api/admin/player/mute")
async def admin_player_mute(request: Request):
    body, admin_id = await require_admin(request)
    try:
        target_id = int(body.get("target_id", 0))
        minutes = int(body.get("minutes", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный игрок или срок мута")
    action = str(body.get("action", "mute")).lower()
    if target_id <= 0 or target_id == admin_id or target_id == int(OWNER_TELEGRAM_ID):
        raise HTTPException(400, "Нельзя изменить мут этого аккаунта")
    async with pool.acquire() as db:
        exists = await db.fetchval("SELECT EXISTS(SELECT 1 FROM players WHERE telegram_id=$1)", target_id)
        if not exists:
            raise HTTPException(404, "Игрок не найден")
        if action == "unmute":
            await db.execute("DELETE FROM chat_mutes WHERE telegram_id=$1", target_id)
            details = {"action":"unmute"}
            message = "Мут снят."
        else:
            if minutes < 1 or minutes > 43200:
                raise HTTPException(400, "Срок мута должен быть от 1 минуты до 30 дней")
            reason = str(body.get("reason", "")).strip()[:300] or "Нарушение правил чата"
            until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
            await db.execute("""INSERT INTO chat_mutes(telegram_id,muted_by,reason,muted_until)
                VALUES($1,$2,$3,$4) ON CONFLICT(telegram_id) DO UPDATE SET
                muted_by=EXCLUDED.muted_by,reason=EXCLUDED.reason,muted_until=EXCLUDED.muted_until,updated_at=NOW()""",
                target_id,admin_id,reason,until)
            details = {"action":"mute","minutes":minutes,"reason":reason}
            message = "Мут выдан на "+str(minutes)+" мин."
        await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'chat_mute',$2,$3::jsonb)",admin_id,target_id,json.dumps(details))
    return {"success":True,"message":message}


@app.post("/api/admin/player/transactions")
async def admin_player_transactions(request: Request):
    body, _ = await require_owner(request)
    try:
        target_id = int(body.get("target_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный Telegram ID")
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT kind,amount,balance_after,description,created_at
            FROM transactions WHERE telegram_id=$1 ORDER BY id DESC LIMIT 50""", target_id)
    return {"transactions":[{"kind":r["kind"],"amount":str(gold_to_int(r["amount"])),
        "balance":str(gold_to_int(r["balance_after"])),"description":r["description"],
        "created_at":r["created_at"].isoformat()} for r in rows]}


@app.post("/api/admin/settings")
async def admin_settings(request: Request):
    body, admin_id = await require_owner(request)
    if body.get("save"):
        allowed={"daily_reward":(0,10**18),"min_bet":(1,10**18),"max_bet":(1,10**18),"stars_rate":(1,10**12)}
        values=body.get("values",{})
        async with pool.acquire() as db:
            async with db.transaction():
                current={}
                for key,(low,high) in allowed.items():
                    if key not in values: continue
                    try: value=int(values[key])
                    except (TypeError,ValueError): raise HTTPException(400,"Параметр должен быть целым числом")
                    if value<low or value>high: raise HTTPException(400,"Значение вне допустимого диапазона")
                    current[key]=value
                    await db.execute("""INSERT INTO runtime_settings(key,value) VALUES($1,$2)
                        ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",key,str(value))
                minv=int(await runtime_setting("min_bet","10")); maxv=int(await runtime_setting("max_bet","1000000000"))
                if minv>maxv: raise HTTPException(400,"Минимальная ставка не может быть выше максимальной")
                await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'settings_update',$2::jsonb)",admin_id,json.dumps(current))
    async with pool.acquire() as db:
        rows=await db.fetch("SELECT key,value FROM runtime_settings")
    return {"settings":{r["key"]:r["value"] for r in rows}}


@app.post("/api/admin/app-lock")
async def admin_app_lock(request: Request):
    body, admin_id = await require_owner(request)
    if body.get("save"):
        enabled = bool(body.get("enabled"))
        async with pool.acquire() as db:
            await db.execute("""INSERT INTO runtime_settings(key,value) VALUES('app_locked',$1)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""", "true" if enabled else "false")
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'app_lock_toggle',$2::jsonb)", admin_id, json.dumps({"enabled": enabled}))
    enabled = (await runtime_setting("app_locked", "false")).lower() == "true"
    return {"enabled": enabled}


@app.post("/api/admin/games")
async def admin_games(request: Request):
    body, admin_id = await require_owner(request)
    keys={"slots":"game_slots_enabled","roulette":"game_roulette_enabled","blackjack":"game_blackjack_enabled","dice":"game_dice_enabled","coin":"game_coin_enabled","crash":"game_crash_enabled"}
    if body.get("save"):
        game=str(body.get("game",""))
        enabled=bool(body.get("enabled"))
        if game not in keys: raise HTTPException(400,"Неизвестная игра")
        async with pool.acquire() as db:
            await db.execute("""INSERT INTO runtime_settings(key,value) VALUES($1,$2)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",keys[game],"true" if enabled else "false")
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'game_toggle',$2::jsonb)",admin_id,json.dumps({"game":game,"enabled":enabled}))
    settings={k:(await runtime_setting(v,"true")).lower()=="true" for k,v in keys.items()}
    return {"games":settings}





# knife_weight is stored in basis points: 100 = 1.00%; total knife chance is always below 2%.
CASE_DEFINITIONS = {
    "starter": {"name":"Nebula","legacy_name":"Первый шаг","art_key":"nebula","price":2500,"knife_weight":80,"odds":{"Rare":5257,"Epic":2976,"Legendary":1488,"Arcane":198,"Nameless":1},"enabled":True},
    "premium": {"name":"Anubis","legacy_name":"Премиум","art_key":"anubis","price":12000,"knife_weight":120,"odds":{"Rare":5235,"Epic":2964,"Legendary":1482,"Arcane":198,"Nameless":1},"enabled":True},
    "elite": {"name":"Golden","legacy_name":"Элитный","art_key":"golden","price":50000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "abyss": {"name":"Abyss","art_key":"abyss","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "frost": {"name":"Frost","art_key":"frost","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "phantom": {"name":"Phantom","art_key":"phantom","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "blaze": {"name":"Blaze","art_key":"blaze","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "blood": {"name":"Blood","art_key":"blood","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "blizzard": {"name":"Blizzard","art_key":"blizzard","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "relic": {"name":"Relic","art_key":"relic","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "apex": {"name":"Apex","art_key":"apex","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "ronin": {"name":"Ronin","art_key":"ronin","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "pharaoh": {"name":"Pharaoh","art_key":"pharaoh","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "cosmic": {"name":"Cosmic","art_key":"cosmic","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "carbon": {"name":"Carbon","art_key":"carbon","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "shadow": {"name":"Shadow","art_key":"shadow","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "leviathan": {"name":"Leviathan","art_key":"leviathan","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "cyber": {"name":"Cyber","art_key":"cyber","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "reactor": {"name":"Reactor","art_key":"reactor","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "venom": {"name":"Venom","art_key":"venom","price":0,"knife_weight":0,"odds":{},"enabled":False},
}
CASE_DISPLAY_ORDER = ("abyss", "frost", "phantom", "blaze", "starter", "blood", "blizzard", "relic", "apex", "ronin", "pharaoh", "cosmic", "carbon", "premium", "shadow", "leviathan", "cyber", "reactor", "venom", "elite")
CASE_RARITIES = ("Rare", "Epic", "Legendary", "Arcane", "Nameless")
CASE_ITEM_TYPES = ("weapon_skin", "knife_skin", "glove_skin", "charm", "sticker")
CASE_RARITY_FACTORS = {
    "rare": 1000, "uncommon": 1500, "common": 2000, "epic": 500,
    "legendary": 200, "arcane": 50, "nameless": 5,
    "редкий": 1000, "необычный": 1500, "обычный": 2000,
    "эпический": 500, "легендарный": 200, "тайный": 50,
    "тайная": 50, "тайное": 50, "безымянный": 5,
    "безымянная": 5, "безымянное": 5,
}


def case_item_weight(item):
    rarity_key = str(item["rarity"] or "").casefold()
    return max(1, int(item["drop_weight"] or 1)) * CASE_RARITY_FACTORS.get(rarity_key, 100)


async def load_case_definitions(db):
    row = await db.fetchrow("SELECT value FROM runtime_settings WHERE key='case_definitions_v1'")
    if not row:
        defaults = json.loads(json.dumps(CASE_DEFINITIONS))
        await db.execute("INSERT INTO runtime_settings(key,value) VALUES('case_definitions_v1',$1) ON CONFLICT(key) DO NOTHING",
                         json.dumps(defaults, ensure_ascii=False))
        stored = {}
    else:
        try:
            stored = json.loads(row["value"])
            if not isinstance(stored, dict):
                raise ValueError("invalid case settings")
        except (TypeError, ValueError):
            stored = {}
    merged = json.loads(json.dumps(CASE_DEFINITIONS))
    for case_id, value in stored.items():
        if isinstance(value, dict):
            if case_id in merged:
                merged[case_id].update(value)
    return merged


@app.post("/api/cases")
async def cases_list(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    is_next_engine = str(body.get("engine", "")) == "next"
    async with pool.acquire() as db:
        definitions = await load_case_definitions(db)
        if is_next_engine:
            definitions = {key: definitions[key] for key in CASE_DISPLAY_ORDER if key in definitions}
        else:
            definitions = {key: definitions[key] for key in ("starter", "premium", "elite") if key in definitions}
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.image_url,
                m.game_model,m.skin_name,COALESCE(a.case_id,m.case_id) AS case_id,m.drop_weight
            FROM market_items m
            LEFT JOIN case_item_assignments a ON a.item_id=m.id
            WHERE m.enabled=TRUE AND COALESCE(a.case_id,m.case_id)=ANY($1::text[])
              AND m.item_type=ANY($2::text[]) AND m.image_url<>''
            ORDER BY COALESCE(a.case_id,m.case_id),m.id""",
            list(definitions.keys()), list(CASE_ITEM_TYPES))
        case_contents = {key: [] for key in definitions}
        for r in rows:
            case_contents[r["case_id"]].append({"id":int(r["id"]),"name":r["name"],"skin_name":r["skin_name"],
                "game_model":r["game_model"],"description":r["description"],"rarity":r["rarity"],
                "type":r["item_type"],"image_url":r["image_url"],"drop_weight":int(r["drop_weight"] or 1)})
        for case_id, contents in case_contents.items():
            knife_items = [item for item in contents if item["type"] == "knife_skin"]
            knife_total_weight = sum(case_item_weight(item) for item in knife_items)
            knife_budget = int(definitions[case_id].get("knife_weight", 0)) / 100
            for item in knife_items:
                item["drop_chance"] = round(knife_budget * case_item_weight(item) / knife_total_weight, 4) if knife_total_weight else 0
        recent = await db.fetch("""SELECT c.case_id,c.result_json,c.created_at
            FROM case_openings c
            WHERE c.telegram_id=$1
              AND COALESCE(c.result_json->'item'->>'name','') NOT IN
                ('Золотая корона','Джекпот','Аметистовая рамка','Золотая рамка','Ледяной ник','Рубиновый ник','Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд')
            ORDER BY c.id DESC LIMIT 8""",telegram_id)
    return {"cases":[{"id":key,"name":value["name"] if is_next_engine else value.get("legacy_name", value["name"]),"art_key":value["art_key"],
        "image_url":value.get("image_url") or "/static/next-engine/cases/"+value["art_key"]+".webp","enabled":bool(value.get("enabled",False)),
        "price_gold":str(value.get("price",0)),"odds":value.get("odds",{}),
        "knife_chance":int(value.get("knife_weight",0))/100,
        "items_count":len(case_contents[key]),
        "ready":bool(value.get("enabled",False) and len(case_contents[key])>0),
        "contents":case_contents[key]} for key,value in definitions.items()],
        "recent":[{"case_id":r["case_id"],"result":jsonb_object(r["result_json"]),"created_at":r["created_at"].isoformat()} for r in recent]}


@app.post("/api/cases/open")
async def case_open(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    case_id = str(body.get("case_id",""))
    request_id = str(body.get("requestId",""))[:100]
    if not request_id:
        raise HTTPException(400,"Не указан идентификатор открытия")
    async with pool.acquire() as db:
        async with db.transaction():
            previous = await db.fetchrow("SELECT telegram_id,result_json FROM case_openings WHERE request_id=$1",request_id)
            if previous:
                if int(previous["telegram_id"]) != int(telegram_id):
                    raise HTTPException(409,"Идентификатор открытия уже использован")
                return jsonb_object(previous["result_json"])
            definitions = await load_case_definitions(db)
            definition = definitions.get(case_id)
            if not definition:
                raise HTTPException(400,"Неизвестный кейс")
            if not definition.get("enabled") or int(definition.get("price",0)) <= 0:
                raise HTTPException(400,"Этот кейс пока не настроен владельцем.")
            if int(definition.get("knife_weight",0)) < 0 or int(definition.get("knife_weight",0)) >= 200:
                raise HTTPException(503,"Некорректный шанс выпадения ножей.")
            if sum(int(v) for v in definition.get("odds",{}).values()) + int(definition.get("knife_weight",0)) != 10000:
                raise HTTPException(503,"Шансы кейса ещё не настроены на 100%.")
            player = await db.fetchrow("SELECT gold,is_vip FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
            if not player:
                raise HTTPException(404,"Профиль не найден")
            balance = gold_to_int(player["gold"])
            price = int(definition["price"] * (0.5 if player["is_vip"] else 1))
            if balance < price:
                raise HTTPException(400,"Недостаточно GOLD для открытия кейса")
            rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.effect_value,m.image_url,
                    m.auctionable,m.tradable,m.game_model,m.skin_name,m.drop_weight
                FROM market_items m
                LEFT JOIN case_item_assignments a ON a.item_id=m.id
                WHERE m.enabled=TRUE AND COALESCE(a.case_id,m.case_id)=$1
                  AND m.item_type=ANY($2::text[]) AND m.image_url<>''
                ORDER BY CASE WHEN m.item_type='knife_skin' THEN 1 ELSE 0 END,m.id ASC""",case_id,list(CASE_ITEM_TYPES))
            knife_rows = [r for r in rows if r["item_type"] == "knife_skin"]
            non_knife_rows = [r for r in rows if r["item_type"] != "knife_skin"]
            if not rows:
                raise HTTPException(503,"В кейсе пока нет предметов с изображениями.")
            if not non_knife_rows and not knife_rows:
                raise HTTPException(503,"В кейсе пока нет доступных предметов.")
            if secrets.randbelow(10000) < int(definition["knife_weight"]):
                reward_pool = knife_rows
            else:
                odds = definition["odds"]
                rarity_roll = secrets.randbelow(sum(int(v) for v in odds.values()))
                cursor = 0
                selected_rarity = next(iter(odds))
                for rarity, weight in odds.items():
                    cursor += int(weight)
                    if rarity_roll < cursor:
                        selected_rarity = rarity
                        break
                rarity_aliases = {
                    "rare": {"rare", "редкий", "редкая", "редкое"},
                    "epic": {"epic", "эпический", "эпическая", "эпическое"},
                    "legendary": {"legendary", "легендарный", "легендарная", "легендарное"},
                    "arcane": {"arcane", "тайный", "тайная", "тайное"},
                    "nameless": {"nameless", "безымянный", "безымянная", "безымянное"},
                }
                wanted = rarity_aliases.get(str(selected_rarity).casefold(), {str(selected_rarity).casefold()})
                reward_pool = [r for r in non_knife_rows if str(r["rarity"]).casefold() in wanted]
                if not reward_pool:
                    available = {}
                    for row in non_knife_rows:
                        key = next((name for name, aliases in rarity_aliases.items() if str(row["rarity"]).casefold() in aliases), None)
                        if key and key in definition["odds"]:
                            available.setdefault(key, []).append(row)
                    if not available:
                        raise HTTPException(503,"В пуле кейса не настроены предметы с проверенной редкостью.")
                    selected_pool = {key: int(definition["odds"][key.title()]) for key in available}
                    fallback_roll = secrets.randbelow(sum(selected_pool.values()))
                    fallback_cursor = 0
                    selected_key = next(iter(available))
                    for key, weight in selected_pool.items():
                        fallback_cursor += weight
                        if fallback_roll < fallback_cursor:
                            selected_key = key
                            break
                    reward_pool = available[selected_key]
            # Individual knife weights combine official rarity and the owner's drop_weight.
            total_weight = sum(case_item_weight(r) for r in reward_pool)
            item_roll = secrets.randbelow(total_weight)
            reward = reward_pool[-1]
            for candidate in reward_pool:
                item_roll -= case_item_weight(candidate)
                if item_roll < 0:
                    reward = candidate
                    break
            inserted = await db.fetchval("""INSERT INTO player_inventory(telegram_id,item_id)
                VALUES($1,$2) ON CONFLICT DO NOTHING RETURNING item_id""",telegram_id,reward["id"])
            duplicate = inserted is None
            refund = int(price * 0.25) if duplicate else 0
            new_balance = balance - price + refund
            await db.execute("UPDATE players SET gold='G'||$2::text WHERE telegram_id=$1",telegram_id,str(new_balance))
            if refund:
                await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES($1,'case_duplicate',$2,'G'||$3::text,'Компенсация за повторный предмет',$4)""",
                    telegram_id,str(refund),str(new_balance),"case:"+request_id+":refund")
            case_name = definition["name"] if str(body.get("engine", "")) == "next" else definition.get("legacy_name", definition["name"])
            await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'case_open', $2,'G'||$3::text,$4,$5)""",
                telegram_id,str(-price),"G"+str(new_balance),"Открытие кейса: "+case_name,"case:"+request_id)
            result = {"success":True,"case_id":case_id,"case_name":case_name,
                "paid":str(price),"balance":"G"+str(new_balance),"duplicate":duplicate,
                "compensation":str(refund),"item":{"id":int(reward["id"]),"name":reward["name"],
                "skin_name":reward["skin_name"],"game_model":reward["game_model"],
                "description":reward["description"],"rarity":reward["rarity"],"type":reward["item_type"],
                "effect_value":reward["effect_value"],"image_url":reward["image_url"],
                "auctionable":bool(reward["auctionable"]),"tradable":bool(reward["tradable"])}}
            await db.execute("""INSERT INTO case_openings(request_id,telegram_id,case_id,paid_gold,item_id,result_json)
                VALUES($1,$2,$3,$4,$5,$6::jsonb)""",request_id,telegram_id,case_id,price,reward["id"],json.dumps(result,ensure_ascii=False))
    return result

@app.post("/api/upgrade")
async def skin_upgrade(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    action = str(body.get("action", "options")).lower()
    rarity_value = {"rare": 1.0, "uncommon": 0.75, "epic": 2.0, "legendary": 5.0, "arcane": 12.0, "nameless": 30.0,
                    "обычный": 0.75, "необычный": 0.75, "редкий": 1.0, "эпический": 2.0, "легендарный": 5.0, "тайный": 12.0, "мифический": 30.0}
    def item_value(row):
        rarity = str(row["rarity"] or "").strip().casefold()
        value = rarity_value.get(rarity, 1.0)
        if str(row["item_type"]) == "knife_skin":
            value *= 1.5
        return value
    def chance_for(source, target):
        return max(100, min(9000, int(8000 * item_value(source) / item_value(target))))
    async with pool.acquire() as db:
        if action == "options":
            try:
                source_id = int(body.get("source_id", 0))
            except (TypeError, ValueError):
                raise HTTPException(400, "Некорректный исходный предмет")
            source = await db.fetchrow("""SELECT m.id,m.name,m.rarity,m.item_type FROM market_items m
                JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2
                AND m.item_type IN ('weapon_skin','knife_skin')""", telegram_id, source_id)
            if not source:
                raise HTTPException(404, "Этот скин не найден в твоём инвентаре")
            targets = await db.fetch("""SELECT m.id,m.name,m.rarity,m.item_type,m.image_url
                FROM market_items m WHERE m.enabled=TRUE AND m.item_type IN ('weapon_skin','knife_skin')
                AND m.image_url<>'' AND m.id<>$1
                AND (CASE WHEN lower(m.rarity) IN ('nameless','мифический') THEN 30
                          WHEN lower(m.rarity) IN ('arcane','тайный') THEN 12
                          WHEN lower(m.rarity) IN ('legendary','легендарный') THEN 5
                          WHEN lower(m.rarity) IN ('epic','эпический') THEN 2
                          WHEN lower(m.rarity) IN ('rare','редкий') THEN 1 ELSE 0.75 END)
                    * CASE WHEN m.item_type='knife_skin' THEN 1.5 ELSE 1 END >
                    (CASE WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('nameless','мифический') THEN 30
                          WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('arcane','тайный') THEN 12
                          WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('legendary','легендарный') THEN 5
                          WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('epic','эпический') THEN 2
                          WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('rare','редкий') THEN 1 ELSE 0.75 END)
                    * CASE WHEN (SELECT item_type FROM market_items WHERE id=$1)='knife_skin' THEN 1.5 ELSE 1 END
                AND NOT EXISTS(SELECT 1 FROM player_inventory i WHERE i.telegram_id=$2 AND i.item_id=m.id)
                AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
                AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
                ORDER BY m.id DESC LIMIT 300""", source_id, telegram_id)
            result = []
            for target in targets:
                chance = chance_for(source, target)
                if chance < 1000:
                    continue
                result.append({"id": int(target["id"]), "name": target["name"], "rarity": target["rarity"],
                    "type": target["item_type"], "image_url": target["image_url"], "chance_percent": round(chance / 100, 2)})
            result.sort(key=lambda item: (-item["chance_percent"], item["name"]))
            return {"source": {"id": int(source["id"]), "name": source["name"], "rarity": source["rarity"]}, "targets": result}
        if action != "attempt":
            raise HTTPException(400, "Неизвестное действие")
        try:
            source_id = int(body.get("source_id", 0))
            target_id = int(body.get("target_id", 0))
        except (TypeError, ValueError):
            raise HTTPException(400, "Некорректные предметы апгрейда")
        if source_id <= 0 or target_id <= 0 or source_id == target_id:
            raise HTTPException(400, "Выбери два разных скина")
        async with db.transaction():
            source = await db.fetchrow("""SELECT m.id,m.name,m.rarity,m.item_type FROM market_items m
                JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2
                AND m.item_type IN ('weapon_skin','knife_skin') FOR UPDATE OF i""", telegram_id, source_id)
            if not source:
                raise HTTPException(404, "Исходный скин уже отсутствует в инвентаре")
            target = await db.fetchrow("""SELECT id,name,rarity,item_type,image_url FROM market_items m
                WHERE id=$1 AND enabled=TRUE AND item_type IN ('weapon_skin','knife_skin') AND image_url<>''
                AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
                AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
                FOR UPDATE""", target_id)
            if not target:
                raise HTTPException(404, "Целевой скин больше недоступен")
            if item_value(target) <= item_value(source):
                raise HTTPException(400, "Целевой скин должен быть ценнее исходного")
            owned = await db.fetchval("SELECT 1 FROM player_inventory WHERE telegram_id=$1 AND item_id=$2", telegram_id, target_id)
            if owned:
                raise HTTPException(409, "Этот целевой скин уже есть в коллекции")
            blocked = await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE item_id=ANY($1::bigint[]) AND status='active')
                OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=ANY($1::bigint[]) OR requested_item_id=ANY($1::bigint[])))""", [source_id, target_id])
            if blocked:
                raise HTTPException(409, "Скин участвует в обмене или аукционе")
            chance = chance_for(source, target)
            success = secrets.randbelow(10000) < chance
            await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2", telegram_id, source_id)
            if success:
                await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING", telegram_id, target_id)
            await db.execute("""INSERT INTO account_events(telegram_id,event,details)
                VALUES($1,$2,$3::jsonb)""", telegram_id, "skin_upgrade_success" if success else "skin_upgrade_failed",
                json.dumps({"source_id":source_id,"target_id":target_id,"chance_percent":round(chance/100,2)}, ensure_ascii=False))
            return {"success": success, "chance_percent": round(chance / 100, 2),
                "source": {"id":source_id,"name":source["name"],"rarity":source["rarity"]},
                "item": {"id":int(target["id"]),"name":target["name"],"rarity":target["rarity"],
                         "type":target["item_type"],"image_url":target["image_url"]} if success else None}

@app.post("/api/market")
async def market_list(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        market_enabled = str(await db.fetchval("SELECT value FROM runtime_settings WHERE key='market_enabled'") or 'true').lower() == 'true'
        if not market_enabled:
            return {"items": [], "enabled": False}
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.price_gold,m.price_stars,m.rarity,
            m.item_type,m.effect_value,m.image_url,m.auctionable,m.tradable,m.game_model,m.skin_name,
            (SELECT COUNT(*) FROM transactions t WHERE t.kind='market' AND t.reference_id LIKE ('market:%:' || m.id::text || ':%')) AS purchase_count,
            EXISTS(SELECT 1 FROM player_inventory i WHERE i.telegram_id=$1 AND i.item_id=m.id) AS owned
            FROM market_items m WHERE m.enabled=TRUE AND m.case_id='' AND m.item_type IN ('weapon_skin','knife_skin','charm','sticker') ORDER BY m.id DESC""", telegram_id)
    return {"items":[{"id":r["id"],"name":r["name"],"description":r["description"],
        "price_gold":str(gold_to_int(r["price_gold"])),"price_stars":int(r["price_stars"]),
        "rarity":r["rarity"],"type":r["item_type"],"effect_value":r["effect_value"],"image_url":r["image_url"],"auctionable":bool(r["auctionable"]),"tradable":bool(r["tradable"]),
        "game_model":r["game_model"],"skin_name":r["skin_name"],"purchase_count":int(r["purchase_count"] or 0),"owned":bool(r["owned"])} for r in rows]}


@app.post("/api/market/buy")
async def market_buy(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    try:
        item_id = int(body.get("item_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный предмет")
    if item_id <= 0:
        raise HTTPException(400, "Некорректный предмет")

    # Lock the player row and perform the balance deduction, inventory insert and
    # transaction log in one SQL statement. This avoids several serial Neon round-trips.
    reference_id = "market:" + str(telegram_id) + ":" + str(item_id) + ":" + secrets.token_hex(8)
    async with pool.acquire() as db:
        market_enabled = str(await db.fetchval("SELECT value FROM runtime_settings WHERE key='market_enabled'") or 'true').lower() == 'true'
        if not market_enabled:
            raise HTTPException(503, "Рынок временно закрыт владельцем проекта")
        result = await db.fetchrow("""WITH locked_player AS MATERIALIZED (
                SELECT telegram_id, substring(gold from 2)::numeric AS balance, is_vip
                FROM players WHERE telegram_id=$1 FOR UPDATE
            ),
            selected_item AS MATERIALIZED (
                SELECT id, name, price_gold::numeric AS base_price
                FROM market_items
                WHERE id=$2 AND enabled=TRUE
                  AND COALESCE(case_id,'')='' AND item_type IN ('weapon_skin','knife_skin','charm','sticker')
            ),
            purchase_state AS MATERIALIZED (
                SELECT lp.balance, lp.is_vip, si.id, si.name,
                    CASE WHEN lp.is_vip THEN GREATEST(1,FLOOR(si.base_price/2))
                         ELSE si.base_price END AS price,
                    EXISTS(SELECT 1 FROM player_inventory i
                           WHERE i.telegram_id=$1 AND i.item_id=si.id) AS owned
                FROM locked_player lp CROSS JOIN selected_item si
            ),
            updated AS (
                UPDATE players p
                SET gold='G'||(ps.balance-ps.price)::text
                FROM purchase_state ps
                WHERE p.telegram_id=$1 AND NOT ps.owned AND ps.price>0 AND ps.balance>=ps.price
                RETURNING p.gold
            ),
            added AS (
                INSERT INTO player_inventory(telegram_id,item_id)
                SELECT $1,$2 FROM updated
                RETURNING item_id
            ),
            logged AS (
                INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                SELECT $1,'market',(-ps.price)::text,'G'||(ps.balance-ps.price)::text,
                    'Покупка: '||ps.name,$3
                FROM purchase_state ps CROSS JOIN added
                RETURNING id
            )
            SELECT EXISTS(SELECT 1 FROM locked_player) AS player_found,
                   EXISTS(SELECT 1 FROM selected_item) AS item_found,
                   COALESCE((SELECT owned FROM purchase_state LIMIT 1),FALSE) AS owned,
                   COALESCE((SELECT balance FROM purchase_state LIMIT 1),0) AS balance,
                   COALESCE((SELECT price FROM purchase_state LIMIT 1),0) AS price,
                   COALESCE((SELECT is_vip FROM purchase_state LIMIT 1),FALSE) AS is_vip,
                   (SELECT gold FROM updated LIMIT 1) AS new_balance,
                   EXISTS(SELECT 1 FROM logged) AS purchased""", telegram_id, item_id, reference_id)

    if not result["player_found"]:
        raise HTTPException(404, "Профиль не найден")
    if not result["item_found"]:
        raise HTTPException(404, "Предмет больше недоступен")
    if result["owned"]:
        raise HTTPException(409, "Этот предмет уже есть в инвентаре")
    if result["price"] <= 0:
        raise HTTPException(400, "Для этого предмета не настроена цена в GOLD")
    if result["balance"] < result["price"]:
        raise HTTPException(400, "Недостаточно GOLD для покупки")
    if not result["purchased"]:
        raise HTTPException(409, "Не удалось завершить покупку. Обнови инвентарь и попробуй снова.")
    return {"success": True, "balance": result["new_balance"], "paid": str(result["price"]),
            "vip_discount": bool(result["is_vip"]),
            "message": "Покупка успешна. Предмет добавлен в инвентарь."}



@app.post("/api/inventory")
async def inventory_list(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id=await authenticated_user(request)
    async with pool.acquire() as db:
        rows=await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.effect_value,m.image_url,m.auctionable,m.tradable,m.game_model,m.skin_name,
            (m.auctionable AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
             AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))) AS auction_available,
            (m.tradable AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
             AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))) AS trade_available,
            i.acquired_at,p.avatar,p.profile_frame,p.nickname_color,p.profile_prefix_item_id,p.profile_nickname_font,p.profile_nickname_effect,p.profile_decoration_item_id,
            EXISTS(SELECT 1 FROM player_equipped_case_items ei WHERE ei.telegram_id=i.telegram_id AND ei.item_id=m.id) AS case_equipped
            FROM player_inventory i JOIN market_items m ON m.id=i.item_id
            JOIN players p ON p.telegram_id=i.telegram_id
            WHERE i.telegram_id=$1 AND m.name NOT IN ('Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд','Ледяной ник') ORDER BY i.acquired_at DESC""",telegram_id)
        player=await db.fetchrow("SELECT avatar,profile_frame,nickname_color,profile_prefix_item_id,profile_nickname_font,profile_nickname_effect,profile_decoration_item_id FROM players WHERE telegram_id=$1",telegram_id)
    active={"avatar":player["avatar"],"frame":player["profile_frame"],"nickname_color":player["nickname_color"],"prefix_item_id":player["profile_prefix_item_id"],"nickname_font":player["profile_nickname_font"],"nickname_effect":player["profile_nickname_effect"],"decoration_item_id":player["profile_decoration_item_id"]}
    items=[]
    for r in rows:
        kind=r["item_type"]
        current={"avatar":r["avatar"],"frame":r["profile_frame"],"nickname_color":r["nickname_color"],"nickname_font":r["profile_nickname_font"],"nickname_effect":r["profile_nickname_effect"]}.get(kind,"")
        if kind=="prefix": equipped=int(r["id"])==int(r["profile_prefix_item_id"] or 0)
        elif kind=="decoration": equipped=int(r["id"])==int(r["profile_decoration_item_id"] or 0)
        elif kind=="nickname_color": equipped=bool(r["effect_value"] and (r["effect_value"]==r["profile_nickname_effect"] or r["effect_value"]==r["nickname_color"]))
        elif kind in {"avatar","frame","nickname_font"}: equipped=bool(r["effect_value"] and current==r["effect_value"])
        else: equipped=bool(r["case_equipped"])
        items.append({"id":r["id"],"name":r["name"],"description":r["description"],"rarity":r["rarity"],"game_model":r["game_model"],"skin_name":r["skin_name"],
            "type":kind,"effect_value":r["effect_value"],"image_url":r["image_url"],"auctionable":bool(r["auctionable"]),"tradable":bool(r["tradable"]),"auction_available":bool(r["auction_available"]),"trade_available":bool(r["trade_available"]),"equipped":equipped,
            "acquired_at":r["acquired_at"].isoformat()})
    return {"items":items,"active":active}


@app.post("/api/inventory/equip")
async def inventory_equip(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body,telegram_id=await authenticated_user(request)
    try:
        item_id=int(body.get("item_id",0))
    except (TypeError,ValueError):
        raise HTTPException(400,"Некорректный предмет")
    action=str(body.get("action","equip")).lower()
    if action not in {"equip","unequip"}:
        raise HTTPException(400,"Неизвестное действие")
    async with pool.acquire() as db:
        item=await db.fetchrow("""SELECT m.item_type,m.effect_value,m.image_url FROM market_items m
            JOIN player_inventory i ON i.item_id=m.id
            WHERE i.telegram_id=$1 AND m.id=$2""",telegram_id,item_id)
        if not item:
            raise HTTPException(404,"Предмет не найден в инвентаре")
        kind=item["item_type"]
        if kind=="decoration":
            await db.execute("UPDATE players SET profile_decoration_item_id=$1 WHERE telegram_id=$2",None if action=="unequip" else item_id,telegram_id)
            return {"success":True,"message":"Украшение снято" if action=="unequip" else "Украшение установлено на аватар"}
        if kind=="nickname_font":
            await db.execute("UPDATE players SET profile_nickname_font=$1 WHERE telegram_id=$2","default" if action=="unequip" else item["effect_value"],telegram_id)
            return {"success":True,"message":"Шрифт сброшен" if action=="unequip" else "Шрифт ника установлен"}
        if kind=="nickname_color":
            if action=="unequip":
                await db.execute("UPDATE players SET profile_nickname_effect='',nickname_color='' WHERE telegram_id=$1",telegram_id)
                return {"success":True,"message":"Цвет ника снят"}
            effect=item["effect_value"] if item["effect_value"] in {"gold","fire","ice","neon","rainbow","emerald","violet","crimson","ocean","aurora","silver","toxic","sunset"} else ""
            if effect:
                await db.execute("UPDATE players SET profile_nickname_effect=$1,nickname_color='' WHERE telegram_id=$2",effect,telegram_id)
                return {"success":True,"message":"Эффект ника установлен"}
            if not re.match(r"^#[0-9a-fA-F]{3,8}$",str(item["effect_value"] or "")):
                raise HTTPException(400,"Для цвета ника укажи корректный HEX-код")
            await db.execute("UPDATE players SET nickname_color=$1,profile_nickname_effect='' WHERE telegram_id=$2",item["effect_value"],telegram_id)
            return {"success":True,"message":"Цвет ника установлен"}
        if kind=="prefix":
            if action=="unequip":
                if str(telegram_id)==OWNER_TELEGRAM_ID or await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1)",telegram_id):
                    raise HTTPException(403,"Ролевой префикс нельзя снять")
                await db.execute("UPDATE players SET profile_prefix_item_id=NULL WHERE telegram_id=$1",telegram_id)
                return {"success":True,"message":"Префикс снят"}
            if str(telegram_id)==OWNER_TELEGRAM_ID:
                required_prefix_id=await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Разработчик' ORDER BY id LIMIT 1")
                if required_prefix_id and item_id!=int(required_prefix_id):
                    raise HTTPException(403,"Префикс разработчика является постоянным")
            elif await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1)",telegram_id):
                required_prefix_id=await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1")
                if required_prefix_id and item_id!=int(required_prefix_id):
                    raise HTTPException(403,"Префикс администратора закреплён за ролью")
            await db.execute("UPDATE players SET profile_prefix_item_id=$1 WHERE telegram_id=$2",item_id,telegram_id)
            return {"success":True,"message":"Префикс установлен рядом с ником"}
        if kind in {"avatar","frame"}:
            column="avatar" if kind=="avatar" else "profile_frame"
            if action=="unequip":
                await db.execute(f"UPDATE players SET {column}='' WHERE telegram_id=$1",telegram_id)
                return {"success":True,"message":"Предмет снят"}
            appearance=item["image_url"] if kind=="avatar" and item["image_url"] else item["effect_value"]
            if not appearance:
                raise HTTPException(400,"У предмета не настроен внешний вид")
            await db.execute(f"UPDATE players SET {column}=$1 WHERE telegram_id=$2",appearance,telegram_id)
            return {"success":True,"message":"Предмет применён к профилю"}
        if action=="unequip":
            await db.execute("DELETE FROM player_equipped_case_items WHERE telegram_id=$1 AND item_id=$2",telegram_id,item_id)
            return {"success":True,"message":"Предмет снят"}
        await db.execute("""INSERT INTO player_equipped_case_items(telegram_id,item_id,item_type) VALUES($1,$2,$3)
            ON CONFLICT(telegram_id,item_type) DO UPDATE SET item_id=EXCLUDED.item_id,created_at=NOW()""",telegram_id,item_id,kind)
        return {"success":True,"message":"Предмет надет"}


@app.post("/api/admin/cases")
async def admin_cases(request: Request):
    body, admin_id = await require_owner(request)
    action = str(body.get("action", "list"))
    async with pool.acquire() as db:
        definitions = await load_case_definitions(db)
        if action == "save":
            case_id = str(body.get("case_id", ""))
            if case_id not in definitions:
                raise HTTPException(400, "Неизвестный кейс")
            try:
                price = int(body.get("price_gold", 0))
                knife_weight = int(body.get("knife_weight", 0))
                odds_raw = body.get("odds", {})
                odds = {rarity: int(odds_raw.get(rarity, 0)) for rarity in CASE_RARITIES}
            except (TypeError, ValueError, AttributeError):
                raise HTTPException(400, "Цена и веса выпадения должны быть целыми числами")
            enabled = bool(body.get("enabled", False))
            if price < 0 or knife_weight < 0 or knife_weight >= 200 or any(v < 0 for v in odds.values()):
                raise HTTPException(400, "Цена и шансы должны быть неотрицательными; шанс ножей должен быть меньше 2%.")
            if enabled and (price <= 0 or sum(odds.values()) + knife_weight != 10000):
                raise HTTPException(400, "Для включения кейса задай цену и сумму весов ровно 10000 (включая шанс ножей).")
            definitions[case_id].update({"price": price, "knife_weight": knife_weight, "odds": odds, "enabled": enabled})
            await db.execute("UPDATE runtime_settings SET value=$1,updated_at=NOW() WHERE key='case_definitions_v1'",
                json.dumps(definitions, ensure_ascii=False))
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'case_config_save',$2::jsonb)",
                admin_id, json.dumps({"case_id": case_id, "enabled": enabled, "price": price}, ensure_ascii=False))
        return {"cases": [{"id": key, **definitions[key]} for key in CASE_DISPLAY_ORDER if key in definitions]}


@app.post("/api/admin/market")
async def admin_market(request: Request):
    body, admin_id = await require_owner(request)
    action=str(body.get("action","list"))
    async with pool.acquire() as db:
        if action=="toggle_market":
            current = str(await db.fetchval("SELECT value FROM runtime_settings WHERE key='market_enabled'") or 'true').lower() == 'true'
            market_enabled = not current
            await db.execute("INSERT INTO runtime_settings(key,value,updated_at) VALUES('market_enabled',$1,NOW()) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()", 'true' if market_enabled else 'false')
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'market_master_toggle',$2::jsonb)",admin_id,json.dumps({"enabled":market_enabled}))
        elif action=="toggle":
            item_id=int(body.get("id",0))
            await db.execute("UPDATE market_items SET enabled=NOT enabled,updated_at=NOW() WHERE id=$1",item_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id) VALUES($1,'market_toggle',$2)",admin_id,item_id)
        elif action=="delete":
            item_id=int(body.get("id",0))
            owned=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM player_inventory WHERE item_id=$1)
                OR EXISTS(SELECT 1 FROM daily_showcase_days WHERE item_id=$1)
                OR EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1)
                OR EXISTS(SELECT 1 FROM trade_offers WHERE offered_item_id=$1 OR requested_item_id=$1)""",item_id)
            if owned:
                await db.execute("UPDATE market_items SET enabled=FALSE,updated_at=NOW() WHERE id=$1",item_id)
            else:
                await db.execute("DELETE FROM market_items WHERE id=$1",item_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'market_delete',$2,$3::jsonb)",admin_id,item_id,json.dumps({"archived":bool(owned)}))
        elif action=="save":
            item_id=int(body.get("id",0) or 0)
            name=str(body.get("name","")).strip()[:100]
            description=str(body.get("description","")).strip()[:500]
            rarity=str(body.get("rarity","Обычный")).strip()[:40]
            item_type=str(body.get("item_type","collectible")).strip()
            case_id=str(body.get("case_id","")).strip()[:60]
            game_model=str(body.get("game_model","")).strip()[:100]
            skin_name=str(body.get("skin_name","")).strip()[:120]
            try: drop_weight=max(1,min(100000,int(body.get("drop_weight",100))))
            except (TypeError,ValueError): raise HTTPException(400,"Вес выпадения должен быть числом")
            effect_value=str(body.get("effect_value","")).strip()[:120]
            image_url=str(body.get("image_url","")).strip()[:1000]
            auctionable=bool(body.get("auctionable",True)); tradable=bool(body.get("tradable",True))
            if image_url and not image_url.startswith(("https://","http://","/static/items/")): raise HTTPException(400,"Изображение должно быть ссылкой HTTP(S) или локальным файлом каталога предметов")
            if item_type not in {"weapon_skin","knife_skin","glove_skin","charm","sticker"}: raise HTTPException(400,"Разрешены только предметы Standoff 2")
            if item_type in {"weapon_skin","knife_skin","glove_skin","charm","sticker"}:
                known_cases = await load_case_definitions(db)
                if case_id not in known_cases: raise HTTPException(400,"Выбери корректный кейс для предмета Standoff 2")
                if not game_model or not skin_name or not image_url: raise HTTPException(400,"Для предмета Standoff 2 нужны модель, название скина и ссылка на изображение")
            elif case_id or game_model or skin_name:
                raise HTTPException(400,"Поля Standoff 2 доступны только для игровых скинов, брелоков и наклеек")
            if item_type=="avatar" and not image_url and not effect_value: raise HTTPException(400,"Для аватара укажи ссылку на изображение")
            if item_type=="nickname_font" and effect_value not in {"default","serif","rounded","mono","display"}: raise HTTPException(400,"Выбери один из доступных шрифтов ника")
            if item_type=="nickname_color" and effect_value not in {"gold","fire","ice","neon","rainbow","emerald","violet","crimson","ocean","aurora","silver","toxic","sunset"} and not re.match(r"^#[0-9a-fA-F]{3,8}$",effect_value): raise HTTPException(400,"Для цвета/эффекта ника укажи HEX-код или один из эффектов: gold, fire, ice, neon, rainbow, emerald, violet, crimson, ocean, aurora, silver, toxic, sunset")
            if item_type=="decoration" and not effect_value and not image_url: raise HTTPException(400,"Для украшения укажи символ или ссылку на изображение")
            if item_type=="prefix" and (not effect_value or not description): raise HTTPException(400,"Для префикса укажи символ в значении эффекта и пояснение в описании")
            if item_type=="frame" and (len(effect_value) not in {4,7,9} or not effect_value.startswith("#") or any(ch not in "0123456789abcdefABCDEF" for ch in effect_value[1:])):
                raise HTTPException(400,"Для рамки укажи HEX-цвет, например #ffcc66")
            try: gold=int(body.get("price_gold",0)); stars=int(body.get("price_stars",0))
            except (TypeError,ValueError): raise HTTPException(400,"Цена должна быть числом")
            enabled=bool(body.get("enabled",True))
            if not name or gold<0 or stars<0: raise HTTPException(400,"Проверь название и цены")
            if item_id:
                await db.execute("""UPDATE market_items SET name=$1,description=$2,price_gold=$3,price_stars=$4,rarity=$5,enabled=$6,item_type=$7,effect_value=$8,image_url=$9,auctionable=$10,tradable=$11,case_id=$12,game_model=$13,skin_name=$14,drop_weight=$15,updated_at=NOW() WHERE id=$16""",name,description,str(gold),stars,rarity,enabled,item_type,effect_value,image_url,auctionable,tradable,case_id,game_model,skin_name,drop_weight,item_id)
            else:
                await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,image_url,auctionable,tradable,case_id,game_model,skin_name,drop_weight) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)""",name,description,str(gold),stars,rarity,enabled,item_type,effect_value,image_url,auctionable,tradable,case_id,game_model,skin_name,drop_weight)
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'market_save',$2::jsonb)",admin_id,json.dumps({"id":item_id,"name":name}))
        market_enabled = str(await db.fetchval("SELECT value FROM runtime_settings WHERE key='market_enabled'") or 'true').lower() == 'true'
        rows=await db.fetch("""SELECT id,name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,image_url,auctionable,tradable,case_id,game_model,skin_name,drop_weight
            FROM market_items WHERE item_type IN ('weapon_skin','knife_skin','charm','sticker') ORDER BY id DESC""")
    return {"items":[{"id":r["id"],"name":r["name"],"description":r["description"],"price_gold":str(gold_to_int(r["price_gold"])),"price_stars":r["price_stars"],"rarity":r["rarity"],"enabled":r["enabled"],"type":r["item_type"],"effect_value":r["effect_value"],"image_url":r["image_url"],"auctionable":r["auctionable"],"tradable":r["tradable"],"case_id":r["case_id"],"game_model":r["game_model"],"skin_name":r["skin_name"],"drop_weight":r["drop_weight"]} for r in rows],"market_enabled":market_enabled}


@app.post("/api/admin/broadcast")
async def admin_broadcast(request: Request):
    body, admin_id = await require_owner(request)
    message_text = str(body.get("message", "")).strip()
    if not message_text or len(message_text) > 3500:
        raise HTTPException(400, "Сообщение должно содержать от 1 до 3500 символов")
    if not bot:
        raise HTTPException(503, "Telegram-бот не настроен")
    ids = await pool.fetch("SELECT telegram_id FROM players ORDER BY telegram_id")
    sent = 0
    failed = 0
    for row in ids:
        try:
            await bot.send_message(chat_id=row["telegram_id"], text=message_text)
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.04)
    async with pool.acquire() as db:
        await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'broadcast',$2::jsonb)",
            admin_id, json.dumps({"message":message_text[:500],"sent":sent,"failed":failed}))
    return {"sent":sent,"failed":failed,"total":len(ids)}





@app.post("/api/avatar/upload")
async def upload_avatar(request: Request):
    body,tid=await authenticated_user(request)
    data=str(body.get("data_url","")).strip()
    match=re.fullmatch(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)",data)
    if not match: raise HTTPException(400,"Поддерживаются только PNG, JPG и WEBP")
    try: raw=base64.b64decode(match.group(2),validate=True)
    except Exception: raise HTTPException(400,"Файл изображения повреждён")
    if len(raw)>400*1024: raise HTTPException(413,"Размер аватара не должен превышать 400 КБ")
    mime=match.group(1)
    valid=(mime=="png" and raw.startswith(b"\x89PNG\r\n\x1a\n")) or (mime=="jpeg" and raw.startswith(b"\xff\xd8\xff")) or (mime=="webp" and raw.startswith(b"RIFF") and raw[8:12]==b"WEBP")
    if not valid: raise HTTPException(400,"Формат файла не соответствует изображению")
    await pool.execute("UPDATE players SET avatar=$1 WHERE telegram_id=$2",data,tid)
    return {"success":True,"avatar":data}


@app.post("/api/account/delete")
async def delete_account(request: Request):
    _, telegram_id = await authenticated_user(request)
    if ADMIN_TELEGRAM_ID and str(telegram_id) == ADMIN_TELEGRAM_ID:
        raise HTTPException(400, "Владелец не может удалить аккаунт через эту функцию")
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow("SELECT is_deleted FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Аккаунт не найден")
            if player["is_deleted"]:
                return {"success": True}
            await db.execute("UPDATE players SET is_deleted=TRUE,deleted_at=NOW() WHERE telegram_id=$1", telegram_id)
            await db.execute("UPDATE trade_offers SET status='cancelled',updated_at=NOW() WHERE status='pending' AND (from_user=$1 OR to_user=$1)",telegram_id)
            await db.execute("UPDATE auction_listings SET status='cancelled' WHERE seller_id=$1 AND status='active' AND highest_bidder IS NULL",telegram_id)
            await db.execute("UPDATE auction_listings SET ends_at=NOW() WHERE seller_id=$1 AND status='active' AND highest_bidder IS NOT NULL",telegram_id)
            bids=await db.fetch("SELECT id,current_bid FROM auction_listings WHERE highest_bidder=$1 AND status='active' FOR UPDATE",telegram_id)
            for bid_row in bids:
                amount=gold_to_int(bid_row["current_bid"])
                if amount:
                    current=await db.fetchval("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
                    balance=gold_to_int(current)+amount
                    await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(balance),telegram_id)
                    await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Возврат ставки при удалении аккаунта',$4)",telegram_id,str(amount),"G"+str(balance),"auction:delete-refund:"+str(bid_row["id"])+":"+secrets.token_hex(4))
                await db.execute("UPDATE auction_listings SET highest_bidder=NULL,current_bid='0' WHERE id=$1",bid_row["id"])
            await db.execute("INSERT INTO account_events(telegram_id,event) VALUES($1,'deleted')", telegram_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'account_deleted',$2,'{}'::jsonb)", int(ADMIN_TELEGRAM_ID or 0), telegram_id)
    return {"success": True, "message": "Аккаунт удалён. Для восстановления обратись к владельцу."}


@app.post("/api/admin/deleted-accounts")
async def admin_deleted_accounts(request: Request):
    _, admin_id = await require_owner(request)
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT telegram_id,player_id,username,first_name,deleted_at
            FROM players WHERE is_deleted=TRUE ORDER BY deleted_at DESC LIMIT 100""")
    return {"players":[{"telegram_id":r["telegram_id"],"player_id":r["player_id"],"username":r["username"],
        "first_name":r["first_name"],"deleted_at":r["deleted_at"].isoformat() if r["deleted_at"] else None} for r in rows]}


@app.post("/api/admin/account/restore")
async def admin_restore_account(request: Request):
    body, admin_id = await require_owner(request)
    try: target_id=int(body.get("telegram_id",0))
    except (TypeError,ValueError): raise HTTPException(400,"Некорректный Telegram ID")
    async with pool.acquire() as db:
        async with db.transaction():
            row=await db.fetchrow("SELECT is_deleted FROM players WHERE telegram_id=$1 FOR UPDATE",target_id)
            if not row: raise HTTPException(404,"Аккаунт не найден")
            if not row["is_deleted"]: raise HTTPException(409,"Аккаунт уже активен")
            await db.execute("UPDATE players SET is_deleted=FALSE,deleted_at=NULL WHERE telegram_id=$1",target_id)
            await db.execute("INSERT INTO account_events(telegram_id,event,details) VALUES($1,'restored',$2::jsonb)",target_id,json.dumps({"admin_id":admin_id}))
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'account_restored',$2,'{}'::jsonb)",admin_id,target_id)
    return {"success":True,"message":"Аккаунт восстановлен. Прогресс и баланс сохранены."}


@app.post("/api/admin/account/reset")
async def admin_reset_account(request: Request):
    body, admin_id = await require_owner(request)
    scope = str(body.get("scope", "")).strip().lower()
    confirmation = str(body.get("confirmation", "")).strip()
    if scope == "player":
        try:
            target_id = int(body.get("target_id", 0))
        except (TypeError, ValueError):
            raise HTTPException(400, "Некорректный Telegram ID")
        if target_id <= 0:
            raise HTTPException(400, "Некорректный Telegram ID")
        if confirmation != "ОБНУЛИТЬ АККАУНТ " + str(target_id):
            raise HTTPException(400, "Подтверждение не совпадает. Аккаунт не изменён.")
    elif scope == "all":
        target_id = None
        if confirmation != "ОБНУЛИТЬ ВСЕ АККАУНТЫ":
            raise HTTPException(400, "Подтверждение не совпадает. Аккаунты не изменены.")
    else:
        raise HTTPException(400, "Неизвестный режим сброса")

    async with pool.acquire() as db:
        async with db.transaction():
            if scope == "player":
                player = await db.fetchrow(
                    "SELECT telegram_id FROM players WHERE telegram_id=$1 FOR UPDATE", target_id
                )
                if not player:
                    raise HTTPException(404, "Игрок не найден")
                target_ids = [target_id]
                # Cancel marketplace activity involving this player without creating refunds.
                await db.execute("""UPDATE trade_offers SET status='cancelled',updated_at=NOW()
                    WHERE status='pending' AND (from_user=$1 OR to_user=$1)""", target_id)
                await db.execute("""UPDATE auction_listings
                    SET status=CASE WHEN seller_id=$1 THEN 'cancelled' ELSE status END,
                        highest_bidder=CASE WHEN highest_bidder=$1 THEN NULL ELSE highest_bidder END,
                        current_bid=CASE WHEN highest_bidder=$1 THEN '0' ELSE current_bid END
                    WHERE status='active' AND (seller_id=$1 OR highest_bidder=$1)""", target_id)
            else:
                target_ids = [int(row["telegram_id"]) for row in await db.fetch(
                    "SELECT telegram_id FROM players ORDER BY telegram_id FOR UPDATE"
                )]
                await db.execute("UPDATE trade_offers SET status='cancelled',updated_at=NOW() WHERE status='pending'")
                await db.execute("""UPDATE auction_listings SET status='cancelled',
                    highest_bidder=NULL,current_bid='0' WHERE status='active'""")

            # Remove all player-owned history and progress. Shared catalog/settings remain untouched.
            player_tables = (
                "slot_games", "casino_games", "crash_bets", "transactions",
                "daily_claims", "progress_claims", "player_task_titles", "player_equipped_titles",
                "player_inventory", "player_equipped_case_items", "promo_code_claims", "global_chat_messages", "chat_mutes",
            )
            for table in player_tables:
                if scope == "all":
                    await db.execute(f"DELETE FROM {table}")
                else:
                    await db.execute(f"DELETE FROM {table} WHERE telegram_id=$1", target_id)

            if scope == "all":
                await db.execute("""UPDATE players SET gold='G1000',xp=0,level=1,
                    is_banned=FALSE,is_deleted=FALSE,deleted_at=NULL,ban_reason='',ban_until=NULL,
                    warning_count=0,is_vip=FALSE,avatar='',profile_frame='',nickname_color='',
                    profile_prefix_item_id=NULL,profile_nickname_font='default',
                    profile_nickname_effect='',profile_decoration_item_id=NULL""")
                await db.execute("""UPDATE player_records SET gold_balance=1000,games_played=0,wins=0,
                    biggest_win=0,updated_at=NOW()""")
                await db.execute("UPDATE promo_codes SET used_count=0")
                await db.execute("""INSERT INTO admin_actions(admin_id,action,details)
                    VALUES($1,'accounts_reset_all',$2::jsonb)""",
                    admin_id, json.dumps({"accounts": len(target_ids), "preserved": ["telegram_id", "player_id", "admin_users", "identity"]}))
            else:
                await db.execute("""UPDATE players SET gold='G1000',xp=0,level=1,
                    is_banned=FALSE,is_deleted=FALSE,deleted_at=NULL,ban_reason='',ban_until=NULL,
                    warning_count=0,is_vip=FALSE,avatar='',profile_frame='',nickname_color='',
                    profile_prefix_item_id=NULL,profile_nickname_font='default',
                    profile_nickname_effect='',profile_decoration_item_id=NULL
                    WHERE telegram_id=$1""", target_id)
                await db.execute("""UPDATE player_records SET gold_balance=1000,games_played=0,wins=0,
                    biggest_win=0,updated_at=NOW() WHERE telegram_id=$1""", target_id)
                await db.execute("""UPDATE promo_codes SET used_count=(
                    SELECT COUNT(*) FROM promo_code_claims WHERE code_id=promo_codes.id)""")
                await db.execute("""INSERT INTO account_events(telegram_id,event,details)
                    VALUES($1,'account_reset',$2::jsonb)""",
                    target_id, json.dumps({"admin_id": admin_id}))
                await db.execute("""INSERT INTO admin_actions(admin_id,action,target_id,details)
                    VALUES($1,'account_reset',$2,$3::jsonb)""",
                    admin_id, target_id, json.dumps({"scope": "player"}))

    return {"success": True, "scope": scope, "accounts": len(target_ids),
        "message": ("Все аккаунты возвращены к начальному состоянию." if scope == "all" else "Аккаунт игрока возвращён к начальному состоянию.") +
        " Telegram-привязки и постоянные ID сохранены."}


@app.post("/api/activity")
async def activity_history(request: Request):
    body, telegram_id = await authenticated_user(request)
    category=str(body.get("category","all"))
    date_from=str(body.get("date_from",""))[:10] or None
    date_to=str(body.get("date_to",""))[:10] or None
    async with pool.acquire() as db:
        tx=await db.fetch("""SELECT kind AS category,amount::numeric AS amount,description,created_at
            FROM transactions WHERE telegram_id=$1 AND kind<>'game'
            AND ($2='all' OR ($2='purchases' AND kind IN ('market','purchase')) OR
                 ($2='spending' AND amount::numeric<0) OR ($2='credits' AND amount::numeric>0) OR
                 ($2='trades' AND kind='trade') OR ($2='auction' AND kind='auction'))
            AND ($3::date IS NULL OR created_at >= $3::date)
            AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            ORDER BY created_at DESC LIMIT 100""",telegram_id,category,date_from,date_to)
        games=await db.fetch("""SELECT 'game' AS category,net::numeric AS amount,
            CASE WHEN net::numeric>0 THEN 'Выигрыш · '||game ELSE 'Проигрыш · '||game END AS description,created_at
            FROM casino_games WHERE telegram_id=$1 AND
            ($2='all' OR ($2='wins' AND net::numeric>0) OR ($2='losses' AND net::numeric<0))
            AND ($3::date IS NULL OR created_at >= $3::date) AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            UNION ALL
            SELECT 'game',net::numeric,CASE WHEN net::numeric>0 THEN 'Выигрыш · Слоты' ELSE 'Проигрыш · Слоты' END,created_at
            FROM slot_games WHERE telegram_id=$1 AND
            ($2='all' OR ($2='wins' AND net::numeric>0) OR ($2='losses' AND net::numeric<0))
            AND ($3::date IS NULL OR created_at >= $3::date) AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            ORDER BY created_at DESC LIMIT 100""",telegram_id,category,date_from,date_to)
    items=[{"category":r["category"],"amount":int(r["amount"]),"description":r["description"],"created_at":r["created_at"].isoformat()} for r in list(tx)+list(games)]
    items.sort(key=lambda x:x["created_at"],reverse=True)
    return {"items":items[:150]}


@app.post("/api/promo/redeem")
async def redeem_promo(request: Request):
    body, telegram_id = await authenticated_user(request)
    code=str(body.get("code","")).strip().upper()[:40]
    if not code: raise HTTPException(400,"Введи промокод")
    async with pool.acquire() as db:
        async with db.transaction():
            promo=await db.fetchrow("SELECT * FROM promo_codes WHERE code=$1 AND enabled=TRUE AND (expires_at IS NULL OR expires_at>NOW()) FOR UPDATE",code)
            if not promo: raise HTTPException(404,"Промокод не найден или срок его действия истёк")
            if promo["max_uses"]>0 and promo["used_count"]>=promo["max_uses"]: raise HTTPException(409,"Лимит активаций промокода исчерпан")
            already=await db.fetchval("SELECT EXISTS(SELECT 1 FROM promo_code_claims WHERE code_id=$1 AND telegram_id=$2)",promo["id"],telegram_id)
            if already: raise HTTPException(409,"Ты уже активировал этот промокод")
            player=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
            amount=gold_to_int(promo["reward_gold"]); balance=gold_to_int(player["gold"])+amount
            await db.execute("INSERT INTO promo_code_claims(code_id,telegram_id) VALUES($1,$2)",promo["id"],telegram_id)
            await db.execute("UPDATE promo_codes SET used_count=used_count+1 WHERE id=$1",promo["id"])
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(balance),telegram_id)
            await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'promo',$2,$3,$4,$5)",telegram_id,str(amount),"G"+str(balance),"Промокод: "+code,"promo:"+str(promo["id"])+":"+str(telegram_id))
    return {"success":True,"amount":amount,"balance":str(balance),"message":"Промокод активирован!"}


@app.post("/api/admin/promos")
async def admin_promos(request: Request):
    body, admin_id=await require_owner(request)
    action=str(body.get("action","list"))
    async with pool.acquire() as db:
        if action=="save":
            promo_id=int(body.get("id",0) or 0)
            code=str(body.get("code","")).strip().upper()[:40]
            try: reward=int(body.get("reward_gold",0)); limit=int(body.get("max_uses",0))
            except (TypeError,ValueError): raise HTTPException(400,"Награда и лимит должны быть числами")
            if not code or not code.replace("_","").isalnum() or reward<=0 or limit<0: raise HTTPException(400,"Проверь код, награду и лимит")
            expires_raw=str(body.get("expires_at","")).strip()
            expires=datetime.fromisoformat(expires_raw.replace("Z","+00:00")) if expires_raw else None
            if expires and expires.tzinfo is None: expires=expires.replace(tzinfo=timezone.utc)
            if promo_id:
                await db.execute("UPDATE promo_codes SET code=$1,reward_gold=$2,max_uses=$3,expires_at=$4,enabled=$5 WHERE id=$6",code,str(reward),limit,expires,bool(body.get("enabled",True)),promo_id)
            else:
                await db.execute("INSERT INTO promo_codes(code,reward_gold,max_uses,expires_at) VALUES($1,$2,$3,$4)",code,str(reward),limit,expires)
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'promo_save',$2::jsonb)",admin_id,json.dumps({"code":code,"reward":reward,"max_uses":limit}))
        elif action=="toggle":
            promo_id=int(body.get("id",0))
            await db.execute("UPDATE promo_codes SET enabled=NOT enabled WHERE id=$1",promo_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id) VALUES($1,'promo_toggle',$2)",admin_id,promo_id)
        elif action=="delete":
            promo_id=int(body.get("id",0))
            await db.execute("DELETE FROM promo_code_claims WHERE code_id=$1",promo_id)
            await db.execute("DELETE FROM promo_codes WHERE id=$1",promo_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id) VALUES($1,'promo_delete',$2)",admin_id,promo_id)
        rows=await db.fetch("SELECT id,code,reward_gold,max_uses,used_count,enabled,expires_at FROM promo_codes ORDER BY id DESC")
    return {"promos":[{"id":r["id"],"code":r["code"],"reward_gold":str(gold_to_int(r["reward_gold"])),"max_uses":r["max_uses"],"used_count":r["used_count"],"enabled":r["enabled"],"expires_at":r["expires_at"].isoformat() if r["expires_at"] else None} for r in rows]}


@app.post("/api/daily-showcase")
async def daily_showcase(request: Request):
    _, telegram_id=await authenticated_user(request)
    async with pool.acquire() as db:
        async with db.transaction():
            day=await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
            chosen=await db.fetchval("SELECT item_id FROM daily_showcase_days WHERE show_date=$1",day)
            if chosen is None:
                count=await db.fetchval("SELECT COUNT(*) FROM market_items WHERE enabled=TRUE")
                if count:
                    offset=await db.fetchval("SELECT (EXTRACT(EPOCH FROM $1::date)::bigint / 86400) % $2",day,count)
                    candidate=await db.fetchval("SELECT id FROM market_items WHERE enabled=TRUE ORDER BY id OFFSET $1 LIMIT 1",int(offset))
                    if candidate is not None:
                        await db.execute("INSERT INTO daily_showcase_days(show_date,item_id) VALUES($1,$2) ON CONFLICT(show_date) DO NOTHING",day,candidate)
                        chosen=await db.fetchval("SELECT item_id FROM daily_showcase_days WHERE show_date=$1",day)
            row=await db.fetchrow("""SELECT id,name,description,price_gold,price_stars,rarity,item_type,effect_value,image_url,
                EXISTS(SELECT 1 FROM player_inventory i WHERE i.telegram_id=$2 AND i.item_id=market_items.id) AS owned
                FROM market_items WHERE id=$1""",chosen,telegram_id) if chosen else None
            if row:
                item={"id":row["id"],"name":row["name"],"description":row["description"],"price_gold":str(gold_to_int(row["price_gold"])),"price_stars":row["price_stars"],"rarity":row["rarity"],"type":row["item_type"],"effect_value":row["effect_value"],"image_url":row["image_url"],"owned":bool(row["owned"])}
            else:
                item=None
        leaders=await db.fetch("""WITH daily AS (
            SELECT telegram_id,SUM(net::numeric) AS net FROM (
                SELECT telegram_id,net,created_at FROM slot_games
                UNION ALL SELECT telegram_id,net,created_at FROM casino_games
            ) g WHERE created_at >= (NOW() AT TIME ZONE 'UTC')::date
            GROUP BY telegram_id HAVING COUNT(*)>0
        ) SELECT p.player_id,p.first_name,p.username,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,d.net,
          CASE WHEN p.telegram_id::text=$1 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE((SELECT string_agg(et.title,' · ' ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),COALESCE(mi.effect_value,'')) END AS prefix_value,
          CASE WHEN p.telegram_id::text=$1 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' ELSE COALESCE(mi.description,'') END AS prefix_description
          FROM daily d JOIN players p ON p.telegram_id=d.telegram_id
          LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
          LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
          WHERE p.is_deleted=FALSE ORDER BY d.net DESC LIMIT 3""",OWNER_TELEGRAM_ID)
    return {"item":item,"leaders":[{"id":r["player_id"],"name":r["first_name"] or r["username"] or "Игрок","prefix":r["prefix_value"] or "","prefix_description":r["prefix_description"] or "","nickname_color":r["nickname_color"] or "","nickname_font":r["profile_nickname_font"] or "default","nickname_effect":r["profile_nickname_effect"] or "","net":str(int(r["net"]))} for r in leaders],"refresh_at":"00:00 UTC"}


async def auction_settlement_loop():
    while True:
        try: await settle_expired_auctions()
        except Exception: log.exception("Auction settlement failed")
        await asyncio.sleep(30)


async def settle_expired_auctions():
    async with pool.acquire() as db:
        async with db.transaction():
            rows=await db.fetch("SELECT id,seller_id,item_id,current_bid,highest_bidder FROM auction_listings WHERE status='active' AND ends_at<=NOW() FOR UPDATE SKIP LOCKED")
            for r in rows:
                if r["highest_bidder"] and gold_to_int(r["current_bid"])>0:
                    amount=gold_to_int(r["current_bid"])
                    seller=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",r["seller_id"])
                    if seller:
                        bal=gold_to_int(seller["gold"])+amount
                        await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(bal),r["seller_id"])
                        await db.execute("UPDATE player_inventory SET telegram_id=$1 WHERE telegram_id=$2 AND item_id=$3",r["highest_bidder"],r["seller_id"],r["item_id"])
                        await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Продажа предмета на аукционе',$4)",r["seller_id"],str(amount),"G"+str(bal),"auction:seller:"+str(r["id"]))
                await db.execute("UPDATE auction_listings SET status='finished' WHERE id=$1",r["id"])


@app.post("/api/auction")
async def auction_api(request: Request):
    body,tid=await authenticated_user(request)
    action=str(body.get("action","list"))
    if action != "list":
        raise HTTPException(503, "Аукцион временно закрыт вместе с рынком")
    async with pool.acquire() as db:
        if action=="create":
            try: item_id=int(body.get("item_id",0)); start=int(body.get("starting_price",0)); hours=int(body.get("hours",24))
            except (TypeError,ValueError): raise HTTPException(400,"Проверь цену и срок")
            if start<10000 or not 1<=hours<=72: raise HTTPException(400,"Минимум 10 000 GOLD, срок 1–72 часа")
            async with db.transaction():
                item=await db.fetchrow("SELECT m.auctionable FROM market_items m JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2 FOR UPDATE",tid,item_id)
                if not item or not item["auctionable"]: raise HTTPException(403,"Предмет нельзя выставить на аукцион")
                locked=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1 AND status='active')
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=$1 OR requested_item_id=$1))""",item_id)
                if locked: raise HTTPException(409,"Предмет уже участвует в другой операции")
                await db.execute("INSERT INTO auction_listings(seller_id,item_id,starting_price,ends_at) VALUES($1,$2,$3,NOW()+($4::text||' hours')::interval)",tid,item_id,str(start),hours)
        elif action=="bid":
            try: lid=int(body.get("listing_id",0)); bid=int(body.get("bid",0))
            except (TypeError,ValueError): raise HTTPException(400,"Некорректная ставка")
            async with db.transaction():
                a=await db.fetchrow("SELECT * FROM auction_listings WHERE id=$1 AND status='active' FOR UPDATE",lid)
                if not a or a["ends_at"]<=datetime.now(timezone.utc): raise HTTPException(404,"Аукцион завершён")
                if a["seller_id"]==tid: raise HTTPException(400,"Нельзя делать ставку на свой предмет")
                already_owns=await db.fetchval("SELECT EXISTS(SELECT 1 FROM player_inventory WHERE telegram_id=$1 AND item_id=$2)",tid,a["item_id"])
                if already_owns: raise HTTPException(409,"У тебя уже есть этот предмет")
                minimum=max(gold_to_int(a["starting_price"]),gold_to_int(a["current_bid"])+1)
                if bid<minimum: raise HTTPException(400,"Минимальная ставка: "+str(minimum)+" GOLD")
                p=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",tid)
                if gold_to_int(p["gold"])<bid: raise HTTPException(400,"Недостаточно GOLD")
                bal=gold_to_int(p["gold"])-bid
                await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(bal),tid)
                await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Ставка на аукционе',$4)",tid,str(-bid),"G"+str(bal),"auction:bid:"+str(lid)+":"+str(tid)+":"+secrets.token_hex(4))
                if a["highest_bidder"]:
                    oldid=a["highest_bidder"]; oldbid=gold_to_int(a["current_bid"])
                    old=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",oldid)
                    if old:
                        oldbal=gold_to_int(old["gold"])+oldbid
                        await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(oldbal),oldid)
                        await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Возврат перебитой ставки',$4)",oldid,str(oldbid),"G"+str(oldbal),"auction:refund:"+str(lid)+":"+str(oldid)+":"+secrets.token_hex(4))
                await db.execute("UPDATE auction_listings SET current_bid=$1,highest_bidder=$2 WHERE id=$3",str(bid),tid,lid)
        elif action=="cancel":
            lid=int(body.get("listing_id",0))
            await db.execute("UPDATE auction_listings SET status='cancelled' WHERE id=$1 AND seller_id=$2 AND status='active' AND highest_bidder IS NULL",lid,tid)
        elif action!="list": raise HTTPException(400,"Неизвестное действие")
    await settle_expired_auctions()
    async with pool.acquire() as db:
        rows=await db.fetch("""SELECT a.id,a.item_id,a.starting_price,a.current_bid,a.highest_bidder,a.ends_at,m.name,m.rarity,m.image_url,
            p.player_id AS seller_player_id,p.first_name AS seller_name FROM auction_listings a
            JOIN market_items m ON m.id=a.item_id JOIN players p ON p.telegram_id=a.seller_id
            WHERE a.status='active' ORDER BY a.ends_at LIMIT 100""")
    balance=await pool.fetchval("SELECT gold FROM players WHERE telegram_id=$1",tid)
    return {"balance":str(gold_to_int(balance)),"auctions":[{"id":r["id"],"item_id":r["item_id"],"name":r["name"],"rarity":r["rarity"],"image_url":r["image_url"],
        "starting_price":gold_to_int(r["starting_price"]),"current_bid":gold_to_int(r["current_bid"]),
        "has_bid":bool(r["highest_bidder"]),"seller_id":r["seller_player_id"],"seller_name":r["seller_name"] or "Игрок",
        "ends_at":r["ends_at"].isoformat()} for r in rows]}


@app.post("/api/trades")
async def trades_api(request: Request):
    body,tid=await authenticated_user(request)
    action=str(body.get("action","list"))
    if action != "list":
        raise HTTPException(503, "Обмены временно закрыты вместе с рынком")
    async with pool.acquire() as db:
        if action=="create":
            try: to_id=int(body.get("to_player_id",0)); offered=int(body.get("offered_item_id",0)); requested=int(body.get("requested_item_id",0))
            except (TypeError,ValueError): raise HTTPException(400,"Проверь ID игрока и предметы")
            target=await db.fetchval("SELECT telegram_id FROM players WHERE player_id=$1 AND is_deleted=FALSE",to_id)
            if not target or target==tid: raise HTTPException(404,"Игрок не найден")
            async with db.transaction():
                valid=offered>0 and requested>0 and offered!=requested and await db.fetchval("SELECT COUNT(*)=2 AND COALESCE(BOOL_AND(tradable),FALSE) FROM market_items WHERE id=ANY($1::bigint[])",[offered,requested])
                if not valid:
                    raise HTTPException(400,"Один из выбранных предметов не разрешён для обмена")
                locked_rows=await db.fetch("SELECT telegram_id,item_id FROM player_inventory WHERE (telegram_id=$1 AND item_id=$2) OR (telegram_id=$3 AND item_id=$4) FOR UPDATE",tid,offered,target,requested)
                owned={(int(row["telegram_id"]),int(row["item_id"])) for row in locked_rows}
                if (int(tid),offered) not in owned or (int(target),requested) not in owned:
                    raise HTTPException(409,"Проверь: твой предмет и предмет игрока должны быть в их инвентарях")
                locked=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE status='active' AND item_id=ANY($1::bigint[]))
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=ANY($1::bigint[]) OR requested_item_id=ANY($1::bigint[])))""",[offered,requested])
                if locked: raise HTTPException(409,"Один из предметов уже участвует в сделке")
                await db.execute("INSERT INTO trade_offers(from_user,to_user,offered_item_id,requested_item_id) VALUES($1,$2,$3,$4)",tid,target,offered,requested)
        elif action=="accept":
            offer_id=int(body.get("offer_id",0))
            async with db.transaction():
                o=await db.fetchrow("SELECT * FROM trade_offers WHERE id=$1 AND to_user=$2 AND status='pending' FOR UPDATE",offer_id,tid)
                if not o: raise HTTPException(404,"Предложение не найдено")
                owned_rows=await db.fetch("SELECT telegram_id,item_id FROM player_inventory WHERE (telegram_id=$1 AND item_id=$2) OR (telegram_id=$3 AND item_id=$4) FOR UPDATE",o["from_user"],o["offered_item_id"],tid,o["requested_item_id"])
                if len(owned_rows)!=2: raise HTTPException(409,"Предмет больше не принадлежит участнику")
                item_ids=[o["offered_item_id"],o["requested_item_id"]]
                tradable=await db.fetchval("SELECT COUNT(*)=2 AND COALESCE(BOOL_AND(tradable),FALSE) FROM market_items WHERE id=ANY($1::bigint[])",item_ids)
                if not tradable: raise HTTPException(409,"Один из предметов больше нельзя обменивать")
                locked=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE status='active' AND item_id=ANY($1::bigint[]))
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND id<>$2 AND (offered_item_id=ANY($1::bigint[]) OR requested_item_id=ANY($1::bigint[])))""",item_ids,offer_id)
                if locked: raise HTTPException(409,"Один из предметов уже участвует в другой сделке")
                await db.execute("DELETE FROM player_inventory WHERE (telegram_id=$1 AND item_id=$2) OR (telegram_id=$3 AND item_id=$4)",o["from_user"],o["offered_item_id"],tid,o["requested_item_id"])
                await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2),($3,$4)",o["from_user"],o["requested_item_id"],tid,o["offered_item_id"])
                await db.execute("UPDATE trade_offers SET status='accepted',updated_at=NOW() WHERE id=$1",offer_id)
                await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'trade','0',(SELECT gold FROM players WHERE telegram_id=$1),'Обмен предметами',$2)",o["from_user"],"trade:"+str(offer_id)+":from")
                await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'trade','0',(SELECT gold FROM players WHERE telegram_id=$1),'Обмен предметами',$2)",tid,"trade:"+str(offer_id)+":to")
        elif action=="reject":
            await db.execute("UPDATE trade_offers SET status='rejected',updated_at=NOW() WHERE id=$1 AND to_user=$2 AND status='pending'",int(body.get("offer_id",0)),tid)
        elif action=="cancel":
            await db.execute("UPDATE trade_offers SET status='cancelled',updated_at=NOW() WHERE id=$1 AND from_user=$2 AND status='pending'",int(body.get("offer_id",0)),tid)
        elif action!="list": raise HTTPException(400,"Неизвестное действие")
    async with pool.acquire() as db:
        me=await db.fetchval("SELECT player_id FROM players WHERE telegram_id=$1",tid)
        rows=await db.fetch("""SELECT t.id,t.from_user,t.to_user,t.offered_item_id,t.requested_item_id,t.status,t.created_at,
            p1.player_id AS from_player,p1.first_name AS from_name,p2.player_id AS to_player,p2.first_name AS to_name,
            m1.name AS offered_name,m2.name AS requested_name FROM trade_offers t
            JOIN players p1 ON p1.telegram_id=t.from_user JOIN players p2 ON p2.telegram_id=t.to_user
            JOIN market_items m1 ON m1.id=t.offered_item_id JOIN market_items m2 ON m2.id=t.requested_item_id
            WHERE t.from_user=$1 OR t.to_user=$1 ORDER BY t.id DESC LIMIT 100""",tid)
    return {"offers":[{"id":r["id"],"from_player":r["from_player"],"from_name":r["from_name"] or "Игрок",
        "to_player":r["to_player"],"to_name":r["to_name"] or "Игрок","offered_item_id":r["offered_item_id"],
        "requested_item_id":r["requested_item_id"],"offered_name":r["offered_name"],"requested_name":r["requested_name"],
        "status":r["status"],"incoming":r["to_player"]==me,"created_at":r["created_at"].isoformat()} for r in rows]}


@app.post("/api/chat")
async def global_chat(request: Request):
    body,tid=await authenticated_user(request)
    action=str(body.get("action","list"))
    async with pool.acquire() as db:
        if action=="send":
            mute = await db.fetchrow("SELECT muted_until,reason FROM chat_mutes WHERE telegram_id=$1",tid)
            if mute and mute["muted_until"] > datetime.now(timezone.utc):
                remaining = max(1, int((mute["muted_until"]-datetime.now(timezone.utc)).total_seconds()/60))
                raise HTTPException(403,"Ты не можешь писать в чате. Осталось примерно "+str(remaining)+" мин. Причина: "+(mute["reason"] or "Нарушение правил"))
            message=str(body.get("message","")).strip()
            if not message or len(message)>400: raise HTTPException(400,"Сообщение должно содержать от 1 до 400 символов")
            last=await db.fetchval("SELECT created_at FROM global_chat_messages WHERE telegram_id=$1 ORDER BY id DESC LIMIT 1",tid)
            if last and (datetime.now(timezone.utc)-last).total_seconds()<2: raise HTTPException(429,"Подожди немного перед следующим сообщением")
            await db.execute("INSERT INTO global_chat_messages(telegram_id,message) VALUES($1,$2)",tid,message)
        rows=await db.fetch("""SELECT c.id,p.player_id,p.first_name,p.username,c.message,c.created_at,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,
            COALESCE((SELECT array_agg(et.title ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),ARRAY[]::text[]) AS task_titles,
            CASE WHEN p.telegram_id::text=$1 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE(mi.effect_value,'') END AS prefix_value,
            CASE WHEN p.telegram_id::text=$1 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' ELSE COALESCE(mi.description,'') END AS prefix_description
            FROM global_chat_messages c JOIN players p ON p.telegram_id=c.telegram_id
            LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
            LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
            WHERE p.is_deleted=FALSE ORDER BY c.id DESC LIMIT 50""",OWNER_TELEGRAM_ID)
        mute_state=await db.fetchrow("SELECT muted_until,reason FROM chat_mutes WHERE telegram_id=$1 AND muted_until>NOW()",tid)
    return {"muted_until":mute_state["muted_until"].isoformat() if mute_state else None,
        "messages":[{"id":r["id"],"player_id":r["player_id"],"name":r["first_name"] or r["username"] or "Игрок",
        "message":r["message"],"prefix":r["prefix_value"] or "","prefix_description":r["prefix_description"] or "","task_titles":r["task_titles"] or [],"nickname_color":r["nickname_color"] or "","nickname_font":r["profile_nickname_font"] or "default","nickname_effect":r["profile_nickname_effect"] or "", "created_at":r["created_at"].isoformat()} for r in reversed(rows)]}


@app.post("/api/presence")
async def update_presence(request: Request):
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        await db.execute("UPDATE players SET last_seen=NOW() WHERE telegram_id=$1 AND is_deleted=FALSE", telegram_id)
        online = await db.fetchval("SELECT COUNT(*) FROM players WHERE is_deleted=FALSE AND is_banned=FALSE AND last_seen > NOW() - INTERVAL '2 minutes'")
    return {"online": int(online or 0)}


@app.get("/api/config")
async def config():
    return {"name": "TOKYONIX PROJECT", "currency": "GOLD", "stage": "multi-game", "games": ["slots", "roulette", "blackjack", "dice", "coin", "crash"]}
                          AND next_price_change_at<=NOW()
                        ORDER BY next_price_change_at
                        FOR UPDATE SKIP LOCKED LIMIT 200""",
                        ["weapon_skin","knife_skin","glove_skin","charm","sticker"])
                    for item in due:
                        old_price = max(1, int(re.sub(r"[^0-9]", "", str(item["price_gold"]))))
                        base_price = max(1, int(re.sub(r"[^0-9]", "", str(item["base_price_gold"] or "0")) or old_price))
                        minimum = max(1, int(re.sub(r"[^0-9]", "", str(item["price_min_gold"] or "0")) or max(1, base_price // 2)))
                        maximum = max(minimum, int(re.sub(r"[^0-9]", "", str(item["price_max_gold"] or "0")) or base_price * 5 // 2))
                        # 90% of movements are 1–4%; occasional movements are 4–7%.
                        magnitude = rng.uniform(1.0, 4.0) if rng.randrange(100) < 90 else rng.uniform(4.0, 7.0)
                        direction = 1 if rng.randrange(2) == 1 else -1
                        delta = max(1, round(old_price * magnitude / 100))
                        new_price = min(maximum, max(minimum, old_price + direction * delta))
                        next_change_hours = rng.uniform(6.0, 12.0)
                        if new_price != old_price:
                            actual_percent = (new_price - old_price) * 100.0 / old_price
                            await db.execute("""UPDATE market_items
                                SET price_gold=$1,next_price_change_at=NOW()+($2::double precision*INTERVAL '1 hour'),
                                    price_updated_at=NOW(),updated_at=NOW()
                                WHERE id=$3""", str(new_price), next_change_hours, item["id"])
                            await db.execute("""INSERT INTO market_price_history
                                (item_id,old_price_gold,new_price_gold,change_percent,direction)
                                VALUES($1,$2,$3,$4,$5)""", item["id"], str(old_price), str(new_price),
                                round(actual_percent,4), "up" if new_price > old_price else "down")
                        else:
                            await db.execute("""UPDATE market_items
                                SET next_price_change_at=NOW()+($1::double precision*INTERVAL '1 hour')
                                WHERE id=$2""", next_change_hours, item["id"])
        except Exception:
            log.exception("Dynamic skin price update failed")
        await asyncio.sleep(60)

async def auction_settlement_loop():
    while True:
        try: await settle_expired_auctions()
        except Exception: log.exception("Auction settlement failed")
        await asyncio.sleep(30)


async def settle_expired_auctions():
    async with pool.acquire() as db:
        async with db.transaction():
            rows=await db.fetch("SELECT id,seller_id,item_id,current_bid,highest_bidder FROM auction_listings WHERE status='active' AND ends_at<=NOW() FOR UPDATE SKIP LOCKED")
            for r in rows:
                if r["highest_bidder"] and gold_to_int(r["current_bid"])>0:
                    amount=gold_to_int(r["current_bid"])
                    seller=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",r["seller_id"])
                    if seller:
                        bal=gold_to_int(seller["gold"])+amount
                        await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(bal),r["seller_id"])
                        await db.execute("UPDATE player_inventory SET telegram_id=$1 WHERE telegram_id=$2 AND item_id=$3",r["highest_bidder"],r["seller_id"],r["item_id"])
                        await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Продажа предмета на аукционе',$4)",r["seller_id"],str(amount),"G"+str(bal),"auction:seller:"+str(r["id"]))
                await db.execute("UPDATE auction_listings SET status='finished' WHERE id=$1",r["id"])


@app.post("/api/auction")
async def auction_api(request: Request):
    body,tid=await authenticated_user(request)
    action=str(body.get("action","list"))
    if action != "list":
        raise HTTPException(503, "Аукцион временно закрыт вместе с рынком")
    async with pool.acquire() as db:
        if action=="create":
            try: item_id=int(body.get("item_id",0)); start=int(body.get("starting_price",0)); hours=int(body.get("hours",24))
            except (TypeError,ValueError): raise HTTPException(400,"Проверь цену и срок")
            if start<10000 or not 1<=hours<=72: raise HTTPException(400,"Минимум 10 000 GOLD, срок 1–72 часа")
            async with db.transaction():
                item=await db.fetchrow("SELECT m.auctionable FROM market_items m JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2 FOR UPDATE",tid,item_id)
                if not item or not item["auctionable"]: raise HTTPException(403,"Предмет нельзя выставить на аукцион")
                locked=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1 AND status='active')
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=$1 OR requested_item_id=$1))""",item_id)
                if locked: raise HTTPException(409,"Предмет уже участвует в другой операции")
                await db.execute("INSERT INTO auction_listings(seller_id,item_id,starting_price,ends_at) VALUES($1,$2,$3,NOW()+($4::text||' hours')::interval)",tid,item_id,str(start),hours)
        elif action=="bid":
            try: lid=int(body.get("listing_id",0)); bid=int(body.get("bid",0))
            except (TypeError,ValueError): raise HTTPException(400,"Некорректная ставка")
            async with db.transaction():
                a=await db.fetchrow("SELECT * FROM auction_listings WHERE id=$1 AND status='active' FOR UPDATE",lid)
                if not a or a["ends_at"]<=datetime.now(timezone.utc): raise HTTPException(404,"Аукцион завершён")
                if a["seller_id"]==tid: raise HTTPException(400,"Нельзя делать ставку на свой предмет")
                already_owns=await db.fetchval("SELECT EXISTS(SELECT 1 FROM player_inventory WHERE telegram_id=$1 AND item_id=$2)",tid,a["item_id"])
                if already_owns: raise HTTPException(409,"У тебя уже есть этот предмет")
                minimum=max(gold_to_int(a["starting_price"]),gold_to_int(a["current_bid"])+1)
                if bid<minimum: raise HTTPException(400,"Минимальная ставка: "+str(minimum)+" GOLD")
                p=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",tid)
                if gold_to_int(p["gold"])<bid: raise HTTPException(400,"Недостаточно GOLD")
                bal=gold_to_int(p["gold"])-bid
                await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(bal),tid)
                await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Ставка на аукционе',$4)",tid,str(-bid),"G"+str(bal),"auction:bid:"+str(lid)+":"+str(tid)+":"+secrets.token_hex(4))
                if a["highest_bidder"]:
                    oldid=a["highest_bidder"]; oldbid=gold_to_int(a["current_bid"])
                    old=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",oldid)
                    if old:
                        oldbal=gold_to_int(old["gold"])+oldbid
                        await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(oldbal),oldid)
                        await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Возврат перебитой ставки',$4)",oldid,str(oldbid),"G"+str(oldbal),"auction:refund:"+str(lid)+":"+str(oldid)+":"+secrets.token_hex(4))
                await db.execute("UPDATE auction_listings SET current_bid=$1,highest_bidder=$2 WHERE id=$3",str(bid),tid,lid)
        elif action=="cancel":
            lid=int(body.get("listing_id",0))
            await db.execute("UPDATE auction_listings SET status='cancelled' WHERE id=$1 AND seller_id=$2 AND status='active' AND highest_bidder IS NULL",lid,tid)
        elif action!="list": raise HTTPException(400,"Неизвестное действие")
    await settle_expired_auctions()
    async with pool.acquire() as db:
        rows=await db.fetch("""SELECT a.id,a.item_id,a.starting_price,a.current_bid,a.highest_bidder,a.ends_at,m.name,m.rarity,m.image_url,
            p.player_id AS seller_player_id,p.first_name AS seller_name FROM auction_listings a
            JOIN market_items m ON m.id=a.item_id JOIN players p ON p.telegram_id=a.seller_id
            WHERE a.status='active' ORDER BY a.ends_at LIMIT 100""")
    balance=await pool.fetchval("SELECT gold FROM players WHERE telegram_id=$1",tid)
    return {"balance":str(gold_to_int(balance)),"auctions":[{"id":r["id"],"item_id":r["item_id"],"name":r["name"],"rarity":r["rarity"],"image_url":r["image_url"],
        "starting_price":gold_to_int(r["starting_price"]),"current_bid":gold_to_int(r["current_bid"]),
        "has_bid":bool(r["highest_bidder"]),"seller_id":r["seller_player_id"],"seller_name":r["seller_name"] or "Игрок",
        "ends_at":r["ends_at"].isoformat()} for r in rows]}


@app.post("/api/trades")
async def trades_api(request: Request):
    body,tid=await authenticated_user(request)
    action=str(body.get("action","list"))
    if action != "list":
        raise HTTPException(503, "Обмены временно закрыты вместе с рынком")
    async with pool.acquire() as db:
        if action=="create":
            try: to_id=int(body.get("to_player_id",0)); offered=int(body.get("offered_item_id",0)); requested=int(body.get("requested_item_id",0))
            except (TypeError,ValueError): raise HTTPException(400,"Проверь ID игрока и предметы")
            target=await db.fetchval("SELECT telegram_id FROM players WHERE player_id=$1 AND is_deleted=FALSE",to_id)
            if not target or target==tid: raise HTTPException(404,"Игрок не найден")
            async with db.transaction():
                valid=offered>0 and requested>0 and offered!=requested and await db.fetchval("SELECT COUNT(*)=2 AND COALESCE(BOOL_AND(tradable),FALSE) FROM market_items WHERE id=ANY($1::bigint[])",[offered,requested])
                if not valid:
                    raise HTTPException(400,"Один из выбранных предметов не разрешён для обмена")
                locked_rows=await db.fetch("SELECT telegram_id,item_id FROM player_inventory WHERE (telegram_id=$1 AND item_id=$2) OR (telegram_id=$3 AND item_id=$4) FOR UPDATE",tid,offered,target,requested)
                owned={(int(row["telegram_id"]),int(row["item_id"])) for row in locked_rows}
                if (int(tid),offered) not in owned or (int(target),requested) not in owned:
                    raise HTTPException(409,"Проверь: твой предмет и предмет игрока должны быть в их инвентарях")
                locked=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE status='active' AND item_id=ANY($1::bigint[]))
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=ANY($1::bigint[]) OR requested_item_id=ANY($1::bigint[])))""",[offered,requested])
                if locked: raise HTTPException(409,"Один из предметов уже участвует в сделке")
                await db.execute("INSERT INTO trade_offers(from_user,to_user,offered_item_id,requested_item_id) VALUES($1,$2,$3,$4)",tid,target,offered,requested)
        elif action=="accept":
            offer_id=int(body.get("offer_id",0))
            async with db.transaction():
                o=await db.fetchrow("SELECT * FROM trade_offers WHERE id=$1 AND to_user=$2 AND status='pending' FOR UPDATE",offer_id,tid)
                if not o: raise HTTPException(404,"Предложение не найдено")
                owned_rows=await db.fetch("SELECT telegram_id,item_id FROM player_inventory WHERE (telegram_id=$1 AND item_id=$2) OR (telegram_id=$3 AND item_id=$4) FOR UPDATE",o["from_user"],o["offered_item_id"],tid,o["requested_item_id"])
                if len(owned_rows)!=2: raise HTTPException(409,"Предмет больше не принадлежит участнику")
                item_ids=[o["offered_item_id"],o["requested_item_id"]]
                tradable=await db.fetchval("SELECT COUNT(*)=2 AND COALESCE(BOOL_AND(tradable),FALSE) FROM market_items WHERE id=ANY($1::bigint[])",item_ids)
                if not tradable: raise HTTPException(409,"Один из предметов больше нельзя обменивать")
                locked=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE status='active' AND item_id=ANY($1::bigint[]))
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND id<>$2 AND (offered_item_id=ANY($1::bigint[]) OR requested_item_id=ANY($1::bigint[])))""",item_ids,offer_id)
                if locked: raise HTTPException(409,"Один из предметов уже участвует в другой сделке")
                await db.execute("DELETE FROM player_inventory WHERE (telegram_id=$1 AND item_id=$2) OR (telegram_id=$3 AND item_id=$4)",o["from_user"],o["offered_item_id"],tid,o["requested_item_id"])
                await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2),($3,$4)",o["from_user"],o["requested_item_id"],tid,o["offered_item_id"])
                await db.execute("UPDATE trade_offers SET status='accepted',updated_at=NOW() WHERE id=$1",offer_id)
                await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'trade','0',(SELECT gold FROM players WHERE telegram_id=$1),'Обмен предметами',$2)",o["from_user"],"trade:"+str(offer_id)+":from")
                await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'trade','0',(SELECT gold FROM players WHERE telegram_id=$1),'Обмен предметами',$2)",tid,"trade:"+str(offer_id)+":to")
        elif action=="reject":
            await db.execute("UPDATE trade_offers SET status='rejected',updated_at=NOW() WHERE id=$1 AND to_user=$2 AND status='pending'",int(body.get("offer_id",0)),tid)
        elif action=="cancel":
            await db.execute("UPDATE trade_offers SET status='cancelled',updated_at=NOW() WHERE id=$1 AND from_user=$2 AND status='pending'",int(body.get("offer_id",0)),tid)
        elif action!="list": raise HTTPException(400,"Неизвестное действие")
    async with pool.acquire() as db:
        me=await db.fetchval("SELECT player_id FROM players WHERE telegram_id=$1",tid)
        rows=await db.fetch("""SELECT t.id,t.from_user,t.to_user,t.offered_item_id,t.requested_item_id,t.status,t.created_at,
            p1.player_id AS from_player,p1.first_name AS from_name,p2.player_id AS to_player,p2.first_name AS to_name,
            m1.name AS offered_name,m2.name AS requested_name FROM trade_offers t
            JOIN players p1 ON p1.telegram_id=t.from_user JOIN players p2 ON p2.telegram_id=t.to_user
            JOIN market_items m1 ON m1.id=t.offered_item_id JOIN market_items m2 ON m2.id=t.requested_item_id
            WHERE t.from_user=$1 OR t.to_user=$1 ORDER BY t.id DESC LIMIT 100""",tid)
    return {"offers":[{"id":r["id"],"from_player":r["from_player"],"from_name":r["from_name"] or "Игрок",
        "to_player":r["to_player"],"to_name":r["to_name"] or "Игрок","offered_item_id":r["offered_item_id"],
        "requested_item_id":r["requested_item_id"],"offered_name":r["offered_name"],"requested_name":r["requested_name"],
        "status":r["status"],"incoming":r["to_player"]==me,"created_at":r["created_at"].isoformat()} for r in rows]}


@app.post("/api/chat")
async def global_chat(request: Request):
    body,tid=await authenticated_user(request)
    action=str(body.get("action","list"))
    async with pool.acquire() as db:
        if action=="send":
            mute = await db.fetchrow("SELECT muted_until,reason FROM chat_mutes WHERE telegram_id=$1",tid)
            if mute and mute["muted_until"] > datetime.now(timezone.utc):
                remaining = max(1, int((mute["muted_until"]-datetime.now(timezone.utc)).total_seconds()/60))
                raise HTTPException(403,"Ты не можешь писать в чате. Осталось примерно "+str(remaining)+" мин. Причина: "+(mute["reason"] or "Нарушение правил"))
            message=str(body.get("message","")).strip()
            if not message or len(message)>400: raise HTTPException(400,"Сообщение должно содержать от 1 до 400 символов")
            last=await db.fetchval("SELECT created_at FROM global_chat_messages WHERE telegram_id=$1 ORDER BY id DESC LIMIT 1",tid)
            if last and (datetime.now(timezone.utc)-last).total_seconds()<2: raise HTTPException(429,"Подожди немного перед следующим сообщением")
            await db.execute("INSERT INTO global_chat_messages(telegram_id,message) VALUES($1,$2)",tid,message)
        rows=await db.fetch("""SELECT c.id,p.player_id,p.first_name,p.username,c.message,c.created_at,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,
            COALESCE((SELECT array_agg(et.title ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),ARRAY[]::text[]) AS task_titles,
            CASE WHEN p.telegram_id::text=$1 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE(mi.effect_value,'') END AS prefix_value,
            CASE WHEN p.telegram_id::text=$1 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' ELSE COALESCE(mi.description,'') END AS prefix_description
            FROM global_chat_messages c JOIN players p ON p.telegram_id=c.telegram_id
            LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
            LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
            WHERE p.is_deleted=FALSE ORDER BY c.id DESC LIMIT 50""",OWNER_TELEGRAM_ID)
        mute_state=await db.fetchrow("SELECT muted_until,reason FROM chat_mutes WHERE telegram_id=$1 AND muted_until>NOW()",tid)
    return {"muted_until":mute_state["muted_until"].isoformat() if mute_state else None,
        "messages":[{"id":r["id"],"player_id":r["player_id"],"name":r["first_name"] or r["username"] or "Игрок",
        "message":r["message"],"prefix":r["prefix_value"] or "","prefix_description":r["prefix_description"] or "","task_titles":r["task_titles"] or [],"nickname_color":r["nickname_color"] or "","nickname_font":r["profile_nickname_font"] or "default","nickname_effect":r["profile_nickname_effect"] or "", "created_at":r["created_at"].isoformat()} for r in reversed(rows)]}


@app.post("/api/presence")
async def update_presence(request: Request):
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        await db.execute("UPDATE players SET last_seen=NOW() WHERE telegram_id=$1 AND is_deleted=FALSE", telegram_id)
        online = await db.fetchval("SELECT COUNT(*) FROM players WHERE is_deleted=FALSE AND is_banned=FALSE AND last_seen > NOW() - INTERVAL '2 minutes'")
    return {"online": int(online or 0)}


@app.get("/api/config")
async def config():
    return {"name": "TOKYONIX PROJECT", "currency": "GOLD", "stage": "multi-game", "games": ["slots", "roulette", "blackjack", "dice", "coin", "crash"]}
              AND (base_price_gold='0' OR next_price_change_at IS NULL)""")
        await db.execute("""DO $market_migration$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM runtime_settings WHERE key='market_trade_auction_defaults_v1') THEN
                UPDATE market_items SET auctionable=TRUE,tradable=TRUE;
                INSERT INTO runtime_settings(key,value) VALUES('market_trade_auction_defaults_v1','done')
                ON CONFLICT(key) DO NOTHING;
            END IF;
        END $market_migration$""")
        await db.execute("""CREATE TABLE IF NOT EXISTS auction_listings (
            id BIGSERIAL PRIMARY KEY, seller_id BIGINT NOT NULL, item_id BIGINT NOT NULL REFERENCES market_items(id),
            starting_price TEXT NOT NULL, current_bid TEXT NOT NULL DEFAULT '0', highest_bidder BIGINT,
            ends_at TIMESTAMPTZ NOT NULL, status TEXT NOT NULL DEFAULT 'active', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS trade_offers (
            id BIGSERIAL PRIMARY KEY, from_user BIGINT NOT NULL, to_user BIGINT NOT NULL,
            offered_item_id BIGINT NOT NULL REFERENCES market_items(id), requested_item_id BIGINT NOT NULL REFERENCES market_items(id),
            status TEXT NOT NULL DEFAULT 'pending', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS global_chat_messages (
            id BIGSERIAL PRIMARY KEY, telegram_id BIGINT NOT NULL, message TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS chat_mutes (
            telegram_id BIGINT PRIMARY KEY, muted_by BIGINT NOT NULL, reason TEXT NOT NULL DEFAULT '',
            muted_until TIMESTAMPTZ NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("CREATE INDEX IF NOT EXISTS auction_active_idx ON auction_listings(status,ends_at)")
        await db.execute("CREATE INDEX IF NOT EXISTS global_chat_recent_idx ON global_chat_messages(id DESC)")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS effect_value TEXT NOT NULL DEFAULT ''")
        await db.execute("UPDATE market_items SET item_type='decoration' WHERE item_type='avatar'")
        await db.execute("""CREATE TABLE IF NOT EXISTS player_inventory (
            telegram_id BIGINT NOT NULL, item_id BIGINT NOT NULL REFERENCES market_items(id) ON DELETE CASCADE,
            acquired_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY(telegram_id,item_id))""")
        await db.execute("CREATE INDEX IF NOT EXISTS player_inventory_user_idx ON player_inventory(telegram_id)")
        await db.execute("""CREATE TABLE IF NOT EXISTS player_equipped_case_items (
            telegram_id BIGINT NOT NULL, item_id BIGINT NOT NULL REFERENCES market_items(id) ON DELETE CASCADE,
            item_type TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY(telegram_id,item_type))""")
        await db.execute("""CREATE TABLE IF NOT EXISTS case_openings (
            id BIGSERIAL PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
            telegram_id BIGINT NOT NULL, case_id TEXT NOT NULL,
            paid_gold NUMERIC NOT NULL, item_id BIGINT REFERENCES market_items(id),
            result_json JSONB NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("CREATE INDEX IF NOT EXISTS case_openings_user_idx ON case_openings(telegram_id,created_at DESC)")
        await db.execute("""CREATE TABLE IF NOT EXISTS player_records (
            telegram_id BIGINT PRIMARY KEY, gold_balance NUMERIC NOT NULL DEFAULT 0,
            games_played BIGINT NOT NULL DEFAULT 0, wins BIGINT NOT NULL DEFAULT 0,
            biggest_win NUMERIC NOT NULL DEFAULT 0, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS daily_showcase_days (
            show_date DATE PRIMARY KEY, item_id BIGINT NOT NULL REFERENCES market_items(id),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE OR REPLACE FUNCTION tokyonix_sync_gold_record() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN
                INSERT INTO player_records(telegram_id,gold_balance) VALUES(NEW.telegram_id,substring(NEW.gold from 2)::numeric)
                ON CONFLICT(telegram_id) DO UPDATE SET gold_balance=EXCLUDED.gold_balance,updated_at=NOW();
                RETURN NEW;
            END;'""")
        await db.execute("DROP TRIGGER IF EXISTS players_gold_record_sync ON players")
        await db.execute("CREATE TRIGGER players_gold_record_sync AFTER INSERT OR UPDATE OF gold ON players FOR EACH ROW EXECUTE FUNCTION tokyonix_sync_gold_record()")
        await db.execute("""CREATE TABLE IF NOT EXISTS promo_codes (
            id BIGSERIAL PRIMARY KEY, code TEXT NOT NULL UNIQUE, reward_gold TEXT NOT NULL,
            max_uses INTEGER NOT NULL DEFAULT 0, used_count INTEGER NOT NULL DEFAULT 0,
            enabled BOOLEAN NOT NULL DEFAULT TRUE, expires_at TIMESTAMPTZ,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS promo_code_claims (
            code_id BIGINT NOT NULL REFERENCES promo_codes(id), telegram_id BIGINT NOT NULL,
            claimed_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY(code_id,telegram_id))""")
        await db.execute("""CREATE TABLE IF NOT EXISTS account_events (
            id BIGSERIAL PRIMARY KEY, telegram_id BIGINT NOT NULL, event TEXT NOT NULL,
            details JSONB NOT NULL DEFAULT '{}'::jsonb, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""INSERT INTO market_items
            (name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value)
            SELECT v.name,v.description,v.price_gold,v.price_stars,v.rarity,TRUE,v.item_type,v.effect_value
            FROM (VALUES
                ('Золотая корона','Аватар для тех, кто играет по-крупному.','25000',0,'Редкий','avatar','👑'),
                ('Джекпот','Игровой автомат в твоём профиле.','15000',0,'Необычный','avatar','🎰'),
                ('Аметистовая рамка','Фиолетовая рамка профиля.','20000',0,'Редкий','frame','#a65cff'),
                ('Золотая рамка','Золотое оформление профиля.','50000',0,'Эпический','frame','#f2c56b'),
                ('Ледяной ник','Холодный голубой цвет ника.','12000',0,'Необычный','nickname_color','#8fe4ff'),
                ('Рубиновый ник','Яркий рубиновый цвет ника.','12000',0,'Необычный','nickname_color','#ff6688')
            ) AS v(name,description,price_gold,price_stars,rarity,item_type,effect_value)
            WHERE NOT EXISTS (SELECT 1 FROM market_items)""")
        await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,auctionable,tradable)
            SELECT v.name,v.description,v.price_gold,0,v.rarity,TRUE,v.item_type,v.effect_value,FALSE,FALSE
            FROM (VALUES
                ('Префикс · Новичок','Стартовый статус.','500000','Обычный','prefix','[NEW]'),
                ('Префикс · Игрок','Для тех, кто уже освоился.','2000000','Необычный','prefix','[PLAYER]'),
                ('Префикс · Ветеран','Знак большого игрового опыта.','10000000','Редкий','prefix','[VETERAN]'),
                ('Префикс · Элитный','Статус для серьёзных игроков.','50000000','Эпический','prefix','[ELITE]'),
                ('Префикс · Легенда','Редкий статус легендарного игрока.','250000000','Легендарный','prefix','[LEGEND]'),
                ('Префикс · Титан','Для крупных победителей.','1000000000','Легендарный','prefix','[TITAN]'),
                ('Префикс · Император','Высший статус рынка.','10000000000','Мифический','prefix','[EMPEROR]'),
                ('Префикс · Повелитель','Статус почти недостижимого уровня.','100000000000','Мифический','prefix','[OVERLORD]'),
                ('Префикс · Абсолют','Префикс для самых состоятельных.','1000000000000','Эксклюзивный','prefix','[ABSOLUTE]'),
                ('Префикс · Трансцендент','Эксклюзивный статус.','10000000000000','Эксклюзивный','prefix','[TRANSCENDENT]'),
                ('Префикс · Вечность','Максимальный уровень статуса.','100000000000000','Уникальный','prefix','[ETERNAL]'),
                ('Обсидиановая рамка','Тёмная рамка с обсидиановым оттенком.','85000','Эпический','frame','#55446f'),
                ('Аура победителя','Золотой эффект ника.','125000','Эпический','nickname_effect','gold'),
                ('Пламенный ник','Огненный эффект ника.','175000','Легендарный','nickname_effect','fire'),
                ('Кристалл удачи','Коллекционный символ удачи.','65000','Редкий','collectible','💠'),
                ('Золотой жетон','Коллекционный жетон TOKYONIX.','250000','Эпический','collectible','🪙')
            ) AS v(name,description,price_gold,rarity,item_type,effect_value)
            WHERE NOT EXISTS (SELECT 1 FROM market_items m WHERE m.name=v.name)""")
        await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,auctionable,tradable)
            SELECT 'Префикс · Администратор','Служебный префикс администратора TOKYONIX PROJECT. Выдаётся только владельцем.',0,0,'Эксклюзивный',FALSE,'prefix','[ADMIN]',FALSE,FALSE
            WHERE NOT EXISTS(SELECT 1 FROM market_items WHERE name='Префикс · Администратор')""")
        await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,auctionable,tradable)
            SELECT 'Префикс · Разработчик','Постоянный служебный статус создателя TOKYONIX PROJECT.',0,0,'Уникальный',FALSE,'prefix','[DEVELOPER]',FALSE,FALSE
            WHERE NOT EXISTS(SELECT 1 FROM market_items WHERE name='Префикс · Разработчик')""")
        await db.execute("UPDATE market_items SET item_type='prefix',effect_value='[ADMIN]',enabled=FALSE,tradable=FALSE,auctionable=FALSE WHERE name='Префикс · Администратор'")
        await db.execute("UPDATE market_items SET item_type='prefix',effect_value='[DEVELOPER]',enabled=FALSE,tradable=FALSE,auctionable=FALSE WHERE name='Префикс · Разработчик'")
        await db.execute("UPDATE market_items SET enabled=FALSE,auctionable=FALSE,tradable=FALSE WHERE name IN ('Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд','Ледяной ник')")
        await db.execute("DELETE FROM player_inventory WHERE item_id IN (SELECT id FROM market_items WHERE name IN ('Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд','Ледяной ник'))")
        await db.execute("UPDATE players SET nickname_color=CASE WHEN nickname_color='#58d9ff' THEN '' ELSE nickname_color END,profile_nickname_effect=CASE WHEN profile_nickname_effect='ice' THEN '' ELSE profile_nickname_effect END,profile_prefix_item_id=CASE WHEN profile_prefix_item_id IN (SELECT id FROM market_items WHERE name IN ('Префикс · Новичок')) THEN NULL ELSE profile_prefix_item_id END")
        await db.execute("UPDATE market_items SET item_type='nickname_color' WHERE item_type='nickname_effect'")
        await db.execute("""INSERT INTO player_inventory(telegram_id,item_id)
            SELECT au.telegram_id,mi.id FROM admin_users au CROSS JOIN market_items mi
            WHERE mi.name='Префикс · Администратор' ON CONFLICT DO NOTHING""")
        await db.execute("""UPDATE players SET is_admin=TRUE,
            profile_prefix_item_id=(SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1)
            WHERE telegram_id IN (SELECT telegram_id FROM admin_users)""")
        await db.execute("""UPDATE players SET profile_prefix_item_id=(SELECT id FROM market_items WHERE name='Префикс · Разработчик' ORDER BY id LIMIT 1)
            WHERE telegram_id::text=$1""",OWNER_TELEGRAM_ID)
        await db.execute("UPDATE market_items SET enabled=FALSE WHERE item_type IN ('avatar','decoration')")
        await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,auctionable,tradable)
            SELECT v.name,v.description,v.price_gold,0,v.rarity,TRUE,v.item_type,v.effect_value,FALSE,FALSE
            FROM (VALUES
                ('Рамка · Аметистовый ореол','Глубокая фиолетовая рамка с мягким свечением.','145000','Редкий','frame','#a65cff'),
                ('Рамка · Изумрудный контур','Изумрудная окантовка профиля.','185000','Эпический','frame','#42e6a4'),
                ('Рамка · Рубиновый контур','Насыщенная рубиновая рамка.','210000','Эпический','frame','#ff496c'),
                ('Рамка · Лунное серебро','Холодное серебряное сияние.','260000','Эпический','frame','#d8e6ff'),
                ('Рамка · Королевское золото','Золотая рамка высокого статуса.','390000','Легендарный','frame','#f5c85b'),
                ('Рамка · Космическая пыль','Космический фиолетово-синий оттенок.','450000','Легендарный','frame','#8e8bff'),
                ('Рамка · Северное сияние','Переливы северного сияния.','520000','Легендарный','frame','#65f0d0'),
                ('Рамка · Чёрный бриллиант','Почти чёрная рамка с холодным блеском.','680000','Мифический','frame','#9da7c5'),
                ('Рамка · Императорская','Редкая императорская отделка профиля.','950000','Мифический','frame','#ffcf70'),
                ('Цвет ника · Лазурь','Чистый лазурный цвет текста ника.','45000','Обычный','nickname_color','#58d9ff'),
                ('Цвет ника · Мята','Свежий мятный оттенок.','45000','Обычный','nickname_color','#62efbd'),
                ('Цвет ника · Лаванда','Мягкий лавандовый цвет.','55000','Необычный','nickname_color','#bd9aff'),
                ('Цвет ника · Рубин','Глубокий рубиновый оттенок.','75000','Редкий','nickname_color','#ff5577'),
                ('Цвет ника · Янтарь','Тёплый янтарный цвет.','75000','Редкий','nickname_color','#ffb347'),
                ('Эффект ника · Золото','Градиентный золотой эффект текста.','180000','Эпический','nickname_color','gold'),
                ('Эффект ника · Пламя','Огненный градиент ника.','240000','Легендарный','nickname_color','fire'),
                ('Эффект ника · Лёд','Ледяной градиент ника.','240000','Легендарный','nickname_color','ice'),
                ('Эффект ника · Неон','Яркий неоновый градиент.','290000','Легендарный','nickname_color','neon'),
                ('Эффект ника · Радуга','Многоцветный переливающийся эффект.','420000','Мифический','nickname_color','rainbow'),
                ('Эффект ника · Изумруд','Глубокий изумрудный градиент с ярким зелёным свечением.','330000','Эпический','nickname_color','emerald'),
                ('Эффект ника · Аметист','Насыщенный фиолетовый градиент с мягким сиянием.','350000','Эпический','nickname_color','violet'),
                ('Эффект ника · Кровавый рубин','Контрастный ало-красный градиент.','370000','Легендарный','nickname_color','crimson'),
                ('Эффект ника · Океан','Холодный бирюзово-синий градиент.','390000','Легендарный','nickname_color','ocean'),
                ('Эффект ника · Аврора','Переливы зелёного, бирюзового и лавандового.','480000','Легендарный','nickname_color','aurora'),
                ('Эффект ника · Серебро','Светлый металлический серебряный градиент.','520000','Мифический','nickname_color','silver'),
                ('Эффект ника · Токсин','Кислотный лаймово-зелёный градиент.','560000','Мифический','nickname_color','toxic'),
                ('Эффект ника · Закат','Тёплый градиент от янтарного до фиолетового.','590000','Эксклюзивный','nickname_color','sunset'),
                ('Предмет · Слиток TOKYONIX','Коллекционный золотой слиток.','95000','Необычный','collectible','🪙'),
                ('Предмет · Кристалл удачи','Кристалл, символизирующий удачу.','125000','Редкий','collectible','💎'),
                ('Предмет · Руна фортуны','Редкая руна казино.','165000','Редкий','collectible','ᛟ'),
                ('Предмет · Карта джокера','Коллекционная карта джокера.','185000','Эпический','collectible','🃏'),
                ('Предмет · Королевский кубок','Трофей за крупные победы.','240000','Эпический','collectible','🏆'),
                ('Предмет · Звезда удачи','Сияющая коллекционная звезда.','275000','Эпический','collectible','🌟'),
                ('Предмет · Драгоценный рубин','Редкий красный самоцвет.','320000','Легендарный','collectible','🔴'),
                ('Предмет · Лунный артефакт','Артефакт с загадочной историей.','390000','Легендарный','collectible','🌙'),
                ('Предмет · Золотая маска','Коллекционная маска победителя.','450000','Легендарный','collectible','🎭'),
                ('Предмет · Печать императора','Знак высшего игрового статуса.','650000','Мифический','collectible','🔱'),
                ('Предмет · Сердце казино','Редкий символ TOKYONIX.','780000','Мифический','collectible','❤️‍🔥'),
                ('Префикс · Стратег','Префикс для расчётливых игроков.','850000','Эпический','prefix','[STRATEGIST]'),
                ('Префикс · Хищник','Для игроков, которые идут за победой.','1600000','Эпический','prefix','[PREDATOR]'),
                ('Префикс · Феникс','Символ возвращения после поражения.','3200000','Легендарный','prefix','[PHOENIX]'),
                ('Префикс · Аристократ','Статус сдержанной роскоши.','8500000','Легендарный','prefix','[NOBLE]'),
                ('Префикс · Мастер','Для настоящих мастеров игры.','25000000','Мифический','prefix','[MASTER]')
            ) AS v(name,description,price_gold,rarity,item_type,effect_value)
            WHERE NOT EXISTS(SELECT 1 FROM market_items m WHERE m.name=v.name)""")
        # Retire old cosmetic catalogue entries without touching player ownership or transaction records.
        await db.execute("""UPDATE market_items SET enabled=FALSE,updated_at=NOW()
            WHERE name IN ('Золотая корона','Джекпот','Аметистовая рамка','Золотая рамка','Ледяной ник','Рубиновый ник','Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд','Рамка · Императорская')""")
        # Retire the previous cosmetic catalog (55 legacy entries): keep only the unified
        # Standoff 2 case drops; participant prefixes are now earned through progress. Existing ownership/history rows stay intact.
        await db.execute("""UPDATE market_items SET enabled=FALSE,auctionable=FALSE,tradable=FALSE,updated_at=NOW()
            WHERE item_type NOT IN ('weapon_skin','knife_skin','glove_skin','charm','sticker')""")
        for key, value in {
            "daily_reward": "1000", "min_bet": "10", "max_bet": "1000000000",
            "stars_rate": "10000", "game_slots_enabled": "true",
            "game_roulette_enabled": "true", "game_blackjack_enabled": "true",
            "game_dice_enabled": "true", "game_coin_enabled": "true", "game_crash_enabled": "true", "market_enabled": "true"
        }.items():
            await db.execute("INSERT INTO runtime_settings(key,value) VALUES($1,$2) ON CONFLICT(key) DO NOTHING", key, value)
    await migrate_legacy_sqlite()

    # Permanently remove the retired casino cosmetics after legacy SQLite import.
    # Only Standoff 2 skins and the two reserved staff prefixes remain as market items.
    allowed_item_types = ("weapon_skin", "knife_skin", "glove_skin", "charm", "sticker")
    reserved_prefix_names = ("Префикс · Разработчик", "Префикс · Администратор")
    async with pool.acquire() as db:
        async with db.transaction():
            legacy_ids = """SELECT id FROM market_items
                WHERE COALESCE(item_type,'') NOT IN ('weapon_skin','knife_skin','glove_skin','charm','sticker')
                  AND name NOT IN ('Префикс · Разработчик','Префикс · Администратор')"""
            await db.execute(f"DELETE FROM auction_listings WHERE item_id IN ({legacy_ids})")
            await db.execute(f"DELETE FROM trade_offers WHERE offered_item_id IN ({legacy_ids}) OR requested_item_id IN ({legacy_ids})")
            await db.execute(f"DELETE FROM daily_showcase_days WHERE item_id IN ({legacy_ids})")
            await db.execute(f"UPDATE case_openings SET item_id=NULL WHERE item_id IN ({legacy_ids})")
            await db.execute(f"DELETE FROM player_equipped_case_items WHERE item_id IN ({legacy_ids})")
            await db.execute(f"DELETE FROM player_inventory WHERE item_id IN ({legacy_ids})")
            await db.execute(f"""UPDATE players SET
                profile_prefix_item_id=CASE WHEN profile_prefix_item_id IN ({legacy_ids}) THEN NULL ELSE profile_prefix_item_id END,
                profile_decoration_item_id=CASE WHEN profile_decoration_item_id IN ({legacy_ids}) THEN NULL ELSE profile_decoration_item_id END,
                avatar='',profile_frame='',nickname_color='',profile_nickname_effect=''""")
            await db.execute(f"DELETE FROM market_items WHERE id IN ({legacy_ids})")
            await db.execute("""UPDATE market_items SET enabled=FALSE,auctionable=FALSE,tradable=FALSE
                WHERE name IN ('Префикс · Разработчик','Префикс · Администратор')""")
    # Remove legacy Fandom drops from case pools. Keep referenced rows only as disabled
    # historical records so existing inventory/auction/trade history remains intact. Keep referenced rows only as disabled
    # historical records so existing inventory/auction/trade history remains intact.
    legacy_asset = "(description ILIKE '%Fandom%' OR image_url LIKE '/static/next-engine/skins/%')"
    async with pool.acquire() as db:
        await db.execute(f"""UPDATE market_items m SET enabled=FALSE,auctionable=FALSE,tradable=FALSE,updated_at=NOW()
            WHERE {legacy_asset} AND (
                EXISTS(SELECT 1 FROM player_inventory i WHERE i.item_id=m.id)
                OR EXISTS(SELECT 1 FROM player_equipped_case_items ei WHERE ei.item_id=m.id)
                OR EXISTS(SELECT 1 FROM daily_showcase_days d WHERE d.item_id=m.id)
                OR EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id)
                OR EXISTS(SELECT 1 FROM trade_offers t WHERE t.offered_item_id=m.id OR t.requested_item_id=m.id)
            )""")
        await db.execute(f"""DELETE FROM market_items m WHERE {legacy_asset} AND NOT (
                EXISTS(SELECT 1 FROM player_inventory i WHERE i.item_id=m.id)
                OR EXISTS(SELECT 1 FROM player_equipped_case_items ei WHERE ei.item_id=m.id)
                OR EXISTS(SELECT 1 FROM daily_showcase_days d WHERE d.item_id=m.id)
                OR EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id)
                OR EXISTS(SELECT 1 FROM trade_offers t WHERE t.offered_item_id=m.id OR t.requested_item_id=m.id)
            )""")
    # Retire the old image-less 60-knife placeholder pool. The full KnifeDrop
    # catalogue is synced from the checked-in manifest when the cases API is used.
    await pool.execute("""UPDATE market_items SET enabled=FALSE,auctionable=FALSE,tradable=FALSE,updated_at=NOW()
        WHERE case_id=ANY(ARRAY['starter','premium','elite']::text[])
          AND item_type='knife_skin' AND image_url='' AND external_key=''""")
    async with pool.acquire() as db:
        await sync_case_skin_catalog(db)
    log.info("Connected to persistent Neon PostgreSQL database")



async def migrate_legacy_sqlite():
    """Import an old Render SQLite database if it still exists; never overwrite PostgreSQL rows."""
    if not DB_PATH or not os.path.isfile(DB_PATH):
        log.info("No legacy SQLite database found at configured DB_PATH; skipping import")
        return
    try:
        old = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
        old.row_factory = sqlite3.Row
        tables = {r["name"] for r in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        async with pool.acquire() as db:
            if "players" in tables:
                for row in old.execute("SELECT * FROM players"):
                    keys = set(row.keys())
                    tid = int(row["telegram_id"])
                    gold = str(row["gold"])
                    if not gold.startswith("G"):
                        gold = "G" + gold
                    await db.execute("""INSERT INTO players
                        (telegram_id, username, first_name, gold, xp, level)
                        VALUES ($1,$2,$3,$4,$5,$6) ON CONFLICT (telegram_id) DO NOTHING""",
                        tid, row["username"] if "username" in keys else None,
                        (row["first_name"] or "Игрок") if "first_name" in keys else "Игрок",
                        gold, int(row["xp"] or 0) if "xp" in keys else 0,
                        int(row["level"] or 1) if "level" in keys else 1)
            if "slot_games" in tables:
                for row in old.execute("SELECT * FROM slot_games"):
                    await db.execute("""INSERT INTO slot_games
                        (request_id, telegram_id, bet, symbols, multiplier, payout, net, balance_after)
                        VALUES ($1,$2,$3,$4,$5,$6,$7,$8) ON CONFLICT (request_id) DO NOTHING""",
                        str(row["request_id"]), int(row["telegram_id"]), str(row["bet"]),
                        str(row["symbols"]), str(row["multiplier"]), str(row["payout"]),
                        str(row["net"]), str(row["balance_after"]))
            if "casino_games" in tables:
                for row in old.execute("SELECT * FROM casino_games"):
                    await db.execute("""INSERT INTO casino_games
                        (request_id, telegram_id, game, bet, choice, result_json, payout, net, balance_after)
                        VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9) ON CONFLICT (request_id) DO NOTHING""",
                        str(row["request_id"]), int(row["telegram_id"]), str(row["game"]),
                        str(row["bet"]), str(row["choice"]), str(row["result_json"]),
                        str(row["payout"]), str(row["net"]), str(row["balance_after"]))
        old.close()
        log.info("Legacy SQLite data import attempted; existing PostgreSQL player rows were preserved")
    except Exception:
        log.exception("Legacy SQLite import failed; PostgreSQL data was left intact")


def validate_telegram_init_data(init_data: str, bot_token: str):
    if not init_data or not bot_token:
        return None
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = pairs.pop("hash", None)
        if not received_hash:
            return None
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        calculated = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calculated, received_hash):
            return None
        user_data = json.loads(pairs.get("user", "{}"))
        return user_data if user_data.get("id") else None
    except Exception:
        return None


async def authenticated_user(request: Request, allow_deleted: bool = False, allow_restricted: bool = False):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Некорректный запрос")
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    if not user:
        raise HTTPException(401, "Не удалось подтвердить Telegram-профиль")
    telegram_id = int(user["id"])
    if pool and str(telegram_id) != OWNER_TELEGRAM_ID:
        app_locked = await pool.fetchval("SELECT value FROM runtime_settings WHERE key='app_locked'")
        if str(app_locked or "false").lower() == "true":
            raise HTTPException(503, "APP_LOCKED: TOKYONIX PROJECT временно закрыт администрацией. Попробуй зайти позже.")
    is_privileged = str(telegram_id) in {OWNER_TELEGRAM_ID, ADMIN_TELEGRAM_ID}
    if pool and not is_privileged:
        is_privileged = bool(await pool.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)", telegram_id))
    if pool and not is_privileged:
        state = await pool.fetchrow("SELECT is_banned,is_deleted,ban_reason,ban_until FROM players WHERE telegram_id=$1", telegram_id)
        now_utc=datetime.now(timezone.utc)
        if state and state["is_banned"] and state["ban_until"] and state["ban_until"] <= now_utc:
            await pool.execute("UPDATE players SET is_banned=FALSE,ban_reason='',ban_until=NULL WHERE telegram_id=$1",telegram_id)
            state = await pool.fetchrow("SELECT is_banned,is_deleted,ban_reason,ban_until FROM players WHERE telegram_id=$1", telegram_id)
        if state and state["is_deleted"] and not allow_deleted:
            raise HTTPException(403, "Аккаунт удалён. Восстановить его может только владелец.")
        if state and state["is_banned"] and not allow_restricted:
            raise HTTPException(403, state["ban_reason"] or "Доступ к аккаунту ограничен администрацией")
    return body, telegram_id


async def require_admin(request: Request):
    body, telegram_id = await authenticated_user(request)
    if str(telegram_id) == OWNER_TELEGRAM_ID or (ADMIN_TELEGRAM_ID and str(telegram_id) == ADMIN_TELEGRAM_ID):
        return body, telegram_id
    if pool:
        is_admin = await pool.fetchval("""SELECT
            EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1)
            OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)""", telegram_id)
        if is_admin:
            return body, telegram_id
    raise HTTPException(403, "Роль администратора не найдена. Попроси владельца повторно выдать права этому аккаунту.")


async def require_owner(request: Request):
    body, telegram_id = await authenticated_user(request)
    if str(telegram_id) != OWNER_TELEGRAM_ID:
        raise HTTPException(403, "Управлять правами администраторов может только владелец")
    return body, telegram_id


async def runtime_setting(key: str, default: str):
    if not pool:
        return default
    value = await pool.fetchval("SELECT value FROM runtime_settings WHERE key=$1", key)
    return default if value is None else str(value)


ADMIN_ACTION_LABELS = {
    "player_update": "Изменение данных игрока",
    "inventory_manage": "Управление инвентарём",
    "admin_role_change": "Изменение роли администратора",
    "player_warning": "Предупреждение игроку",
    "player_ban": "Блокировка игрока",
    "chat_mute": "Выдача или снятие мута",
    "settings_update": "Изменение настроек экономики",
    "game_toggle": "Изменение доступности игры",
    "market_delete": "Удаление предмета рынка",
    "market_save": "Сохранение предмета рынка",
    "broadcast": "Рассылка игрокам",
    "account_deleted": "Удаление аккаунта",
    "account_restored": "Восстановление аккаунта",
    "account_reset": "Сброс аккаунта",
    "accounts_reset_all": "Сброс всех аккаунтов",
    "promo_save": "Создание промокода",
    "promo_toggle": "Изменение промокода",
}
ADMIN_DETAIL_LABELS = {
    "gold": "Баланс GOLD", "xp": "Опыт XP", "level": "Уровень",
    "banned": "Заблокирован", "vip": "VIP", "reason": "Причина",
    "hours": "Срок (часы)", "minutes": "Срок (минуты)",
    "warning_count": "Количество предупреждений", "blocked": "Автоблокировка",
    "action": "Действие", "item_id": "ID предмета", "item_type": "Тип предмета",
    "items_removed": "Удалено предметов", "enabled": "Включено",
    "game": "Игра", "archived": "Предмет архивирован", "name": "Название",
    "sent": "Отправлено", "failed": "Ошибок", "message": "Текст рассылки",
    "accounts": "Количество аккаунтов", "scope": "Область сброса",
    "code": "Промокод", "reward": "Награда GOLD", "max_uses": "Лимит активаций",
    "preserved": "Сохранённые данные",
}


def format_admin_log(row):
    admin_name = row["admin_name"] or "Неизвестный администратор"
    target_name = row["target_name"] or ""
    action = ADMIN_ACTION_LABELS.get(row["action"], row["action"])
    lines = [
        "<b>🛡️ ДЕЙСТВИЕ АДМИНИСТРАТОРА</b>",
        "<b>Действие:</b> " + html.escape(action),
        "<b>Администратор:</b> " + html.escape(admin_name) + " <code>(" + str(row["admin_id"]) + ")</code>",
    ]
    if row["target_id"] is not None:
        target_label = "Игрок / объект"
        if row["action"] in ("market_delete", "promo_toggle"):
            target_label = "ID объекта"
        target = (html.escape(target_name) + " " if target_name else "") + "<code>(" + str(row["target_id"]) + ")</code>"
        lines.append("<b>" + target_label + ":</b> " + target)
    details = row["details"] or {}
    if isinstance(details, str):
        try:
            details = json.loads(details)
        except Exception:
            details = {"details": details}
    if details:
        rendered = []
        for key, value in details.items():
            label = ADMIN_DETAIL_LABELS.get(str(key), str(key))
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False)
            rendered.append(label + ": " + str(value))
        detail_text = "\n".join(rendered)
        if len(detail_text) > 2500:
            detail_text = detail_text[:2490] + "…"
        lines.append("<b>Подробности:</b>\n<pre>" + html.escape(detail_text) + "</pre>")
    created_at = row["created_at"]
    lines.append("<b>Время:</b> " + created_at.strftime("%d.%m.%Y %H:%M:%S UTC"))
    lines.append("<code>Запись #" + str(row["id"]) + "</code>")
    return "\n".join(lines)[:3900]


async def admin_log_forwarder():
    if not bot or not ADMIN_LOG_CHANNEL:
        return
    try:
        stored_id = await pool.fetchval("SELECT value FROM runtime_settings WHERE key='admin_log_last_id'")
        if stored_id is None:
            current_id = await pool.fetchval("SELECT COALESCE(MAX(id),0) FROM admin_actions")
            await pool.execute("""INSERT INTO runtime_settings(key,value) VALUES('admin_log_last_id',$1)
                ON CONFLICT(key) DO NOTHING""", str(current_id))
            last_id = int(current_id or 0)
        else:
            last_id = int(stored_id)
    except Exception:
        log.exception("Could not initialize Telegram admin log cursor")
        return

    while True:
        try:
            rows = await pool.fetch("""SELECT a.id,a.admin_id,a.action,a.target_id,a.details,a.created_at,
                COALESCE(NULLIF(ad.first_name,''),NULLIF(ad.username,''),'') AS admin_name,
                COALESCE(NULLIF(t.first_name,''),NULLIF(t.username,''),'') AS target_name
                FROM admin_actions a
                LEFT JOIN players ad ON ad.telegram_id=a.admin_id
                LEFT JOIN players t ON t.telegram_id=a.target_id
                WHERE a.id>$1 ORDER BY a.id ASC LIMIT 20""", last_id)
            if not rows:
                await asyncio.sleep(2)
                continue
            for row in rows:
                await bot.send_message(
                    chat_id=ADMIN_LOG_CHANNEL,
                    text=format_admin_log(row),
                    disable_web_page_preview=True,
                )
                last_id = int(row["id"])
                await pool.execute("""INSERT INTO runtime_settings(key,value,updated_at)
                    VALUES('admin_log_last_id',$1,NOW())
                    ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",
                    str(last_id))
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Telegram admin log delivery failed; will retry")
            await asyncio.sleep(15)


@dp.message(Command("next"))
async def next_engine_handler(message: Message):
    if not WEBAPP_URL:
        await message.answer("🧪 Предпросмотр TOKYONIX NEXT пока не настроен: отсутствует WEBAPP_URL.")
        return
    next_url = WEBAPP_URL.rstrip("/") + "/static/next-engine/index.html"
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🧪 Открыть TOKYONIX NEXT", web_app=WebAppInfo(url=next_url))
    ]])
    await message.answer(
        "🧪 <b>TOKYONIX NEXT — тестовый стенд</b>\n\n"
        "Это отдельный прототип нового интерфейсного движка. Текущий аккаунт, баланс и игровые данные здесь пока не используются.",
        reply_markup=keyboard,
    )


@dp.message(CommandStart())
async def start_handler(message: Message):
    if not WEBAPP_URL:
        await message.answer("🎰 <b>TOKYONIX PROJECT</b>\n\nMini App пока настраивается. Владелец должен добавить WEBAPP_URL в переменные окружения.")
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🎰 Открыть TOKYONIX", web_app=WebAppInfo(url=WEBAPP_URL))]])
    await message.answer("🎰 <b>Добро пожаловать в TOKYONIX PROJECT!</b>\n\nТвоя игровая площадка уже ждёт тебя. Нажми кнопку ниже, чтобы открыть казино.", reply_markup=keyboard)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    task = asyncio.create_task(dp.start_polling(bot)) if bot else None
    admin_log_task = asyncio.create_task(admin_log_forwarder()) if bot and ADMIN_LOG_CHANNEL else None
    auction_task = asyncio.create_task(auction_settlement_loop())
    if not bot:
        log.warning("BOT_TOKEN is not set; bot polling is disabled.")
    try:
        yield
    finally:
        auction_task.cancel()
        if admin_log_task:
            admin_log_task.cancel()
            try:
                await admin_log_task
            except asyncio.CancelledError:
                pass
        try:
            await auction_task
        except asyncio.CancelledError:
            pass
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if bot:
            await bot.session.close()
        if pool:
            await pool.close()


app = FastAPI(title="TOKYONIX PROJECT", lifespan=lifespan)


@app.middleware("http")
async def prevent_stale_frontend_html_cache(request: Request, call_next):
    response = await call_next(request)
    if request.url.path in {"/", "/static/next-engine/index.html"}:
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


app.mount("/static", StaticFiles(directory="static"), name="static")
app.mount("/skins", StaticFiles(directory=str(Path(__file__).resolve().parent / "frontend-next" / "public" / "skins")), name="skins")


@app.get("/", response_class=HTMLResponse)
async def home():
    with open("static/index.html", "r", encoding="utf-8") as f:
        return f.read()


@app.api_route("/health", methods=["GET", "HEAD"])
async def health():
    database = "disconnected"
    if pool:
        try:
            # Touch PostgreSQL so the external uptime monitor also keeps Neon warm.
            await pool.fetchval("SELECT 1")
            database = "connected"
        except Exception:
            database = "unavailable"
            raise HTTPException(503, "Database unavailable")
    return {"status": "ok", "app": "TOKYONIX PROJECT", "database": database}

@app.post("/api/app-status")
async def app_status(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Некорректный запрос")
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    if not user:
        raise HTTPException(401, "Не удалось подтвердить Telegram-профиль")
    locked = False
    if pool and str(int(user["id"])) != OWNER_TELEGRAM_ID:
        value = await pool.fetchval("SELECT value FROM runtime_settings WHERE key='app_locked'")
        locked = str(value or "false").lower() == "true"
    return {"locked": locked}





_RADIO_TRACK_CACHE = {}
_MUSICBRAINZ_LOCK = threading.Lock()
_MUSICBRAINZ_LAST_REQUEST = 0.0

def _is_public_https_url(url: str) -> bool:
    try:
        parsed = urlsplit(str(url or ""))
        if parsed.scheme != "https" or not parsed.hostname:
            return False
        port = parsed.port or 443
        addresses = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
        return bool(addresses) and all(ipaddress.ip_address(item[4][0]).is_global for item in addresses)
    except Exception:
        return False


class _PublicHttpsRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _is_public_https_url(newurl):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_icy_track(stream_url: str):
    if not _is_public_https_url(stream_url):
        return None
    opener = urllib.request.build_opener(_PublicHttpsRedirect())
    request = urllib.request.Request(
        stream_url,
        headers={"Icy-MetaData": "1", "User-Agent": "TOKYONIX-CASINO/1.0", "Accept-Encoding": "identity"},
    )
    try:
        with opener.open(request, timeout=5) as response:
            metaint = int(response.headers.get("icy-metaint", "0") or 0)
            if metaint <= 0 or metaint > 262144:
                return None
            remaining = metaint
            while remaining:
                chunk = response.read(min(remaining, 16384))
                if not chunk:
                    return None
                remaining -= len(chunk)
            size_byte = response.read(1)
            if not size_byte:
                return None
            metadata_size = size_byte[0] * 16
            if metadata_size <= 0:
                return None
            metadata = response.read(metadata_size).decode("utf-8", "replace").strip("\x00 ")
            match = re.search(r"""StreamTitle\s*=\s*['"]([^'"]*)['"]""", metadata, re.I)
            if not match:
                return None
            title = re.sub(r"\s+", " ", match.group(1)).strip()
            if not title or title.lower() in {"unknown", "untitled", "no title"}:
                return None
            if " - " in title:
                artist, track = title.split(" - ", 1)
            else:
                artist, track = "", title
            return {"title": track.strip(), "artist": artist.strip(), "raw": title}
    except Exception as exc:
        log.info("Radio ICY metadata unavailable: %s", exc)
        return None


def _musicbrainz_json(url, headers):
    global _MUSICBRAINZ_LAST_REQUEST
    with _MUSICBRAINZ_LOCK:
        wait = 1.1 - (time.monotonic() - _MUSICBRAINZ_LAST_REQUEST)
        if wait > 0:
            time.sleep(wait)
        _MUSICBRAINZ_LAST_REQUEST = time.monotonic()
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.loads(response.read(500000).decode("utf-8", "replace"))


def _lookup_musicbrainz_tags(track):
    title = str(track.get("title") or "").strip()
    artist = str(track.get("artist") or "").strip()
    if not title:
        return []
    query = f'recording:"{title}"'
    if artist:
        query += f' AND artist:"{artist}"'
    search_url = "https://musicbrainz.org/ws/2/recording/?" + urlencode({"query": query, "fmt": "json", "limit": 3})
    headers = {"User-Agent": "TOKYONIX-CASINO/1.0 (radio track genre lookup)", "Accept": "application/json"}
    try:
        payload = _musicbrainz_json(search_url, headers)
        recordings = payload.get("recordings") or []
        if not recordings:
            return []
        best = recordings[0]
        if int(best.get("score") or 0) < 70 or not best.get("id"):
            return []
        detail_url = "https://musicbrainz.org/ws/2/recording/" + str(best["id"]) + "?" + urlencode({"inc": "tags", "fmt": "json"})
        detail = _musicbrainz_json(detail_url, headers)
        return [str(item.get("name") or "").lower() for item in (detail.get("tags") or []) if item.get("name")]
    except Exception as exc:
        log.info("MusicBrainz track genre lookup unavailable: %s", exc)
        return []


def _classify_track_tags(tags):
    words = set()
    for tag in tags:
        words.update(re.findall(r"[a-z0-9]+", str(tag).lower()))
    if "uptempo" in words:
        return "uptempo"
    if "jumpstyle" in words or "hardstyle" in words or "frenchcore" in words:
        return "jumpstyle"
    if "phonk" in words or ("drift" in words and "phonk" in words):
        return "phonk"
    if "hardcore" in words or "gabber" in words or "speedcore" in words or "terrorcore" in words:
        return "hardcore"
    return None


def _get_radio_track_info(station_uuid: str):
    now = datetime.now(timezone.utc).timestamp()
    cached = _RADIO_TRACK_CACHE.get(station_uuid)
    if cached and now - cached[0] < 8:
        return cached[1]
    try:
        station_url = "https://de1.api.radio-browser.info/json/stations/byuuid/" + station_uuid
        request = urllib.request.Request(station_url, headers={"User-Agent": "TOKYONIX-CASINO/1.0", "Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=4) as response:
            rows = json.loads(response.read(200000).decode("utf-8", "replace"))
        station = rows[0] if isinstance(rows, list) and rows else None
        if not station or not station.get("url_resolved"):
            result = {"status": "unavailable", "message": "Не удалось получить поток станции."}
        else:
            track = _read_icy_track(str(station["url_resolved"]))
            if not track:
                result = {"status": "unavailable", "message": "Станция не передаёт метаданные текущего трека."}
            else:
                tags = _lookup_musicbrainz_tags(track)
                result = {
                    "status": "ok",
                    "title": track["title"],
                    "artist": track["artist"],
                    "genre": _classify_track_tags(tags),
                    "tags": tags[:8],
                    "message": "Трек получен из эфира; жанр определён по музыкальным тегам." if tags else "Трек получен из эфира, но жанровые теги для него не найдены.",
                }
    except Exception as exc:
        log.info("Radio track lookup failed: %s", exc)
        result = {"status": "unavailable", "message": "Сейчас не удалось проверить трек станции."}
    if result.get("status") == "ok":
        _RADIO_TRACK_CACHE[station_uuid] = (now, result)
    else:
        _RADIO_TRACK_CACHE.pop(station_uuid, None)
    return result


@app.post("/api/radio/track")
async def radio_track_info(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    station_uuid = str(body.get("stationuuid") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f-]{36}", station_uuid):
        raise HTTPException(400, "Некорректный идентификатор радиостанции")
    return await asyncio.to_thread(_get_radio_track_info, station_uuid)


@app.post("/api/login")
async def login(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request, allow_deleted=True, allow_restricted=True)
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    async with pool.acquire() as db:
        await db.execute("""INSERT INTO players (telegram_id, username, first_name)
            VALUES ($1,$2,$3) ON CONFLICT (telegram_id) DO UPDATE
            SET username=EXCLUDED.username, first_name=EXCLUDED.first_name, last_seen=NOW()
            WHERE players.is_deleted=FALSE""",
            telegram_id, user.get("username"), user.get("first_name") or "Игрок")
        row = await db.fetchrow("SELECT telegram_id, player_id, username, first_name, gold, xp, level, is_vip, is_deleted, is_banned, ban_reason, ban_until FROM players WHERE telegram_id=$1", telegram_id)
    deleted=bool(row["is_deleted"])
    banned=bool(row["is_banned"] and (not row["ban_until"] or row["ban_until"] > __import__("datetime").datetime.now(__import__("datetime").timezone.utc)))
    return {"player": {"id": row["player_id"], "telegram_id": row["telegram_id"], "username": row["username"], "first_name": row["first_name"], "gold": str(gold_to_int(row["gold"])), "xp": row["xp"], "level": min(MAX_PLAYER_LEVEL, int(row["level"])), "vip": row["is_vip"]}, "is_admin": bool(ADMIN_TELEGRAM_ID and str(telegram_id) == ADMIN_TELEGRAM_ID), "account_deleted":deleted,"banned":banned,"ban_reason":row["ban_reason"],"ban_until":row["ban_until"].isoformat() if row["ban_until"] else None}


SYMBOLS = ["🍒", "🍋", "🍇", "🔔", "💎", "7️⃣"]
MULTIPLIERS = {"🍒": 3, "🍋": 4, "🍇": 5, "🔔": 8, "💎": 15, "7️⃣": 30}
WEIGHTS = [32, 27, 20, 12, 7, 2]


@app.post("/api/slots/play")
async def play_slots(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    try:
        bet = int(body.get("bet", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Ставка должна быть числом")
    min_bet = int(await runtime_setting("min_bet", str(MIN_BET)))
    max_bet = int(await runtime_setting("max_bet", str(MAX_BET)))
    if (await runtime_setting("game_slots_enabled", "true")).lower() != "true":
        raise HTTPException(403, "Слоты временно отключены администрацией")
    if bet < min_bet or bet > max_bet:
        raise HTTPException(400, f"Ставка должна быть от {min_bet} до {max_bet:,} GOLD".replace(",", " "))
    request_id = str(body.get("requestId", ""))
    if len(request_id) < 12 or len(request_id) > 80:
        raise HTTPException(400, "Некорректный идентификатор игры")
    async with pool.acquire() as db:
        async with db.transaction():
            previous = await db.fetchrow("""SELECT bet, symbols, multiplier, payout, net, balance_after
                FROM slot_games WHERE request_id=$1 AND telegram_id=$2""", request_id, telegram_id)
            if previous:
                return {"bet": gold_to_int(previous["bet"]), "symbols": json.loads(previous["symbols"]),
                    "multiplier": gold_to_int(previous["multiplier"]), "payout": gold_to_int(previous["payout"]),
                    "net": gold_to_int(previous["net"]), "balance": str(gold_to_int(previous["balance_after"])), "duplicate": True}
            player = await db.fetchrow("SELECT gold,xp,level FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            current_balance = gold_to_int(player["gold"])
            if current_balance < bet:
                raise HTTPException(400, "Недостаточно GOLD для этой ставки")
            symbols = secrets.SystemRandom().choices(SYMBOLS, weights=WEIGHTS, k=3)
            multiplier = MULTIPLIERS[symbols[0]] if symbols[0] == symbols[1] == symbols[2] else 0
            payout = bet * multiplier
            net = payout - bet
            base_balance = current_balance + net
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'game',$2,$3,$4,$5) ON CONFLICT (reference_id) DO NOTHING""",
                telegram_id,str(net),"G"+str(base_balance),"Слоты · ставка "+str(bet),"slot:"+request_id)
            progress = await apply_xp_progress(db, telegram_id, player, base_balance, 1)
            balance = progress["balance"]
            await db.execute("""INSERT INTO slot_games
                (request_id, telegram_id, bet, symbols, multiplier, payout, net, balance_after)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8)""",
                request_id, telegram_id, str(bet), json.dumps(symbols, ensure_ascii=False),
                str(multiplier), str(payout), str(net), "G" + str(balance))
    return {"bet": bet, "symbols": symbols, "multiplier": multiplier, "payout": payout, "net": net,
        "balance": str(balance), "xp": progress["xp"], "level": progress["level"],
        "level_rewards": progress["level_rewards"], "duplicate": False}


def draw_card():
    rank = secrets.choice(["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"])
    return {"rank": rank, "value": 11 if rank == "A" else (10 if rank in ("J", "Q", "K") else int(rank))}


def hand_value(cards):
    total = sum(c["value"] for c in cards)
    aces = sum(1 for c in cards if c["rank"] == "A")
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def resolve_game(game, choice):
    rng = secrets.SystemRandom()
    if game == "roulette":
        if choice not in ("red", "black", "green") and not (choice.isdigit() and 0 <= int(choice) <= 36):
            raise HTTPException(400, "Выбери цвет или число от 0 до 36")
        number = rng.randrange(37)
        red_numbers = {1,3,5,7,9,12,14,16,18,19,21,23,25,27,30,32,34,36}
        color = "green" if number == 0 else ("red" if number in red_numbers else "black")
        win = (choice == color) if choice in ("red", "black", "green") else (choice.isdigit() and int(choice) == number)
        multiplier = 36 if choice.isdigit() else (14 if choice == "green" else 2)
        return {"number": number, "color": color, "label": f"{number} · {color.upper()}", "win": win, "multiplier": multiplier if win else 0}, (multiplier if win else 0)
    if game == "dice":
        if choice not in ("low", "high"):
            raise HTTPException(400, "Выбери 1–3 или 4–6")
        roll = rng.randint(1, 6)
        win = (roll <= 3) if choice == "low" else (roll >= 4)
        return {"roll": roll, "label": f"🎲 Выпало {roll}", "win": win, "multiplier": 2 if win else 0}, (2 if win else 0)
    if game == "coin":
        if choice not in ("heads", "tails"):
            raise HTTPException(400, "Выбери орла или решку")
        side = rng.choice(["heads", "tails"])
        win = side == choice
        return {"side": side, "label": "🪙 " + ("ОРЁЛ" if side == "heads" else "РЕШКА"), "win": win, "multiplier": 2 if win else 0}, (2 if win else 0)
    if game == "blackjack":
        player = [draw_card(), draw_card()]
        dealer = [draw_card(), draw_card()]
        player_total = hand_value(player)
        dealer_total = hand_value(dealer)
        natural = player_total == 21
        while player_total < 17:
            player.append(draw_card())
            player_total = hand_value(player)
        while dealer_total < 17:
            dealer.append(draw_card())
            dealer_total = hand_value(dealer)
        if player_total > 21:
            outcome, multiplier = "loss", 0
        elif dealer_total > 21 or player_total > dealer_total:
            outcome, multiplier = "win", (2.5 if natural else 2)
        elif player_total == dealer_total:
            outcome, multiplier = "push", 1
        else:
            outcome, multiplier = "loss", 0
        return {"player": [c["rank"] for c in player], "dealer": [c["rank"] for c in dealer], "player_total": player_total, "dealer_total": dealer_total, "outcome": outcome, "label": f"Твои {player_total} · дилер {dealer_total}", "multiplier": multiplier}, multiplier
    raise HTTPException(400, "Неизвестная игра")


@app.post("/api/games/play")
async def play_game(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    game = str(body.get("game", ""))
    choice = str(body.get("choice", ""))
    try:
        bet = int(body.get("bet", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Ставка должна быть числом")
    min_bet = int(await runtime_setting("min_bet", str(MIN_BET)))
    max_bet = int(await runtime_setting("max_bet", str(MAX_BET)))
    game_setting_key = {"roulette":"game_roulette_enabled","blackjack":"game_blackjack_enabled","dice":"game_dice_enabled","coin":"game_coin_enabled","crash":"game_crash_enabled"}.get(game, "")
    if game_setting_key and (await runtime_setting(game_setting_key, "true")).lower() != "true":
        raise HTTPException(403, "Эта игра временно отключена администрацией")
    if bet < min_bet or bet > max_bet:
        raise HTTPException(400, f"Ставка должна быть от {min_bet} до {max_bet:,} GOLD".replace(",", " "))
    request_id = str(body.get("requestId", ""))
    if len(request_id) < 12 or len(request_id) > 80:
        raise HTTPException(400, "Некорректный идентификатор игры")
    if game not in ("roulette", "dice", "coin", "blackjack"):
        raise HTTPException(400, "Неизвестная игра")
    async with pool.acquire() as db:
        async with db.transaction():
            previous = await db.fetchrow("""SELECT game, bet, choice, result_json, payout, net, balance_after
                FROM casino_games WHERE request_id=$1 AND telegram_id=$2""", request_id, telegram_id)
            if previous:
                return {"game": previous["game"], "bet": gold_to_int(previous["bet"]), "choice": previous["choice"],
                    "result": json.loads(previous["result_json"]), "payout": gold_to_int(previous["payout"]),
                    "net": gold_to_int(previous["net"]), "balance": str(gold_to_int(previous["balance_after"])), "duplicate": True}
            player = await db.fetchrow("SELECT gold,xp,level FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            current_balance = gold_to_int(player["gold"])
            if current_balance < bet:
                raise HTTPException(400, "Недостаточно GOLD для этой ставки")
            result, multiplier = resolve_game(game, choice)
            payout = int(bet * multiplier)
            net = payout - bet
            base_balance = current_balance + net
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'game',$2,$3,$4,$5) ON CONFLICT (reference_id) DO NOTHING""",
                telegram_id,str(net),"G"+str(base_balance),game+" · ставка "+str(bet),"game:"+request_id)
            progress = await apply_xp_progress(db, telegram_id, player, base_balance, 1)
            balance = progress["balance"]
            await db.execute("""INSERT INTO casino_games
                (request_id, telegram_id, game, bet, choice, result_json, payout, net, balance_after)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
                request_id, telegram_id, game, str(bet), choice, json.dumps(result, ensure_ascii=False),
                str(payout), str(net), "G" + str(balance))
    return {"game": game, "bet": bet, "choice": choice, "result": result, "payout": payout, "net": net,
        "balance": str(balance), "xp": progress["xp"], "level": progress["level"],
        "level_rewards": progress["level_rewards"], "duplicate": False}





CRASH_GROWTH_RATE = 0.12
CRASH_BETTING_SECONDS = 6
CRASH_ADVISORY_LOCK = 781234567890


def crash_multiplier(started_at, now):
    elapsed = max(0.0, (now - started_at).total_seconds())
    return round(math.exp(elapsed * CRASH_GROWTH_RATE), 2)


async def advance_crash_round(db):
    """Lock and advance the shared round; outcomes use PostgreSQL time."""
    await db.execute("SELECT pg_advisory_xact_lock($1)", CRASH_ADVISORY_LOCK)
    now = await db.fetchval("SELECT clock_timestamp()")
    current = await db.fetchrow("SELECT * FROM crash_rounds ORDER BY id DESC LIMIT 1 FOR UPDATE")
    if not current or current["status"] == "crashed":
        random_value = secrets.randbelow(990001) / 1000000
        crash_at = max(1.0, round(0.99 / (1 - random_value), 2))
        return await db.fetchrow("""INSERT INTO crash_rounds(status,betting_ends_at,crash_at)
            VALUES('betting',clock_timestamp()+($1 * INTERVAL '1 second'),$2) RETURNING *""",
            CRASH_BETTING_SECONDS, str(crash_at))
    if current["status"] == "betting" and now >= current["betting_ends_at"]:
        current = await db.fetchrow("""UPDATE crash_rounds SET status='running',started_at=betting_ends_at
            WHERE id=$1 RETURNING *""", current["id"])
    if current["status"] == "running":
        crash_seconds = math.log(max(1.0, float(current["crash_at"]))) / CRASH_GROWTH_RATE
        if now >= current["started_at"] + timedelta(seconds=crash_seconds):
            current = await db.fetchrow("""UPDATE crash_rounds SET status='crashed',crashed_at=clock_timestamp()
                WHERE id=$1 RETURNING *""", current["id"])
            pending = await db.fetch("""SELECT * FROM crash_bets
                WHERE round_id=$1 AND status='pending' ORDER BY id FOR UPDATE""", current["id"])
            for wager in pending:
                player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", wager["telegram_id"])
                balance = gold_to_int(player["gold"]) if player else 0
                result = {"crash_at": float(current["crash_at"]), "label": "Краш на x" + str(float(current["crash_at"]))}
                await db.execute("""INSERT INTO casino_games
                    (request_id,telegram_id,game,bet,choice,result_json,payout,net,balance_after)
                    VALUES($1,$2,'crash',$3,'lost',$4,'0',$5,$6)
                    ON CONFLICT(request_id) DO NOTHING""",
                    "crash:" + wager["request_id"], wager["telegram_id"], wager["bet"],
                    json.dumps(result, ensure_ascii=False), "-" + str(gold_to_int(wager["bet"])), "G" + str(balance))
                await db.execute("""UPDATE crash_bets SET status='lost',payout='0',net=$1,balance_after=$2
                    WHERE id=$3 AND status='pending'""",
                    "-" + str(gold_to_int(wager["bet"])), "G" + str(balance), wager["id"])
    return current


@app.post("/api/crash/state")
async def crash_state(request: Request):
    _, telegram_id = await authenticated_user(request)
    if (await runtime_setting("game_crash_enabled", "true")).lower() != "true":
        raise HTTPException(403, "Crash временно отключён администрацией")
    async with pool.acquire() as db:
        # State polling is frequent. Avoid taking the global round-advance lock on
        # every poll; acquire it only when a round actually needs a transition.
        current = await db.fetchrow("SELECT * FROM crash_rounds ORDER BY id DESC LIMIT 1")
        now = await db.fetchval("SELECT clock_timestamp()")
        needs_advance = current is None or current["status"] == "crashed"
        if current and current["status"] == "betting":
            needs_advance = now >= current["betting_ends_at"]
        elif current and current["status"] == "running":
            crash_seconds = math.log(max(1.0, float(current["crash_at"]))) / CRASH_GROWTH_RATE
            needs_advance = now >= current["started_at"] + timedelta(seconds=crash_seconds)
        if needs_advance:
            async with db.transaction():
                current = await advance_crash_round(db)
                now = await db.fetchval("SELECT clock_timestamp()")
        wager = await db.fetchrow("SELECT * FROM crash_bets WHERE round_id=$1 AND telegram_id=$2",
            current["id"], telegram_id)
        player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1", telegram_id)
        multiplier = 1.0
        elapsed = 0.0
        if current["status"] == "running":
            elapsed = max(0.0, (now - current["started_at"]).total_seconds())
            multiplier = min(float(current["crash_at"]), crash_multiplier(current["started_at"], now))
        remaining = max(0.0, (current["betting_ends_at"] - now).total_seconds()) if current["status"] == "betting" else 0.0
        return {"round_id": current["id"], "status": current["status"],
            "betting_remaining": round(remaining, 2), "multiplier": multiplier,
            "elapsed": round(elapsed, 2),
            "crash_at": float(current["crash_at"]) if current["status"] == "crashed" else None,
            "bet": ({"status": wager["status"], "amount": gold_to_int(wager["bet"]),
                "payout": gold_to_int(wager["payout"]), "net": gold_to_int(wager["net"]),
                "cashout_multiplier": float(wager["cashout_multiplier"]) if wager["cashout_multiplier"] else None}
                if wager else None),
            "balance": str(gold_to_int(player["gold"])) if player else "0"}


@app.post("/api/crash/bet")
async def crash_place_bet(request: Request):
    body, telegram_id = await authenticated_user(request)
    if (await runtime_setting("game_crash_enabled", "true")).lower() != "true":
        raise HTTPException(403, "Crash временно отключён администрацией")
    try:
        bet = int(body.get("bet", 0))
        request_id = str(body.get("requestId", ""))
    except (TypeError, ValueError):
        raise HTTPException(400, "Проверь размер ставки")
    min_bet = 1
    max_bet = int(await runtime_setting("max_bet", str(MAX_BET)))
    if bet < min_bet or bet > max_bet:
        raise HTTPException(400, f"Ставка должна быть от {min_bet} до {max_bet:,} GOLD".replace(",", " "))
    if len(request_id) < 12 or len(request_id) > 80:
        raise HTTPException(400, "Некорректный идентификатор ставки")
    async with pool.acquire() as db:
        async with db.transaction():
            current = await advance_crash_round(db)
            previous = await db.fetchrow("SELECT * FROM crash_bets WHERE request_id=$1 AND telegram_id=$2", request_id, telegram_id)
            if previous:
                player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1", telegram_id)
                return {"round_id": previous["round_id"], "bet": gold_to_int(previous["bet"]), "balance": str(gold_to_int(player["gold"])), "duplicate": True}
            if current["status"] != "betting":
                raise HTTPException(409, "Приём ставок на этот раунд уже закрыт")
            existing = await db.fetchrow("SELECT id FROM crash_bets WHERE round_id=$1 AND telegram_id=$2", current["id"], telegram_id)
            if existing:
                raise HTTPException(409, "Ты уже сделал ставку в этом раунде")
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Профиль не найден")
            balance = gold_to_int(player["gold"])
            if balance < bet:
                raise HTTPException(400, "Недостаточно GOLD")
            new_balance = balance - bet
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G" + str(new_balance), telegram_id)
            await db.execute("""INSERT INTO crash_bets(round_id,telegram_id,request_id,bet)
                VALUES($1,$2,$3,$4)""", current["id"], telegram_id, request_id, str(bet))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'game',$2,$3,$4,$5) ON CONFLICT(reference_id) DO NOTHING""",
                telegram_id, "-" + str(bet), "G" + str(new_balance), "Crash · ставка в раунде #" + str(current["id"]), "crash-bet:" + request_id)
            return {"round_id": current["id"], "bet": bet, "balance": str(new_balance), "duplicate": False}


@app.post("/api/crash/cashout")
async def crash_cashout(request: Request):
    # Timestamp the request before authentication, pool acquisition, or SQL work.
    # This prevents database/network processing time from turning an on-time click
    # into a late cashout.
    request_received_at = datetime.now(timezone.utc)
    body, telegram_id = await authenticated_user(request)
    try:
        round_id = int(body.get("roundId", 0))
        click_elapsed = float(body.get("clickElapsed", -1))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный раунд")
    if not math.isfinite(click_elapsed) or click_elapsed < 0:
        raise HTTPException(400, "Некорректное время нажатия")
    async with pool.acquire() as db:
        async with db.transaction():
            round_row = await db.fetchrow("SELECT * FROM crash_rounds WHERE id=$1", round_id)
            if not round_row:
                raise HTTPException(404, "Раунд не найден")
            wager = await db.fetchrow(
                "SELECT * FROM crash_bets WHERE round_id=$1 AND telegram_id=$2 FOR UPDATE",
                round_id, telegram_id)
            if not wager:
                raise HTTPException(404, "Ставка в этом раунде не найдена")
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            balance = gold_to_int(player["gold"]) if player else 0
            if wager["status"] == "cashed_out":
                return {"status": "cashed_out", "multiplier": float(wager["cashout_multiplier"]),
                    "payout": gold_to_int(wager["payout"]), "net": gold_to_int(wager["net"]),
                    "balance": str(balance), "duplicate": True}
            if wager["status"] not in ("pending", "lost") or not round_row["started_at"]:
                raise HTTPException(409, "Вывод уже недоступен в этом раунде")
            crash_seconds = math.log(max(1.0, float(round_row["crash_at"]))) / CRASH_GROWTH_RATE
            server_elapsed = max(0.0, (request_received_at - round_row["started_at"]).total_seconds())
            # The browser timestamps the physical click against the last server
            # state anchor. This preserves an on-time click across mobile/network
            # latency, while rejecting client timestamps that are in the future.
            if click_elapsed > server_elapsed + 0.35:
                raise HTTPException(409, "Некорректное время нажатия")
            if click_elapsed >= crash_seconds:
                raise HTTPException(409, "Слишком поздно — раунд уже закончился")
            click_at = round_row["started_at"] + timedelta(seconds=click_elapsed)
            multiplier = min(float(round_row["crash_at"]),
                crash_multiplier(round_row["started_at"], click_at))
            payout = int(gold_to_int(wager["bet"]) * multiplier)
            net = payout - gold_to_int(wager["bet"])
            new_balance = balance + payout
            result = {"cashout_at": multiplier, "label": "Успешный вывод на x" + str(multiplier)}
            updated = await db.fetchrow("""UPDATE crash_bets SET status='cashed_out',payout=$1,net=$2,
                cashout_multiplier=$3,balance_after=$4 WHERE id=$5 AND status IN ('pending','lost')
                RETURNING id""",
                str(payout), str(net), str(multiplier), "G" + str(new_balance), wager["id"])
            if not updated:
                raise HTTPException(409, "Ставка уже обработана")
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2",
                "G" + str(new_balance), telegram_id)
            await db.execute("""INSERT INTO casino_games
                (request_id,telegram_id,game,bet,choice,result_json,payout,net,balance_after)
                VALUES($1,$2,'crash',$3,$4,$5,$6,$7,$8)
                ON CONFLICT(request_id) DO UPDATE SET choice=EXCLUDED.choice,
                    result_json=EXCLUDED.result_json,payout=EXCLUDED.payout,
                    net=EXCLUDED.net,balance_after=EXCLUDED.balance_after""",
                "crash:" + wager["request_id"], telegram_id, wager["bet"], str(multiplier),
                json.dumps(result, ensure_ascii=False), str(payout), str(net), "G" + str(new_balance))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'game',$2,$3,$4,$5) ON CONFLICT(reference_id) DO NOTHING""",
                telegram_id, str(payout), "G" + str(new_balance), "Crash · вывод x" + str(multiplier),
                "crash-payout:" + wager["request_id"])
            return {"status": "cashed_out", "multiplier": multiplier, "payout": payout,
                "net": net, "balance": str(new_balance), "duplicate": False}

@app.post("/api/crash/play")
async def play_crash_legacy(request: Request):
    raise HTTPException(410, "Crash теперь работает через общие раунды: используй новый интерфейс.")


@app.post("/api/games/history")
async def games_history(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT game, bet, result_json, payout, net, created_at
            FROM casino_games WHERE telegram_id=$1 ORDER BY id DESC LIMIT 20""", telegram_id)
    return {"games": [{"game": r["game"], "bet": gold_to_int(r["bet"]), "result": json.loads(r["result_json"]),
        "payout": gold_to_int(r["payout"]), "net": gold_to_int(r["net"]), "created_at": r["created_at"].isoformat()} for r in rows]}


@app.post("/api/slots/history")
async def slots_history(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT bet, symbols, multiplier, payout, net, created_at
            FROM slot_games WHERE telegram_id=$1 ORDER BY id DESC LIMIT 10""", telegram_id)
    return {"games": [{"bet": gold_to_int(r["bet"]), "symbols": json.loads(r["symbols"]),
        "multiplier": gold_to_int(r["multiplier"]), "payout": gold_to_int(r["payout"]),
        "net": gold_to_int(r["net"]), "created_at": r["created_at"].isoformat()} for r in rows]}




DAILY_REWARD = 1000

@app.post("/api/daily/claim")
async def claim_daily_reward(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        async with db.transaction():
            # Read player, VIP, reward setting and today's claim in one round trip.
            player = await db.fetchrow("""SELECT p.gold,p.xp,p.level,p.is_vip,
                    (NOW() AT TIME ZONE 'UTC')::date AS claim_date,
                    (SELECT amount FROM daily_claims d
                     WHERE d.telegram_id=p.telegram_id
                       AND d.claim_date=(NOW() AT TIME ZONE 'UTC')::date) AS claimed_amount,
                    (SELECT value FROM runtime_settings WHERE key='daily_reward') AS configured_reward
                FROM players p WHERE p.telegram_id=$1 FOR UPDATE OF p""", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            if player["claimed_amount"] is not None:
                return {"claimed": False, "amount": gold_to_int(player["claimed_amount"]),
                    "balance": str(gold_to_int(player["gold"])),
                    "message": "Ежедневная награда уже получена сегодня"}
            is_vip = bool(player["is_vip"])
            amount = int(player["configured_reward"] or DAILY_REWARD)
            if is_vip:
                amount *= 2
            today = player["claim_date"]
            base_balance = gold_to_int(player["gold"]) + amount
            await db.execute("INSERT INTO daily_claims (telegram_id,claim_date,amount) VALUES ($1,$2,$3)",
                telegram_id,today,str(amount))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'daily',$2,$3,'Ежедневная награда',$4)""",
                telegram_id,str(amount),"G"+str(base_balance),"daily:"+str(telegram_id)+":"+str(today))
            progress = await apply_xp_progress(db, telegram_id, player, base_balance, 10 if is_vip else 5)
            balance = progress["balance"]
    return {"claimed": True, "amount": amount, "balance": str(balance), "xp": progress["xp"],
        "level": progress["level"], "level_rewards": progress["level_rewards"], "message": "Ежедневная награда начислена"}

@app.post("/api/profile/stats")
async def profile_stats(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        if str(telegram_id) == OWNER_TELEGRAM_ID:
            developer_prefix_id = await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Разработчик' ORDER BY id LIMIT 1")
            if developer_prefix_id:
                await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING",telegram_id,developer_prefix_id)
                await db.execute("UPDATE players SET profile_prefix_item_id=$1 WHERE telegram_id=$2",developer_prefix_id,telegram_id)
        else:
            is_admin_role = await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)",telegram_id)
            if is_admin_role:
                admin_prefix_id = await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1")
                if admin_prefix_id:
                    await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING",telegram_id,admin_prefix_id)
                    await db.execute("UPDATE players SET profile_prefix_item_id=$1 WHERE telegram_id=$2",admin_prefix_id,telegram_id)
        player = await db.fetchrow("""SELECT p.player_id,p.telegram_id,p.username,p.first_name,p.gold,p.xp,p.level,p.is_vip,p.avatar,p.profile_frame,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,p.created_at,
            CASE WHEN p.telegram_id::text=$2 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE((SELECT string_agg(et.title,' · ' ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),COALESCE(mi.effect_value,'')) END AS prefix_value,
            CASE WHEN p.telegram_id::text=$2 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' WHEN EXISTS(SELECT 1 FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id) THEN 'Префикс участника' ELSE COALESCE(mi.description,'') END AS prefix_description,
            deco.effect_value AS decoration_value,deco.image_url AS decoration_image_url
            FROM players p LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
            LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
            LEFT JOIN market_items deco ON deco.id=p.profile_decoration_item_id AND EXISTS(SELECT 1 FROM player_inventory di WHERE di.telegram_id=p.telegram_id AND di.item_id=deco.id)
            WHERE p.telegram_id=$1""", telegram_id, OWNER_TELEGRAM_ID)
        if not player:
            raise HTTPException(404, "Профиль не найден")
        slot = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(net::numeric),0) AS net FROM slot_games WHERE telegram_id=$1", telegram_id)
        other = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(net::numeric),0) AS net FROM casino_games WHERE telegram_id=$1", telegram_id)
        outcome = await db.fetchrow("""SELECT COUNT(*) FILTER (WHERE net::numeric < 0) AS losses,
            COALESCE(MAX(GREATEST(net::numeric,0)),0) AS biggest_win
            FROM (SELECT net FROM slot_games WHERE telegram_id=$1 UNION ALL
                  SELECT net FROM casino_games WHERE telegram_id=$1) g""", telegram_id)
        wins = await db.fetchval("SELECT COUNT(*) FROM (SELECT net FROM slot_games WHERE telegram_id=$1 UNION ALL SELECT net FROM casino_games WHERE telegram_id=$1) g WHERE net::numeric > 0", telegram_id)
        task_titles = await db.fetch("SELECT title FROM player_task_titles WHERE telegram_id=$1 ORDER BY created_at,title",telegram_id)
        equipped_titles = await db.fetch("SELECT title FROM player_equipped_titles WHERE telegram_id=$1 ORDER BY position,created_at",telegram_id)
    unlocked_titles = list(dict.fromkeys(str(r["title"]) for r in task_titles if r["title"]))
    if telegram_id == int(OWNER_TELEGRAM_ID) and "Разработчик" not in unlocked_titles:
        unlocked_titles.insert(0, "Разработчик")
    if player["is_vip"] and "VIP" not in unlocked_titles:
        unlocked_titles.append("VIP")
    title_list = [str(r["title"]) for r in equipped_titles if str(r["title"]) in unlocked_titles][:3]
    return {"player":{"id":player["player_id"],"username":player["username"],"first_name":player["first_name"],"gold":str(gold_to_int(player["gold"])),"xp":player["xp"],"level":player["level"],"vip":player["is_vip"],"avatar":player["avatar"],"frame":player["profile_frame"],"nickname_color":player["nickname_color"],"nickname_font":player["profile_nickname_font"],"nickname_effect":player["profile_nickname_effect"],"decoration_value":player["decoration_value"] or "","decoration_image_url":player["decoration_image_url"] or "","prefix":player["prefix_value"] or "","prefix_description":player["prefix_description"] or "","task_titles":title_list,"unlocked_titles":unlocked_titles,"created_at":player["created_at"].isoformat()},"stats":{"games":int(slot["games"])+int(other["games"]),"wins":int(wins),"losses":int(outcome["losses"]),"win_rate":round(int(wins)*100/(int(slot["games"])+int(other["games"])),1) if int(slot["games"])+int(other["games"]) else 0,"biggest_win":str(int(outcome["biggest_win"])),"wagered":str(int(slot["wagered"])+int(other["wagered"])),"net":str(int(slot["net"])+int(other["net"]))}}



@app.post("/api/profile/titles")
async def update_equipped_titles(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    raw_titles = body.get("titles", [])
    if not isinstance(raw_titles, list) or len(raw_titles) > 3 or any(not isinstance(t, str) for t in raw_titles):
        raise HTTPException(400, "Можно выбрать не более трёх префиксов")
    titles = list(dict.fromkeys(t.strip() for t in raw_titles if t.strip()))
    if len(titles) > 3:
        raise HTTPException(400, "Можно выбрать не более трёх титулов")
    async with pool.acquire() as db:
        async with db.transaction():
            rows = await db.fetch("SELECT title FROM player_task_titles WHERE telegram_id=$1", telegram_id)
            unlocked = {str(row["title"]) for row in rows if row["title"]}
            if str(telegram_id) == OWNER_TELEGRAM_ID:
                unlocked.add("Разработчик")
            is_vip = await db.fetchval("SELECT is_vip FROM players WHERE telegram_id=$1", telegram_id)
            if is_vip:
                unlocked.add("VIP")
            if any(title not in unlocked for title in titles):
                raise HTTPException(403, "Можно применять только открытые префиксы")
            await db.execute("DELETE FROM player_equipped_titles WHERE telegram_id=$1", telegram_id)
            for position, title in enumerate(titles):
                await db.execute("INSERT INTO player_equipped_titles(telegram_id,title,position) VALUES($1,$2,$3)",telegram_id,title,position)
            prefix_value = " · ".join(titles)
            prefix_description = "Префиксы участника" if titles else ""
            await db.execute("UPDATE players SET prefix_value=$1,prefix_description=$2 WHERE telegram_id=$3",prefix_value,prefix_description,telegram_id)
    return {"success":True,"titles":titles,"message":"Префиксы обновлены"}

@app.post("/api/player/profile")
async def public_player_profile(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, viewer_id = await authenticated_user(request)
    try:
        public_id = int(body.get("player_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный ID игрока")
    if public_id <= 0:
        raise HTTPException(400, "Некорректный ID игрока")
    async with pool.acquire() as db:
        player = await db.fetchrow("""SELECT p.player_id,p.username,p.first_name,p.xp,p.level,p.is_vip,p.avatar,p.profile_frame,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,p.created_at,
            CASE WHEN p.telegram_id::text=$2 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE((SELECT string_agg(et.title,' · ' ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),COALESCE(mi.effect_value,'')) END AS prefix_value,
            CASE WHEN p.telegram_id::text=$2 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' WHEN EXISTS(SELECT 1 FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id) THEN 'Префикс участника' ELSE COALESCE(mi.description,'') END AS prefix_description,
            deco.effect_value AS decoration_value,deco.image_url AS decoration_image_url
            FROM players p LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
            LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
            LEFT JOIN market_items deco ON deco.id=p.profile_decoration_item_id AND EXISTS(SELECT 1 FROM player_inventory di WHERE di.telegram_id=p.telegram_id AND di.item_id=deco.id) WHERE p.player_id=$1""", public_id, OWNER_TELEGRAM_ID)
        if not player:
            raise HTTPException(404, "Игрок не найден")
        target_telegram_id=await db.fetchval("SELECT telegram_id FROM players WHERE player_id=$1",public_id)
        task_title_rows=await db.fetch("SELECT title FROM player_task_titles WHERE telegram_id=$1 ORDER BY created_at,title",target_telegram_id)
        equipped_title_rows=await db.fetch("SELECT title FROM player_equipped_titles WHERE telegram_id=$1 ORDER BY position,created_at",target_telegram_id)
        tradable_rows=await db.fetch("""SELECT m.id,m.name,m.rarity,m.item_type,m.effect_value,m.image_url
            FROM player_inventory i JOIN market_items m ON m.id=i.item_id
            WHERE i.telegram_id=$1 AND m.tradable=TRUE
              AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
              AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
            ORDER BY i.acquired_at DESC""",target_telegram_id)
        totals = await db.fetchrow("""WITH all_games AS (
            SELECT bet::numeric AS bet, net::numeric AS net FROM slot_games WHERE telegram_id=(SELECT telegram_id FROM players WHERE player_id=$1)
            UNION ALL
            SELECT bet::numeric AS bet, net::numeric AS net FROM casino_games WHERE telegram_id=(SELECT telegram_id FROM players WHERE player_id=$1)
        )
        SELECT COUNT(*) AS games, COUNT(*) FILTER (WHERE net > 0) AS wins,
            COUNT(*) FILTER (WHERE net < 0) AS losses, COALESCE(SUM(bet),0) AS wagered,
            COALESCE(SUM(net),0) AS net, COALESCE(MAX(net),0) AS biggest_win FROM all_games""", public_id)
    games, wins = int(totals["games"]), int(totals["wins"])
    unlocked_public_titles=list(dict.fromkeys(str(row["title"]) for row in task_title_rows if row["title"]))
    if int(target_telegram_id) == int(OWNER_TELEGRAM_ID) and "Разработчик" not in unlocked_public_titles:
        unlocked_public_titles.insert(0,"Разработчик")
    if player["is_vip"] and "VIP" not in unlocked_public_titles:
        unlocked_public_titles.append("VIP")
    public_titles=[str(row["title"]) for row in equipped_title_rows if str(row["title"]) in unlocked_public_titles][:3]
    return {"can_trade":viewer_id != target_telegram_id,
        "player":{"id":int(player["player_id"]),"username":player["username"],
        "first_name":player["first_name"] or "Игрок","xp":int(player["xp"]),
        "level":int(player["level"]),"vip":bool(player["is_vip"]),
        "avatar":player["avatar"],"frame":player["profile_frame"],"nickname_color":player["nickname_color"],"nickname_font":player["profile_nickname_font"],"nickname_effect":player["profile_nickname_effect"],
        "decoration_value":player["decoration_value"] or "","decoration_image_url":player["decoration_image_url"] or "",
        "prefix":player["prefix_value"] or "","prefix_description":player["prefix_description"] or "",
        "task_titles":public_titles,"unlocked_titles":unlocked_public_titles,"created_at":player["created_at"].isoformat()},
        "tradable_items":[{"id":int(r["id"]),"name":r["name"],"rarity":r["rarity"],"type":r["item_type"],
            "effect_value":r["effect_value"],"image_url":r["image_url"]} for r in tradable_rows],
        "stats":{"games":games,"wins":wins,"losses":int(totals["losses"]),
        "win_rate":round(wins*100/games,1) if games else 0,
        "wagered":str(int(totals["wagered"])),"net":str(int(totals["net"])),
        "biggest_win":str(int(totals["biggest_win"]))}}

@app.post("/api/balance")
async def balance_snapshot(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        row = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1", telegram_id)
    if not row:
        raise HTTPException(404, "Профиль не найден")
    return {"balance": str(gold_to_int(row["gold"]))}


@app.post("/api/transactions")
async def transaction_history(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        rows = await db.fetch("SELECT kind,amount,balance_after,description,created_at FROM transactions WHERE telegram_id=$1 ORDER BY id DESC LIMIT 50", telegram_id)
    return {"transactions":[{"kind":r["kind"],"amount":gold_to_int(r["amount"]),"balance":str(gold_to_int(r["balance_after"])),"description":r["description"],"created_at":r["created_at"].isoformat()} for r in rows]}

@app.post("/api/leaderboard")
async def leaderboard(request: Request):
    body, telegram_id = await authenticated_user(request)
    record_type=str(body.get("record_type","gold"))
    columns={"gold":"r.gold_balance","level":"p.level"}
    if record_type not in columns: raise HTTPException(400,"Неизвестный тип рекорда")
    column=columns[record_type]
    async with pool.acquire() as db:
        await db.execute("""WITH game_totals AS (
            SELECT telegram_id,COUNT(*) AS games,COUNT(*) FILTER (WHERE net::numeric>0) AS wins,
                COALESCE(MAX(net::numeric),0) AS biggest_win
            FROM (SELECT telegram_id,net FROM slot_games UNION ALL SELECT telegram_id,net FROM casino_games) g
            GROUP BY telegram_id
        )
        INSERT INTO player_records(telegram_id,gold_balance,games_played,wins,biggest_win,updated_at)
        SELECT p.telegram_id,substring(p.gold from 2)::numeric,COALESCE(g.games,0),COALESCE(g.wins,0),COALESCE(g.biggest_win,0),NOW()
        FROM players p LEFT JOIN game_totals g ON g.telegram_id=p.telegram_id WHERE p.is_deleted=FALSE
        ON CONFLICT(telegram_id) DO UPDATE SET gold_balance=EXCLUDED.gold_balance,games_played=EXCLUDED.games_played,
            wins=EXCLUDED.wins,biggest_win=EXCLUDED.biggest_win,updated_at=NOW()""")
        rows=await db.fetch(f"""SELECT p.player_id,p.username,p.first_name,p.level,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,r.gold_balance,r.biggest_win,r.wins,r.games_played,
            CASE WHEN p.telegram_id::text=$1 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE((SELECT string_agg(et.title,' · ' ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),COALESCE(mi.effect_value,'')) END AS prefix_value,
            CASE WHEN p.telegram_id::text=$1 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' ELSE COALESCE(mi.description,'') END AS prefix_description
            FROM player_records r JOIN players p ON p.telegram_id=r.telegram_id
            LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
            LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
            WHERE p.is_deleted=FALSE ORDER BY {column} DESC,p.xp DESC LIMIT 10""",OWNER_TELEGRAM_ID)
        if record_type == "level":
            place=await db.fetchval("""SELECT COUNT(*)+1 FROM players p WHERE p.is_deleted=FALSE
                AND (p.level>(SELECT level FROM players WHERE telegram_id=$1)
                  OR (p.level=(SELECT level FROM players WHERE telegram_id=$1) AND p.xp>(SELECT xp FROM players WHERE telegram_id=$1)))""",telegram_id)
        else:
            place=await db.fetchval("""SELECT COUNT(*)+1 FROM player_records r JOIN players p ON p.telegram_id=r.telegram_id
                WHERE p.is_deleted=FALSE AND r.gold_balance>(SELECT gold_balance FROM player_records WHERE telegram_id=$1)""",telegram_id)
    labels={"gold":"GOLD на балансе","level":"Топ по уровню"}
    return {"record_type":record_type,"record_label":labels[record_type],"players":[
        {"id":r["player_id"],"username":r["username"],"first_name":r["first_name"],"level":r["level"],
         "prefix":r["prefix_value"] or "","prefix_description":r["prefix_description"] or "","nickname_color":r["nickname_color"] or "","nickname_font":r["profile_nickname_font"] or "default","nickname_effect":r["profile_nickname_effect"] or "",
         "gold":str(int(r["gold_balance"])),"value":str(int(r["gold_balance"]) if record_type=="gold" else int(r["level"]))} for r in rows],"place":int(place)}


@app.post("/api/progress")
async def progress_status(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        # Collect all-time, daily and weekly game counters in one aggregate query.
        stats = await db.fetchrow("""WITH game_rows AS (
                SELECT created_at, net::numeric AS net, bet::numeric AS bet
                FROM slot_games WHERE telegram_id=$1
                UNION ALL
                SELECT created_at, net::numeric AS net, bet::numeric AS bet
                FROM casino_games WHERE telegram_id=$1
            )
            SELECT
                COUNT(*)::bigint AS total_games,
                COUNT(*) FILTER (WHERE net>0)::bigint AS total_wins,
                COALESCE(SUM(bet),0)::numeric AS total_wagered,
                COUNT(*) FILTER (WHERE created_at >= (NOW() AT TIME ZONE 'UTC')::date)::bigint AS daily_games,
                COUNT(*) FILTER (WHERE net>0 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date)::bigint AS daily_wins,
                COALESCE(SUM(bet) FILTER (WHERE created_at >= (NOW() AT TIME ZONE 'UTC')::date),0)::numeric AS daily_wagered,
                COUNT(*) FILTER (WHERE created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC'))::bigint AS weekly_games,
                COUNT(*) FILTER (WHERE net>0 AND created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC'))::bigint AS weekly_wins,
                COALESCE(SUM(bet) FILTER (WHERE created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC')),0)::numeric AS weekly_wagered
            FROM game_rows""", telegram_id)
        player = await db.fetchrow("""SELECT gold,xp,level,
                (NOW() AT TIME ZONE 'UTC')::date AS today,
                date_trunc('week',NOW() AT TIME ZONE 'UTC')::date AS week_start,
                EXISTS(SELECT 1 FROM daily_claims d WHERE d.telegram_id=$1
                    AND d.claim_date=(NOW() AT TIME ZONE 'UTC')::date) AS daily_reward_claimed
            FROM players WHERE telegram_id=$1""", telegram_id)
        if not player:
            raise HTTPException(404, "Профиль не найден")
        claims = await db.fetch("SELECT reward_key,claim_date FROM progress_claims WHERE telegram_id=$1",telegram_id)
    today=player["today"]
    week_start=player["week_start"]
    claimed={(r["reward_key"],str(r["claim_date"])) for r in claims}
    metric_values={
        ("permanent","games"):int(stats["total_games"]),
        ("permanent","wins"):int(stats["total_wins"]),
        ("permanent","wagered"):int(stats["total_wagered"]),
        ("daily","games"):int(stats["daily_games"]),
        ("daily","wins"):int(stats["daily_wins"]),
        ("daily","wagered"):int(stats["daily_wagered"]),
        ("weekly","games"):int(stats["weekly_games"]),
        ("weekly","wins"):int(stats["weekly_wins"]),
        ("weekly","wagered"):int(stats["weekly_wagered"]),
        ("permanent","level"):int(player["level"]),
        ("daily","daily_reward"):1 if player["daily_reward_claimed"] else 0,
    }
    definitions = {
        "first_game":("permanent","Первый запуск","Сыграй первую игру","games",1,0,25,""),
        "games_10":("permanent","Игрок","Сыграй 10 игр","games",10,0,50,""),
        "wins_5":("permanent","Везунчик","Одержи 5 побед","wins",5,0,75,""),
        "wagered_10000":("permanent","Большая игра","Поставь суммарно 10 000 GOLD","wagered",10000,0,100,""),
        "level_5":("permanent","Опытный игрок","Достигни 5 уровня","level",5,0,100,""),
        "w_a_games_20":("weekly","Неделя в игре","Сыграй 20 игр за неделю","games",20,500,0,""),
        "w_a_wins_5":("weekly","Неделя побед","Одержи 5 побед за неделю","wins",5,700,0,""),
        "w_a_wager_5000":("weekly","Большой оборот","Поставь 5 000 GOLD за неделю","wagered",5000,900,0,""),
        "d_t_play_3":("daily","Три раунда","Сделай 3 ставки сегодня","games",3,150,0,""),
        "d_t_win_1":("daily","Поймай выигрыш","Получи хотя бы один выигрыш сегодня","wins",1,200,0,""),
        "d_t_wager_1000":("daily","Активный день","Поставь 1 000 GOLD сегодня","wagered",1000,250,0,""),
        "d_t_daily_reward":("daily","Забери подарок","Получи ежедневную награду","daily_reward",1,100,0,""),
        "w_t_play_10":("weekly","Игровая неделя","Сыграй 10 раз за неделю","games",10,350,0,""),
        "w_t_win_3":("weekly","Три победы","Одержи 3 победы за неделю","wins",3,450,0,""),
        "w_t_wager_3000":("weekly","Недельный оборот","Поставь 3 000 GOLD за неделю","wagered",3000,550,0,""),
        "p_t_play_50":("permanent","Постоянный игрок","Сыграй 50 игр за всё время","games",50,0,150,""),
        "p_t_win_25":("permanent","Серия побед","Одержи 25 побед за всё время","wins",25,0,200,""),
        "p_t_wager_50000":("permanent","Крупный игрок","Поставь 50 000 GOLD за всё время","wagered",50000,0,250,""),
        "p_t_games_100":("permanent","Сотня раундов","Сыграй 100 игр за всё время","games",100,2000,300,"Титул «Активный игрок»"),
        "p_t_wins_50":("permanent","Пятьдесят побед","Одержи 50 побед за всё время","wins",50,3000,400,"Титул «Везунчик»"),
        "p_t_wager_250000":("permanent","Большой оборот","Поставь суммарно 250 000 GOLD","wagered",250000,0,600,""),
        "p_t_level_25":("permanent","Ветеран казино","Достигни 25 уровня","level",25,5000,500,"Титул «Ветеран»"),
        "p_t_games_500":("permanent","Пятьсот игр","Сыграй 500 игр за всё время","games",500,0,750,""),
        "p_t_wager_1000000":("permanent","Миллионный оборот","Поставь суммарно 1 000 000 GOLD","wagered",1000000,0,1200,""),
        "p_t_wins_250":("permanent","Легендарная серия","Одержи 250 побед за всё время","wins",250,10000,1000,"Титул «Легенда»"),
        "p_t_level_50":("permanent","Элита TOKYONIX","Достигни 50 уровня","level",50,15000,1200,"Титул «Элита»"),
        "p_t_level_100":("permanent","Мастер TOKYONIX","Достигни 100 уровня","level",100,25000,1500,"Титул «Мастер TOKYONIX»"),
    }
    groups = {"daily_tasks":[],"weekly_tasks":[],"permanent_tasks":[]}
    scope_dates = {"daily":str(today),"weekly":str(week_start),"permanent":"2000-01-01"}
    for key,(scope,title,description,metric,target,reward_gold,reward_xp,special_reward) in definitions.items():
        value = metric_values[(scope,metric)]
        date_key = scope_dates[scope]
        legacy_key = {"d_t_play_3":"play_3","d_t_win_1":"win_1","d_t_wager_1000":"wager_1000","d_t_daily_reward":"daily_reward"}.get(key)
        was_claimed = (key,date_key) in claimed or bool(legacy_key and (legacy_key,date_key) in claimed)
        item = {"id":key,"title":title,"description":description,"progress":min(value,target),"target":target,
            "reward_gold":reward_gold,"reward_xp":reward_xp,"special_reward":special_reward,
            "completed":value>=target,"claimed":was_claimed}
        groups[scope+"_tasks"].append(item)
    return {**groups,"date":str(today),"week_start":str(week_start)}


@app.post("/api/progress/claim")
async def claim_progress_reward(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    reward_key = str(body.get("id", ""))
    definitions = {
        "first_game":("permanent","games",1,0,25,""),"games_10":("permanent","games",10,0,50,""),
        "wins_5":("permanent","wins",5,0,75,""),"wagered_10000":("permanent","wagered",10000,0,100,""),
        "level_5":("permanent","level",5,0,100,""),
        "w_a_games_20":("weekly","games",20,500,0,""),"w_a_wins_5":("weekly","wins",5,700,0,""),"w_a_wager_5000":("weekly","wagered",5000,900,0,""),
        "d_t_play_3":("daily","games",3,150,0,""),"d_t_win_1":("daily","wins",1,200,0,""),"d_t_wager_1000":("daily","wagered",1000,250,0,""),"d_t_daily_reward":("daily","daily_reward",1,100,0,""),
        "w_t_play_10":("weekly","games",10,350,0,""),"w_t_win_3":("weekly","wins",3,450,0,""),"w_t_wager_3000":("weekly","wagered",3000,550,0,""),
        "p_t_play_50":("permanent","games",50,0,150,""),"p_t_win_25":("permanent","wins",25,0,200,""),"p_t_wager_50000":("permanent","wagered",50000,0,250,""),
        "p_t_games_100":("permanent","games",100,2000,300,"Титул «Активный игрок»"),
        "p_t_wins_50":("permanent","wins",50,3000,400,"Титул «Везунчик»"),
        "p_t_wager_250000":("permanent","wagered",250000,0,600,""),
        "p_t_level_25":("permanent","level",25,5000,500,"Титул «Ветеран»"),
        "p_t_games_500":("permanent","games",500,0,750,""),
        "p_t_wager_1000000":("permanent","wagered",1000000,0,1200,""),
        "p_t_wins_250":("permanent","wins",250,10000,1000,"Титул «Легенда»"),
        "p_t_level_50":("permanent","level",50,15000,1200,"Титул «Элита»"),
        "p_t_level_100":("permanent","level",100,25000,1500,"Титул «Мастер TOKYONIX»"),
    }
    if reward_key not in definitions:
        raise HTTPException(400, "Неизвестная награда")
    scope,metric,target,reward_gold,reward_xp,special_reward = definitions[reward_key]
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow("SELECT gold,xp,level FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
            if not player:
                raise HTTPException(404,"Профиль не найден")
            today = await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
            week_start = await db.fetchval("SELECT date_trunc('week',NOW() AT TIME ZONE 'UTC')::date")
            claim_date = today if scope=="daily" else week_start if scope=="weekly" else await db.fetchval("SELECT DATE '2000-01-01'")
            legacy_key = {"d_t_play_3":"play_3","d_t_win_1":"win_1","d_t_wager_1000":"wager_1000","d_t_daily_reward":"daily_reward"}.get(reward_key)
            already = await db.fetchval("SELECT EXISTS(SELECT 1 FROM progress_claims WHERE telegram_id=$1 AND (reward_key=$2 OR reward_key=$4) AND claim_date=$3)",telegram_id,reward_key,claim_date,legacy_key or reward_key)
            if already:
                raise HTTPException(409,"Эта награда уже получена")
            if metric=="level":
                value = int(player["level"])
            elif metric=="daily_reward":
                value = int(await db.fetchval("SELECT EXISTS(SELECT 1 FROM daily_claims WHERE telegram_id=$1 AND claim_date=$2)",telegram_id,today))
            elif scope=="permanent":
                sql = {"games":"SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1)","wins":"SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND net::numeric>0)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND net::numeric>0)","wagered":"SELECT (SELECT COALESCE(SUM(bet::numeric),0) FROM slot_games WHERE telegram_id=$1)+(SELECT COALESCE(SUM(bet::numeric),0) FROM casino_games WHERE telegram_id=$1)"}[metric]
                value = int(await db.fetchval(sql,telegram_id))
            else:
                period_end = claim_date + timedelta(days=1 if scope=="daily" else 7)
                if metric=="games":
                    sql = "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date)"
                elif metric=="wins":
                    sql = "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND net::numeric>0 AND created_at >= $2::date AND created_at < $3::date)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND net::numeric>0 AND created_at >= $2::date AND created_at < $3::date)"
                else:
                    sql = "SELECT (SELECT COALESCE(SUM(bet::numeric),0) FROM slot_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date)+(SELECT COALESCE(SUM(bet::numeric),0) FROM casino_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date)"
                value = int(await db.fetchval(sql,telegram_id,claim_date,period_end))
            if value < target:
                raise HTTPException(400,"Задание ещё не выполнено")
            progress = await apply_xp_progress(db,telegram_id,player,gold_to_int(player["gold"]),reward_xp)
            balance = progress["balance"] + reward_gold
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(balance),telegram_id)
            await db.execute("INSERT INTO progress_claims (telegram_id,reward_key,claim_date,amount,reward_xp,special_reward) VALUES ($1,$2,$3,$4,$5,$6)",
                telegram_id,reward_key,claim_date,str(reward_gold),reward_xp,special_reward)
            if special_reward:
                await db.execute("INSERT INTO player_task_titles(telegram_id,reward_key,title) VALUES($1,$2,$3) ON CONFLICT(telegram_id,reward_key) DO NOTHING",
                    telegram_id,reward_key,special_reward)
            if reward_gold:
                await db.execute("""INSERT INTO transactions (telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES ($1,'reward',$2,$3,$4,$5)""",telegram_id,str(reward_gold),"G"+str(balance),"Награда за задание: "+reward_key,"progress:"+str(telegram_id)+":"+reward_key+":"+str(claim_date))
    return {"claimed":True,"amount":reward_gold,"xp":reward_xp,"level":progress["level"],"level_rewards":progress["level_rewards"],
        "special_reward":special_reward,"balance":str(balance),"message":"Награда за задание получена!"}


# ------------------------- OWNER ADMIN PANEL -------------------------
@app.post("/api/admin/check")
async def admin_check(request: Request):
    _, admin_id = await require_admin(request)
    return {"authorized": True, "admin_id": admin_id, "owner": str(admin_id) == OWNER_TELEGRAM_ID}


@app.post("/api/admin/overview")
async def admin_overview(request: Request):
    _, admin_id = await require_owner(request)
    async with pool.acquire() as db:
        players = await db.fetchrow("""SELECT COUNT(*) AS total,
            COUNT(*) FILTER (WHERE last_seen > NOW() - INTERVAL '15 minutes') AS active,
            COALESCE(SUM(substring(gold from 2)::numeric),0) AS gold FROM players""")
        slot = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(payout::numeric),0) AS payouts FROM slot_games")
        casino = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(payout::numeric),0) AS payouts FROM casino_games")
    return {"players": int(players["total"]), "active": int(players["active"]),
        "gold": str(int(players["gold"])), "games": int(slot["games"])+int(casino["games"]),
        "wagered": str(int(slot["wagered"])+int(casino["wagered"])),
        "payouts": str(int(slot["payouts"])+int(casino["payouts"]))}


@app.post("/api/admin/players")
async def admin_players(request: Request):
    body, admin_id = await require_admin(request)
    query = str(body.get("query","")).strip()[:100]
    if query.startswith("@"):
        query = query[1:].strip()
    try:
        offset=max(0,min(int(body.get("offset",0)),1000000))
    except (TypeError,ValueError):
        offset=0
    limit=50
    async with pool.acquire() as db:
        if query:
            rows = await db.fetch("""SELECT telegram_id,player_id,username,first_name,gold,xp,level,is_banned,is_vip,warning_count,ban_reason,ban_until,created_at,last_seen,
                (players.is_admin OR EXISTS(SELECT 1 FROM admin_users au WHERE au.telegram_id=players.telegram_id)) AS is_admin
                FROM players WHERE telegram_id::text ILIKE $1 OR player_id::text ILIKE $1 OR COALESCE(username,'') ILIKE $1 OR COALESCE(first_name,'') ILIKE $1
                ORDER BY last_seen DESC LIMIT $2 OFFSET $3""", "%"+query+"%", limit+1, offset)
        else:
            rows = await db.fetch("""SELECT telegram_id,player_id,username,first_name,gold,xp,level,is_banned,is_vip,warning_count,ban_reason,ban_until,created_at,last_seen,
                (players.is_admin OR EXISTS(SELECT 1 FROM admin_users au WHERE au.telegram_id=players.telegram_id)) AS is_admin
                FROM players ORDER BY last_seen DESC LIMIT $1 OFFSET $2""", limit+1, offset)
    has_more=len(rows)>limit
    rows=rows[:limit]
    is_owner = str(admin_id) == OWNER_TELEGRAM_ID
    result_players=[]
    for r in rows:
        player_data={"id":r["telegram_id"],"player_id":r["player_id"],"username":r["username"],"first_name":r["first_name"],
            "banned":bool(r["is_banned"]),"warning_count":int(r["warning_count"]),"is_admin":bool(r["is_admin"])}
        if is_owner:
            player_data.update({"gold":str(gold_to_int(r["gold"])),"xp":r["xp"],"level":r["level"],"vip":r["is_vip"],
                "ban_reason":r["ban_reason"],"ban_until":r["ban_until"].isoformat() if r["ban_until"] else None,
                "created_at":r["created_at"].isoformat(),"last_seen":r["last_seen"].isoformat()})
        result_players.append(player_data)
    return {"players":result_players,"has_more":has_more,"next_offset":offset+len(rows)}


@app.post("/api/admin/player/update")
async def admin_update_player(request: Request):
    body, admin_id = await require_owner(request)
    try: target_id = int(body.get("target_id",0))
    except (TypeError,ValueError): raise HTTPException(400,"Некорректный Telegram ID")
    if target_id <= 0:
        raise HTTPException(400,"Некорректный Telegram ID")
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow("SELECT gold,xp,level,is_banned,is_vip FROM players WHERE telegram_id=$1 FOR UPDATE",target_id)
            if not player: raise HTTPException(404,"Игрок не найден")
            new_gold = gold_to_int(player["gold"])
            if "gold" in body:
                try: new_gold=int(str(body["gold"]).strip())
                except (TypeError,ValueError): raise HTTPException(400,"Баланс должен быть целым числом")
                if new_gold < 0: raise HTTPException(400,"Баланс не может быть отрицательным")
            try:
                xp = int(body.get("xp",player["xp"]))
                level = int(body.get("level",player["level"]))
            except (TypeError,ValueError): raise HTTPException(400,"XP и уровень должны быть числами")
            if xp < 0 or level < 1 or level > MAX_PLAYER_LEVEL: raise HTTPException(400,"Уровень должен быть от 1 до 250, XP не могут быть отрицательными")
            banned = bool(body.get("banned",player["is_banned"]))
            vip = bool(body.get("vip",player["is_vip"]))
            ban_reason=str(body.get("ban_reason","")).strip()[:500]
            try: ban_hours=int(body.get("ban_hours",0))
            except (TypeError,ValueError): raise HTTPException(400,"Срок блокировки должен быть числом")
            try: warning_count=int(body.get("warning_count",0))
            except (TypeError,ValueError): raise HTTPException(400,"Количество предупреждений должно быть числом")
            if ban_hours<0 or warning_count<0: raise HTTPException(400,"Значения не могут быть отрицательными")
            ban_until=(datetime.now(timezone.utc)+timedelta(hours=ban_hours)) if banned and ban_hours>0 else None
            if target_id == admin_id and banned:
                raise HTTPException(400,"Владелец не может заблокировать собственный аккаунт")
            await db.execute("UPDATE players SET gold=$1,xp=$2,level=$3,is_banned=$4,is_vip=$5,ban_reason=$6,ban_until=$7,warning_count=$8 WHERE telegram_id=$9",
                "G"+str(new_gold),xp,level,banned,vip,ban_reason if banned else "",ban_until,warning_count,target_id)
            diff=new_gold-gold_to_int(player["gold"])
            if diff:
                await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES($1,'admin',$2,$3,$4,$5)""",target_id,str(diff),"G"+str(new_gold),
                    "Изменение баланса администратором","admin:"+str(admin_id)+":"+str(target_id)+":"+secrets.token_hex(8))
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,$2,$3,$4::jsonb)",
                admin_id,"player_update",target_id,json.dumps({"gold":str(new_gold),"xp":xp,"level":level,"banned":banned,"vip":vip}))
    async with pool.acquire() as db:
        updated = await db.fetchrow("SELECT telegram_id,username,first_name,gold,xp,level,is_banned,is_vip FROM players WHERE telegram_id=$1", target_id)
    return {"success":True,"player":{"id":updated["telegram_id"],"username":updated["username"],"first_name":updated["first_name"],"gold":str(gold_to_int(updated["gold"])),"xp":updated["xp"],"level":updated["level"],"banned":updated["is_banned"],"vip":updated["is_vip"]}}




@app.post("/api/admin/player/inventory")
async def admin_player_inventory(request: Request):
    body, admin_id = await require_owner(request)
    try:
        target_id = int(body.get("target_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный Telegram ID")
    if target_id <= 0:
        raise HTTPException(400, "Некорректный Telegram ID")
    async with pool.acquire() as db:
        player = await db.fetchrow("SELECT telegram_id,player_id,username,first_name FROM players WHERE telegram_id=$1", target_id)
        if not player:
            raise HTTPException(404, "Игрок не найден")
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.effect_value,m.image_url,
            i.acquired_at,
            CASE WHEN m.item_type='prefix' THEN p.profile_prefix_item_id=m.id
                 WHEN m.item_type='decoration' THEN p.profile_decoration_item_id=m.id
                 WHEN m.item_type='avatar' THEN p.avatar=m.image_url OR p.avatar=m.effect_value
                 WHEN m.item_type='frame' THEN p.profile_frame=m.effect_value
                 WHEN m.item_type='nickname_color' THEN p.nickname_color=m.effect_value
                 WHEN m.item_type='nickname_font' THEN p.profile_nickname_font=m.effect_value
                 WHEN m.item_type='nickname_effect' THEN p.profile_nickname_effect=m.effect_value
                 ELSE FALSE END AS equipped
            FROM player_inventory i JOIN market_items m ON m.id=i.item_id
            JOIN players p ON p.telegram_id=i.telegram_id
            WHERE i.telegram_id=$1 ORDER BY i.acquired_at DESC""", target_id)
    return {"player":{"id":player["telegram_id"],"player_id":player["player_id"],"name":player["first_name"] or player["username"] or "Игрок"},
        "items":[{"id":r["id"],"name":r["name"],"description":r["description"],"rarity":r["rarity"],"type":r["item_type"],
            "effect_value":r["effect_value"],"image_url":r["image_url"],"equipped":bool(r["equipped"]),"acquired_at":r["acquired_at"].isoformat()} for r in rows]}


@app.post("/api/admin/player/inventory/manage")
async def admin_manage_player_inventory(request: Request):
    body, admin_id = await require_owner(request)
    try:
        target_id=int(body.get("target_id",0))
        item_id=int(body.get("item_id",0) or 0)
    except (TypeError,ValueError):
        raise HTTPException(400,"Некорректный ID игрока или предмета")
    action=str(body.get("action","")).strip().lower()
    if target_id<=0 or action not in {"remove","clear"}:
        raise HTTPException(400,"Некорректное действие")
    if action=="clear" and body.get("confirmation")!="ОЧИСТИТЬ ИНВЕНТАРЬ "+str(target_id):
        raise HTTPException(400,"Не подтверждено полное удаление инвентаря")
    if target_id==int(OWNER_TELEGRAM_ID):
        raise HTTPException(403,"Нельзя изменять инвентарь владельца проекта")
    async with pool.acquire() as db:
        async with db.transaction():
            player=await db.fetchrow("SELECT telegram_id FROM players WHERE telegram_id=$1 FOR UPDATE",target_id)
            if not player:
                raise HTTPException(404,"Игрок не найден")
            busy=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE seller_id=$1 AND status='active')
                OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (from_user=$1 OR to_user=$1))""",target_id)
            if busy:
                raise HTTPException(409,"Сначала заверши или отмени активные аукционы и обмены игрока.")
            if action=="clear":
                count=await db.fetchval("SELECT COUNT(*) FROM player_inventory WHERE telegram_id=$1",target_id)
                await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1",target_id)
                await db.execute("""UPDATE players SET avatar='',profile_frame='',nickname_color='',profile_prefix_item_id=NULL,
                    profile_nickname_font='default',profile_nickname_effect='',profile_decoration_item_id=NULL WHERE telegram_id=$1""",target_id)
                details={"action":"clear","items_removed":int(count)}
            else:
                if item_id<=0:
                    raise HTTPException(400,"Не выбран предмет")
                item=await db.fetchrow("""SELECT m.id,m.item_type,m.effect_value,m.image_url FROM player_inventory i
                    JOIN market_items m ON m.id=i.item_id WHERE i.telegram_id=$1 AND i.item_id=$2 FOR UPDATE""",target_id,item_id)
                if not item:
                    raise HTTPException(404,"Предмет не найден в инвентаре игрока")
                kind=item["item_type"]
                if kind=="prefix":
                    await db.execute("UPDATE players SET profile_prefix_item_id=NULL WHERE telegram_id=$1 AND profile_prefix_item_id=$2",target_id,item_id)
                elif kind=="decoration":
                    await db.execute("UPDATE players SET profile_decoration_item_id=NULL WHERE telegram_id=$1 AND profile_decoration_item_id=$2",target_id,item_id)
                elif kind=="avatar":
                    await db.execute("UPDATE players SET avatar='' WHERE telegram_id=$1 AND (avatar=$2 OR avatar=$3)",target_id,item["image_url"],item["effect_value"])
                elif kind=="frame":
                    await db.execute("UPDATE players SET profile_frame='' WHERE telegram_id=$1 AND profile_frame=$2",target_id,item["effect_value"])
                elif kind=="nickname_color":
                    await db.execute("UPDATE players SET nickname_color=CASE WHEN nickname_color=$2 THEN '' ELSE nickname_color END,profile_nickname_effect=CASE WHEN profile_nickname_effect=$2 THEN '' ELSE profile_nickname_effect END WHERE telegram_id=$1",target_id,item["effect_value"])
                elif kind=="nickname_font":
                    await db.execute("UPDATE players SET profile_nickname_font='default' WHERE telegram_id=$1 AND profile_nickname_font=$2",target_id,item["effect_value"])
                elif kind=="nickname_effect":
                    await db.execute("UPDATE players SET profile_nickname_effect='' WHERE telegram_id=$1 AND profile_nickname_effect=$2",target_id,item["effect_value"])
                await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2",target_id,item_id)
                details={"action":"remove","item_id":item_id,"item_type":kind}
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'inventory_manage',$2,$3::jsonb)",admin_id,target_id,json.dumps(details))
    return {"success":True,"removed":details.get("items_removed",1),"message":"Инвентарь полностью очищен." if action=="clear" else "Предмет удалён из инвентаря."}


@app.post("/api/admin/player/admin-role")
async def admin_player_admin_role(request: Request):
    body, owner_id = await require_owner(request)
    try:
        target_id = int(body.get("target_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный Telegram ID")
    enabled = bool(body.get("enabled", False))
    if target_id <= 0 or target_id == owner_id:
        raise HTTPException(400, "Нельзя менять права владельца")
    async with pool.acquire() as db:
        exists = await db.fetchval("SELECT EXISTS(SELECT 1 FROM players WHERE telegram_id=$1)", target_id)
        if not exists:
            raise HTTPException(404, "Игрок не найден")
        async with db.transaction():
            if enabled:
                await db.execute("INSERT INTO admin_users(telegram_id,granted_by) VALUES($1,$2) ON CONFLICT(telegram_id) DO NOTHING", target_id, owner_id)
                await db.execute("UPDATE players SET is_admin=TRUE WHERE telegram_id=$1",target_id)
                admin_prefix_id=await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1")
                if admin_prefix_id:
                    await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING",target_id,admin_prefix_id)
                    await db.execute("UPDATE players SET profile_prefix_item_id=$1 WHERE telegram_id=$2",admin_prefix_id,target_id)
            else:
                await db.execute("DELETE FROM admin_users WHERE telegram_id=$1", target_id)
                await db.execute("UPDATE players SET is_admin=FALSE WHERE telegram_id=$1",target_id)
                admin_prefix_id=await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1")
                if admin_prefix_id:
                    await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2",target_id,admin_prefix_id)
                    await db.execute("""UPDATE players SET profile_prefix_item_id=(SELECT i.item_id FROM player_inventory i JOIN market_items m ON m.id=i.item_id WHERE i.telegram_id=$1 AND m.item_type='prefix' ORDER BY i.acquired_at DESC LIMIT 1) WHERE telegram_id=$1 AND profile_prefix_item_id=$2""",target_id,admin_prefix_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,$2,$3,$4::jsonb)",
                owner_id, "admin_role_change", target_id, json.dumps({"enabled":enabled}))
    return {"success":True,"enabled":enabled}


@app.post("/api/admin/player/warning")
async def admin_player_warning(request: Request):
    body, admin_id=await require_admin(request)
    try: target_id=int(body.get("target_id",0))
    except (TypeError,ValueError): raise HTTPException(400,"Некорректный Telegram ID")
    if target_id<=0 or target_id==admin_id: raise HTTPException(400,"Нельзя выдать предупреждение этому аккаунту")
    async with pool.acquire() as db:
        is_target_admin = bool(await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)",target_id)) or (bool(ADMIN_TELEGRAM_ID) and str(target_id)==ADMIN_TELEGRAM_ID)
        if target_id == int(OWNER_TELEGRAM_ID) or (is_target_admin and admin_id != int(OWNER_TELEGRAM_ID)):
            raise HTTPException(403,"Нельзя выдать предупреждение владельцу или администратору")
        if target_id == admin_id:
            raise HTTPException(400,"Нельзя выдать предупреждение самому себе")
        async with db.transaction():
            player=await db.fetchrow("SELECT warning_count FROM players WHERE telegram_id=$1 FOR UPDATE",target_id)
            if not player: raise HTTPException(404,"Игрок не найден")
            count=int(player["warning_count"])+1
            blocked=count>=3
            await db.execute("""UPDATE players SET warning_count=$1,
                is_banned=CASE WHEN $2 THEN TRUE ELSE is_banned END,
                ban_reason=CASE WHEN $2 THEN 'Автоматическая блокировка: получено 3 предупреждения' ELSE ban_reason END,
                ban_until=CASE WHEN $2 THEN NULL ELSE ban_until END WHERE telegram_id=$3""",count,blocked,target_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'player_warning',$2,$3::jsonb)",admin_id,target_id,json.dumps({"warning_count":count,"blocked":blocked}))
    return {"warning_count":count,"blocked":blocked,"message":"Игрок заблокирован: получено 3 предупреждения." if blocked else "Предупреждение выдано."}





@app.post("/api/admin/player/moderation-ban")
async def admin_player_moderation_ban(request: Request):
    body, admin_id = await require_admin(request)
    try:
        target_id = int(body.get("target_id", 0))
        hours = int(body.get("hours", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный игрок или срок блокировки")
    reason = str(body.get("reason", "")).strip()[:500] or "Нарушение правил чата"
    if target_id <= 0 or target_id == admin_id or target_id == int(OWNER_TELEGRAM_ID):
        raise HTTPException(400, "Нельзя заблокировать этот аккаунт")
    if hours < 0 or hours > 87600:
        raise HTTPException(400, "Срок должен быть от 0 до 87600 часов")
    async with pool.acquire() as db:
        target_admin = bool(await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)", target_id)) or (bool(ADMIN_TELEGRAM_ID) and str(target_id)==ADMIN_TELEGRAM_ID)
        if target_admin and admin_id != int(OWNER_TELEGRAM_ID):
            raise HTTPException(403, "Администратор не может блокировать другого администратора")
        exists = await db.fetchval("SELECT EXISTS(SELECT 1 FROM players WHERE telegram_id=$1)", target_id)
        if not exists:
            raise HTTPException(404, "Игрок не найден")
        until = datetime.now(timezone.utc) + timedelta(hours=hours) if hours else None
        await db.execute("UPDATE players SET is_banned=TRUE,ban_reason=$1,ban_until=$2 WHERE telegram_id=$3", reason, until, target_id)
        await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'player_ban',$2,$3::jsonb)", admin_id, target_id, json.dumps({"reason":reason,"hours":hours}))
    return {"success":True,"message":"Игрок заблокирован."}


@app.post("/api/admin/player/mute")
async def admin_player_mute(request: Request):
    body, admin_id = await require_admin(request)
    try:
        target_id = int(body.get("target_id", 0))
        minutes = int(body.get("minutes", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный игрок или срок мута")
    action = str(body.get("action", "mute")).lower()
    if target_id <= 0 or target_id == admin_id or target_id == int(OWNER_TELEGRAM_ID):
        raise HTTPException(400, "Нельзя изменить мут этого аккаунта")
    async with pool.acquire() as db:
        exists = await db.fetchval("SELECT EXISTS(SELECT 1 FROM players WHERE telegram_id=$1)", target_id)
        if not exists:
            raise HTTPException(404, "Игрок не найден")
        if action == "unmute":
            await db.execute("DELETE FROM chat_mutes WHERE telegram_id=$1", target_id)
            details = {"action":"unmute"}
            message = "Мут снят."
        else:
            if minutes < 1 or minutes > 43200:
                raise HTTPException(400, "Срок мута должен быть от 1 минуты до 30 дней")
            reason = str(body.get("reason", "")).strip()[:300] or "Нарушение правил чата"
            until = datetime.now(timezone.utc) + timedelta(minutes=minutes)
            await db.execute("""INSERT INTO chat_mutes(telegram_id,muted_by,reason,muted_until)
                VALUES($1,$2,$3,$4) ON CONFLICT(telegram_id) DO UPDATE SET
                muted_by=EXCLUDED.muted_by,reason=EXCLUDED.reason,muted_until=EXCLUDED.muted_until,updated_at=NOW()""",
                target_id,admin_id,reason,until)
            details = {"action":"mute","minutes":minutes,"reason":reason}
            message = "Мут выдан на "+str(minutes)+" мин."
        await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'chat_mute',$2,$3::jsonb)",admin_id,target_id,json.dumps(details))
    return {"success":True,"message":message}


@app.post("/api/admin/player/transactions")
async def admin_player_transactions(request: Request):
    body, _ = await require_owner(request)
    try:
        target_id = int(body.get("target_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный Telegram ID")
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT kind,amount,balance_after,description,created_at
            FROM transactions WHERE telegram_id=$1 ORDER BY id DESC LIMIT 50""", target_id)
    return {"transactions":[{"kind":r["kind"],"amount":str(gold_to_int(r["amount"])),
        "balance":str(gold_to_int(r["balance_after"])),"description":r["description"],
        "created_at":r["created_at"].isoformat()} for r in rows]}


@app.post("/api/admin/settings")
async def admin_settings(request: Request):
    body, admin_id = await require_owner(request)
    if body.get("save"):
        allowed={"daily_reward":(0,10**18),"min_bet":(1,10**18),"max_bet":(1,10**18),"stars_rate":(1,10**12)}
        values=body.get("values",{})
        async with pool.acquire() as db:
            async with db.transaction():
                current={}
                for key,(low,high) in allowed.items():
                    if key not in values: continue
                    try: value=int(values[key])
                    except (TypeError,ValueError): raise HTTPException(400,"Параметр должен быть целым числом")
                    if value<low or value>high: raise HTTPException(400,"Значение вне допустимого диапазона")
                    current[key]=value
                    await db.execute("""INSERT INTO runtime_settings(key,value) VALUES($1,$2)
                        ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",key,str(value))
                minv=int(await runtime_setting("min_bet","10")); maxv=int(await runtime_setting("max_bet","1000000000"))
                if minv>maxv: raise HTTPException(400,"Минимальная ставка не может быть выше максимальной")
                await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'settings_update',$2::jsonb)",admin_id,json.dumps(current))
    async with pool.acquire() as db:
        rows=await db.fetch("SELECT key,value FROM runtime_settings")
    return {"settings":{r["key"]:r["value"] for r in rows}}


@app.post("/api/admin/app-lock")
async def admin_app_lock(request: Request):
    body, admin_id = await require_owner(request)
    if body.get("save"):
        enabled = bool(body.get("enabled"))
        async with pool.acquire() as db:
            await db.execute("""INSERT INTO runtime_settings(key,value) VALUES('app_locked',$1)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""", "true" if enabled else "false")
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'app_lock_toggle',$2::jsonb)", admin_id, json.dumps({"enabled": enabled}))
    enabled = (await runtime_setting("app_locked", "false")).lower() == "true"
    return {"enabled": enabled}


@app.post("/api/admin/games")
async def admin_games(request: Request):
    body, admin_id = await require_owner(request)
    keys={"slots":"game_slots_enabled","roulette":"game_roulette_enabled","blackjack":"game_blackjack_enabled","dice":"game_dice_enabled","coin":"game_coin_enabled","crash":"game_crash_enabled"}
    if body.get("save"):
        game=str(body.get("game",""))
        enabled=bool(body.get("enabled"))
        if game not in keys: raise HTTPException(400,"Неизвестная игра")
        async with pool.acquire() as db:
            await db.execute("""INSERT INTO runtime_settings(key,value) VALUES($1,$2)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",keys[game],"true" if enabled else "false")
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'game_toggle',$2::jsonb)",admin_id,json.dumps({"game":game,"enabled":enabled}))
    settings={k:(await runtime_setting(v,"true")).lower()=="true" for k,v in keys.items()}
    return {"games":settings}





# knife_weight is stored in basis points: 100 = 1.00%; total knife chance is always below 2%.
CASE_DEFINITIONS = {
    "starter": {"name":"Nebula","legacy_name":"Первый шаг","art_key":"nebula","price":2500,"knife_weight":80,"odds":{"Rare":5257,"Epic":2976,"Legendary":1488,"Arcane":198,"Nameless":1},"enabled":True},
    "premium": {"name":"Anubis","legacy_name":"Премиум","art_key":"anubis","price":12000,"knife_weight":120,"odds":{"Rare":5235,"Epic":2964,"Legendary":1482,"Arcane":198,"Nameless":1},"enabled":True},
    "elite": {"name":"Golden","legacy_name":"Элитный","art_key":"golden","price":50000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "abyss": {"name":"Abyss","art_key":"abyss","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "frost": {"name":"Frost","art_key":"frost","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "phantom": {"name":"Phantom","art_key":"phantom","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "blaze": {"name":"Blaze","art_key":"blaze","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "blood": {"name":"Blood","art_key":"blood","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "blizzard": {"name":"Blizzard","art_key":"blizzard","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "relic": {"name":"Relic","art_key":"relic","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "apex": {"name":"Apex","art_key":"apex","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "ronin": {"name":"Ronin","art_key":"ronin","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "pharaoh": {"name":"Pharaoh","art_key":"pharaoh","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "cosmic": {"name":"Cosmic","art_key":"cosmic","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "carbon": {"name":"Carbon","art_key":"carbon","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "shadow": {"name":"Shadow","art_key":"shadow","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "leviathan": {"name":"Leviathan","art_key":"leviathan","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "cyber": {"name":"Cyber","art_key":"cyber","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "reactor": {"name":"Reactor","art_key":"reactor","price":0,"knife_weight":0,"odds":{},"enabled":False},
    "venom": {"name":"Venom","art_key":"venom","price":0,"knife_weight":0,"odds":{},"enabled":False},
}
CASE_DISPLAY_ORDER = ("abyss", "frost", "phantom", "blaze", "starter", "blood", "blizzard", "relic", "apex", "ronin", "pharaoh", "cosmic", "carbon", "premium", "shadow", "leviathan", "cyber", "reactor", "venom", "elite")
CASE_RARITIES = ("Rare", "Epic", "Legendary", "Arcane", "Nameless")
CASE_ITEM_TYPES = ("weapon_skin", "knife_skin", "glove_skin", "charm", "sticker")
CASE_RARITY_FACTORS = {
    "rare": 1000, "uncommon": 1500, "common": 2000, "epic": 500,
    "legendary": 200, "arcane": 50, "nameless": 5,
    "редкий": 1000, "необычный": 1500, "обычный": 2000,
    "эпический": 500, "легендарный": 200, "тайный": 50,
    "тайная": 50, "тайное": 50, "безымянный": 5,
    "безымянная": 5, "безымянное": 5,
}


def case_item_weight(item):
    rarity_key = str(item["rarity"] or "").casefold()
    return max(1, int(item["drop_weight"] or 1)) * CASE_RARITY_FACTORS.get(rarity_key, 100)


async def load_case_definitions(db):
    row = await db.fetchrow("SELECT value FROM runtime_settings WHERE key='case_definitions_v1'")
    if not row:
        defaults = json.loads(json.dumps(CASE_DEFINITIONS))
        await db.execute("INSERT INTO runtime_settings(key,value) VALUES('case_definitions_v1',$1) ON CONFLICT(key) DO NOTHING",
                         json.dumps(defaults, ensure_ascii=False))
        stored = {}
    else:
        try:
            stored = json.loads(row["value"])
            if not isinstance(stored, dict):
                raise ValueError("invalid case settings")
        except (TypeError, ValueError):
            stored = {}
    merged = json.loads(json.dumps(CASE_DEFINITIONS))
    for case_id, value in stored.items():
        if isinstance(value, dict):
            if case_id in merged:
                merged[case_id].update(value)
    return merged


@app.post("/api/cases")
async def cases_list(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    is_next_engine = str(body.get("engine", "")) == "next"
    async with pool.acquire() as db:
        definitions = await load_case_definitions(db)
        if is_next_engine:
            definitions = {key: definitions[key] for key in CASE_DISPLAY_ORDER if key in definitions}
        else:
            definitions = {key: definitions[key] for key in ("starter", "premium", "elite") if key in definitions}
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.image_url,
                m.game_model,m.skin_name,COALESCE(a.case_id,m.case_id) AS case_id,m.drop_weight
            FROM market_items m
            LEFT JOIN case_item_assignments a ON a.item_id=m.id
            WHERE m.enabled=TRUE AND COALESCE(a.case_id,m.case_id)=ANY($1::text[])
              AND m.item_type=ANY($2::text[]) AND m.image_url<>''
            ORDER BY COALESCE(a.case_id,m.case_id),m.id""",
            list(definitions.keys()), list(CASE_ITEM_TYPES))
        case_contents = {key: [] for key in definitions}
        for r in rows:
            case_contents[r["case_id"]].append({"id":int(r["id"]),"name":r["name"],"skin_name":r["skin_name"],
                "game_model":r["game_model"],"description":r["description"],"rarity":r["rarity"],
                "type":r["item_type"],"image_url":r["image_url"],"drop_weight":int(r["drop_weight"] or 1)})
        for case_id, contents in case_contents.items():
            knife_items = [item for item in contents if item["type"] == "knife_skin"]
            knife_total_weight = sum(case_item_weight(item) for item in knife_items)
            knife_budget = int(definitions[case_id].get("knife_weight", 0)) / 100
            for item in knife_items:
                item["drop_chance"] = round(knife_budget * case_item_weight(item) / knife_total_weight, 4) if knife_total_weight else 0
        recent = await db.fetch("""SELECT c.case_id,c.result_json,c.created_at
            FROM case_openings c
            WHERE c.telegram_id=$1
              AND COALESCE(c.result_json->'item'->>'name','') NOT IN
                ('Золотая корона','Джекпот','Аметистовая рамка','Золотая рамка','Ледяной ник','Рубиновый ник','Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд')
            ORDER BY c.id DESC LIMIT 8""",telegram_id)
    return {"cases":[{"id":key,"name":value["name"] if is_next_engine else value.get("legacy_name", value["name"]),"art_key":value["art_key"],
        "image_url":value.get("image_url") or "/static/next-engine/cases/"+value["art_key"]+".webp","enabled":bool(value.get("enabled",False)),
        "price_gold":str(value.get("price",0)),"odds":value.get("odds",{}),
        "knife_chance":int(value.get("knife_weight",0))/100,
        "items_count":len(case_contents[key]),
        "ready":bool(value.get("enabled",False) and len(case_contents[key])>0),
        "contents":case_contents[key]} for key,value in definitions.items()],
        "recent":[{"case_id":r["case_id"],"result":jsonb_object(r["result_json"]),"created_at":r["created_at"].isoformat()} for r in recent]}


@app.post("/api/cases/open")
async def case_open(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    case_id = str(body.get("case_id",""))
    request_id = str(body.get("requestId",""))[:100]
    if not request_id:
        raise HTTPException(400,"Не указан идентификатор открытия")
    async with pool.acquire() as db:
        async with db.transaction():
            previous = await db.fetchrow("SELECT telegram_id,result_json FROM case_openings WHERE request_id=$1",request_id)
            if previous:
                if int(previous["telegram_id"]) != int(telegram_id):
                    raise HTTPException(409,"Идентификатор открытия уже использован")
                return jsonb_object(previous["result_json"])
            definitions = await load_case_definitions(db)
            definition = definitions.get(case_id)
            if not definition:
                raise HTTPException(400,"Неизвестный кейс")
            if not definition.get("enabled") or int(definition.get("price",0)) <= 0:
                raise HTTPException(400,"Этот кейс пока не настроен владельцем.")
            if int(definition.get("knife_weight",0)) < 0 or int(definition.get("knife_weight",0)) >= 200:
                raise HTTPException(503,"Некорректный шанс выпадения ножей.")
            if sum(int(v) for v in definition.get("odds",{}).values()) + int(definition.get("knife_weight",0)) != 10000:
                raise HTTPException(503,"Шансы кейса ещё не настроены на 100%.")
            player = await db.fetchrow("SELECT gold,is_vip FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
            if not player:
                raise HTTPException(404,"Профиль не найден")
            balance = gold_to_int(player["gold"])
            price = int(definition["price"] * (0.5 if player["is_vip"] else 1))
            if balance < price:
                raise HTTPException(400,"Недостаточно GOLD для открытия кейса")
            rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.effect_value,m.image_url,
                    m.auctionable,m.tradable,m.game_model,m.skin_name,m.drop_weight
                FROM market_items m
                LEFT JOIN case_item_assignments a ON a.item_id=m.id
                WHERE m.enabled=TRUE AND COALESCE(a.case_id,m.case_id)=$1
                  AND m.item_type=ANY($2::text[]) AND m.image_url<>''
                ORDER BY CASE WHEN m.item_type='knife_skin' THEN 1 ELSE 0 END,m.id ASC""",case_id,list(CASE_ITEM_TYPES))
            knife_rows = [r for r in rows if r["item_type"] == "knife_skin"]
            non_knife_rows = [r for r in rows if r["item_type"] != "knife_skin"]
            if not rows:
                raise HTTPException(503,"В кейсе пока нет предметов с изображениями.")
            if not non_knife_rows and not knife_rows:
                raise HTTPException(503,"В кейсе пока нет доступных предметов.")
            if secrets.randbelow(10000) < int(definition["knife_weight"]):
                reward_pool = knife_rows
            else:
                odds = definition["odds"]
                rarity_roll = secrets.randbelow(sum(int(v) for v in odds.values()))
                cursor = 0
                selected_rarity = next(iter(odds))
                for rarity, weight in odds.items():
                    cursor += int(weight)
                    if rarity_roll < cursor:
                        selected_rarity = rarity
                        break
                rarity_aliases = {
                    "rare": {"rare", "редкий", "редкая", "редкое"},
                    "epic": {"epic", "эпический", "эпическая", "эпическое"},
                    "legendary": {"legendary", "легендарный", "легендарная", "легендарное"},
                    "arcane": {"arcane", "тайный", "тайная", "тайное"},
                    "nameless": {"nameless", "безымянный", "безымянная", "безымянное"},
                }
                wanted = rarity_aliases.get(str(selected_rarity).casefold(), {str(selected_rarity).casefold()})
                reward_pool = [r for r in non_knife_rows if str(r["rarity"]).casefold() in wanted]
                if not reward_pool:
                    available = {}
                    for row in non_knife_rows:
                        key = next((name for name, aliases in rarity_aliases.items() if str(row["rarity"]).casefold() in aliases), None)
                        if key and key in definition["odds"]:
                            available.setdefault(key, []).append(row)
                    if not available:
                        raise HTTPException(503,"В пуле кейса не настроены предметы с проверенной редкостью.")
                    selected_pool = {key: int(definition["odds"][key.title()]) for key in available}
                    fallback_roll = secrets.randbelow(sum(selected_pool.values()))
                    fallback_cursor = 0
                    selected_key = next(iter(available))
                    for key, weight in selected_pool.items():
                        fallback_cursor += weight
                        if fallback_roll < fallback_cursor:
                            selected_key = key
                            break
                    reward_pool = available[selected_key]
            # Individual knife weights combine official rarity and the owner's drop_weight.
            total_weight = sum(case_item_weight(r) for r in reward_pool)
            item_roll = secrets.randbelow(total_weight)
            reward = reward_pool[-1]
            for candidate in reward_pool:
                item_roll -= case_item_weight(candidate)
                if item_roll < 0:
                    reward = candidate
                    break
            inserted = await db.fetchval("""INSERT INTO player_inventory(telegram_id,item_id)
                VALUES($1,$2) ON CONFLICT DO NOTHING RETURNING item_id""",telegram_id,reward["id"])
            duplicate = inserted is None
            refund = int(price * 0.25) if duplicate else 0
            new_balance = balance - price + refund
            await db.execute("UPDATE players SET gold='G'||$2::text WHERE telegram_id=$1",telegram_id,str(new_balance))
            if refund:
                await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES($1,'case_duplicate',$2,'G'||$3::text,'Компенсация за повторный предмет',$4)""",
                    telegram_id,str(refund),str(new_balance),"case:"+request_id+":refund")
            case_name = definition["name"] if str(body.get("engine", "")) == "next" else definition.get("legacy_name", definition["name"])
            await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'case_open', $2,'G'||$3::text,$4,$5)""",
                telegram_id,str(-price),"G"+str(new_balance),"Открытие кейса: "+case_name,"case:"+request_id)
            result = {"success":True,"case_id":case_id,"case_name":case_name,
                "paid":str(price),"balance":"G"+str(new_balance),"duplicate":duplicate,
                "compensation":str(refund),"item":{"id":int(reward["id"]),"name":reward["name"],
                "skin_name":reward["skin_name"],"game_model":reward["game_model"],
                "description":reward["description"],"rarity":reward["rarity"],"type":reward["item_type"],
                "effect_value":reward["effect_value"],"image_url":reward["image_url"],
                "auctionable":bool(reward["auctionable"]),"tradable":bool(reward["tradable"])}}
            await db.execute("""INSERT INTO case_openings(request_id,telegram_id,case_id,paid_gold,item_id,result_json)
                VALUES($1,$2,$3,$4,$5,$6::jsonb)""",request_id,telegram_id,case_id,price,reward["id"],json.dumps(result,ensure_ascii=False))
    return result

@app.post("/api/upgrade")
async def skin_upgrade(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    action = str(body.get("action", "options")).lower()
    rarity_value = {"rare": 1.0, "uncommon": 0.75, "epic": 2.0, "legendary": 5.0, "arcane": 12.0, "nameless": 30.0,
                    "обычный": 0.75, "необычный": 0.75, "редкий": 1.0, "эпический": 2.0, "легендарный": 5.0, "тайный": 12.0, "мифический": 30.0}
    def item_value(row):
        rarity = str(row["rarity"] or "").strip().casefold()
        value = rarity_value.get(rarity, 1.0)
        if str(row["item_type"]) == "knife_skin":
            value *= 1.5
        return value
    def chance_for(source, target):
        return max(100, min(9000, int(8000 * item_value(source) / item_value(target))))
    async with pool.acquire() as db:
        if action == "options":
            try:
                source_id = int(body.get("source_id", 0))
            except (TypeError, ValueError):
                raise HTTPException(400, "Некорректный исходный предмет")
            source = await db.fetchrow("""SELECT m.id,m.name,m.rarity,m.item_type FROM market_items m
                JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2
                AND m.item_type IN ('weapon_skin','knife_skin')""", telegram_id, source_id)
            if not source:
                raise HTTPException(404, "Этот скин не найден в твоём инвентаре")
            targets = await db.fetch("""SELECT m.id,m.name,m.rarity,m.item_type,m.image_url
                FROM market_items m WHERE m.enabled=TRUE AND m.item_type IN ('weapon_skin','knife_skin')
                AND m.image_url<>'' AND m.id<>$1
                AND (CASE WHEN lower(m.rarity) IN ('nameless','мифический') THEN 30
                          WHEN lower(m.rarity) IN ('arcane','тайный') THEN 12
                          WHEN lower(m.rarity) IN ('legendary','легендарный') THEN 5
                          WHEN lower(m.rarity) IN ('epic','эпический') THEN 2
                          WHEN lower(m.rarity) IN ('rare','редкий') THEN 1 ELSE 0.75 END)
                    * CASE WHEN m.item_type='knife_skin' THEN 1.5 ELSE 1 END >
                    (CASE WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('nameless','мифический') THEN 30
                          WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('arcane','тайный') THEN 12
                          WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('legendary','легендарный') THEN 5
                          WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('epic','эпический') THEN 2
                          WHEN lower((SELECT rarity FROM market_items WHERE id=$1)) IN ('rare','редкий') THEN 1 ELSE 0.75 END)
                    * CASE WHEN (SELECT item_type FROM market_items WHERE id=$1)='knife_skin' THEN 1.5 ELSE 1 END
                AND NOT EXISTS(SELECT 1 FROM player_inventory i WHERE i.telegram_id=$2 AND i.item_id=m.id)
                AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
                AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
                ORDER BY m.id DESC LIMIT 300""", source_id, telegram_id)
            result = []
            for target in targets:
                chance = chance_for(source, target)
                if chance < 1000:
                    continue
                result.append({"id": int(target["id"]), "name": target["name"], "rarity": target["rarity"],
                    "type": target["item_type"], "image_url": target["image_url"], "chance_percent": round(chance / 100, 2)})
            result.sort(key=lambda item: (-item["chance_percent"], item["name"]))
            return {"source": {"id": int(source["id"]), "name": source["name"], "rarity": source["rarity"]}, "targets": result}
        if action != "attempt":
            raise HTTPException(400, "Неизвестное действие")
        try:
            source_id = int(body.get("source_id", 0))
            target_id = int(body.get("target_id", 0))
        except (TypeError, ValueError):
            raise HTTPException(400, "Некорректные предметы апгрейда")
        if source_id <= 0 or target_id <= 0 or source_id == target_id:
            raise HTTPException(400, "Выбери два разных скина")
        async with db.transaction():
            source = await db.fetchrow("""SELECT m.id,m.name,m.rarity,m.item_type FROM market_items m
                JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2
                AND m.item_type IN ('weapon_skin','knife_skin') FOR UPDATE OF i""", telegram_id, source_id)
            if not source:
                raise HTTPException(404, "Исходный скин уже отсутствует в инвентаре")
            target = await db.fetchrow("""SELECT id,name,rarity,item_type,image_url FROM market_items m
                WHERE id=$1 AND enabled=TRUE AND item_type IN ('weapon_skin','knife_skin') AND image_url<>''
                AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
                AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
                FOR UPDATE""", target_id)
            if not target:
                raise HTTPException(404, "Целевой скин больше недоступен")
            if item_value(target) <= item_value(source):
                raise HTTPException(400, "Целевой скин должен быть ценнее исходного")
            owned = await db.fetchval("SELECT 1 FROM player_inventory WHERE telegram_id=$1 AND item_id=$2", telegram_id, target_id)
            if owned:
                raise HTTPException(409, "Этот целевой скин уже есть в коллекции")
            blocked = await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE item_id=ANY($1::bigint[]) AND status='active')
                OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=ANY($1::bigint[]) OR requested_item_id=ANY($1::bigint[])))""", [source_id, target_id])
            if blocked:
                raise HTTPException(409, "Скин участвует в обмене или аукционе")
            chance = chance_for(source, target)
            success = secrets.randbelow(10000) < chance
            await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2", telegram_id, source_id)
            if success:
                await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING", telegram_id, target_id)
            await db.execute("""INSERT INTO account_events(telegram_id,event,details)
                VALUES($1,$2,$3::jsonb)""", telegram_id, "skin_upgrade_success" if success else "skin_upgrade_failed",
                json.dumps({"source_id":source_id,"target_id":target_id,"chance_percent":round(chance/100,2)}, ensure_ascii=False))
            return {"success": success, "chance_percent": round(chance / 100, 2),
                "source": {"id":source_id,"name":source["name"],"rarity":source["rarity"]},
                "item": {"id":int(target["id"]),"name":target["name"],"rarity":target["rarity"],
                         "type":target["item_type"],"image_url":target["image_url"]} if success else None}

@app.post("/api/market")
async def market_list(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        market_enabled = str(await db.fetchval("SELECT value FROM runtime_settings WHERE key='market_enabled'") or 'true').lower() == 'true'
        if not market_enabled:
            return {"items": [], "enabled": False}
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.price_gold,m.price_stars,m.rarity,
            m.item_type,m.effect_value,m.image_url,m.auctionable,m.tradable,m.game_model,m.skin_name,
            (SELECT COUNT(*) FROM transactions t WHERE t.kind='market' AND t.reference_id LIKE ('market:%:' || m.id::text || ':%')) AS purchase_count,
            EXISTS(SELECT 1 FROM player_inventory i WHERE i.telegram_id=$1 AND i.item_id=m.id) AS owned
            FROM market_items m WHERE m.enabled=TRUE AND m.case_id='' AND m.item_type IN ('weapon_skin','knife_skin','charm','sticker') ORDER BY m.id DESC""", telegram_id)
    return {"items":[{"id":r["id"],"name":r["name"],"description":r["description"],
        "price_gold":str(gold_to_int(r["price_gold"])),"price_stars":int(r["price_stars"]),
        "rarity":r["rarity"],"type":r["item_type"],"effect_value":r["effect_value"],"image_url":r["image_url"],"auctionable":bool(r["auctionable"]),"tradable":bool(r["tradable"]),
        "game_model":r["game_model"],"skin_name":r["skin_name"],"purchase_count":int(r["purchase_count"] or 0),"owned":bool(r["owned"])} for r in rows]}


@app.post("/api/market/buy")
async def market_buy(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    try:
        item_id = int(body.get("item_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный предмет")
    if item_id <= 0:
        raise HTTPException(400, "Некорректный предмет")

    # Lock the player row and perform the balance deduction, inventory insert and
    # transaction log in one SQL statement. This avoids several serial Neon round-trips.
    reference_id = "market:" + str(telegram_id) + ":" + str(item_id) + ":" + secrets.token_hex(8)
    async with pool.acquire() as db:
        market_enabled = str(await db.fetchval("SELECT value FROM runtime_settings WHERE key='market_enabled'") or 'true').lower() == 'true'
        if not market_enabled:
            raise HTTPException(503, "Рынок временно закрыт владельцем проекта")
        result = await db.fetchrow("""WITH locked_player AS MATERIALIZED (
                SELECT telegram_id, substring(gold from 2)::numeric AS balance, is_vip
                FROM players WHERE telegram_id=$1 FOR UPDATE
            ),
            selected_item AS MATERIALIZED (
                SELECT id, name, price_gold::numeric AS base_price
                FROM market_items
                WHERE id=$2 AND enabled=TRUE
                  AND COALESCE(case_id,'')='' AND item_type IN ('weapon_skin','knife_skin','charm','sticker')
            ),
            purchase_state AS MATERIALIZED (
                SELECT lp.balance, lp.is_vip, si.id, si.name,
                    CASE WHEN lp.is_vip THEN GREATEST(1,FLOOR(si.base_price/2))
                         ELSE si.base_price END AS price,
                    EXISTS(SELECT 1 FROM player_inventory i
                           WHERE i.telegram_id=$1 AND i.item_id=si.id) AS owned
                FROM locked_player lp CROSS JOIN selected_item si
            ),
            updated AS (
                UPDATE players p
                SET gold='G'||(ps.balance-ps.price)::text
                FROM purchase_state ps
                WHERE p.telegram_id=$1 AND NOT ps.owned AND ps.price>0 AND ps.balance>=ps.price
                RETURNING p.gold
            ),
            added AS (
                INSERT INTO player_inventory(telegram_id,item_id)
                SELECT $1,$2 FROM updated
                RETURNING item_id
            ),
            logged AS (
                INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                SELECT $1,'market',(-ps.price)::text,'G'||(ps.balance-ps.price)::text,
                    'Покупка: '||ps.name,$3
                FROM purchase_state ps CROSS JOIN added
                RETURNING id
            )
            SELECT EXISTS(SELECT 1 FROM locked_player) AS player_found,
                   EXISTS(SELECT 1 FROM selected_item) AS item_found,
                   COALESCE((SELECT owned FROM purchase_state LIMIT 1),FALSE) AS owned,
                   COALESCE((SELECT balance FROM purchase_state LIMIT 1),0) AS balance,
                   COALESCE((SELECT price FROM purchase_state LIMIT 1),0) AS price,
                   COALESCE((SELECT is_vip FROM purchase_state LIMIT 1),FALSE) AS is_vip,
                   (SELECT gold FROM updated LIMIT 1) AS new_balance,
                   EXISTS(SELECT 1 FROM logged) AS purchased""", telegram_id, item_id, reference_id)

    if not result["player_found"]:
        raise HTTPException(404, "Профиль не найден")
    if not result["item_found"]:
        raise HTTPException(404, "Предмет больше недоступен")
    if result["owned"]:
        raise HTTPException(409, "Этот предмет уже есть в инвентаре")
    if result["price"] <= 0:
        raise HTTPException(400, "Для этого предмета не настроена цена в GOLD")
    if result["balance"] < result["price"]:
        raise HTTPException(400, "Недостаточно GOLD для покупки")
    if not result["purchased"]:
        raise HTTPException(409, "Не удалось завершить покупку. Обнови инвентарь и попробуй снова.")
    return {"success": True, "balance": result["new_balance"], "paid": str(result["price"]),
            "vip_discount": bool(result["is_vip"]),
            "message": "Покупка успешна. Предмет добавлен в инвентарь."}



@app.post("/api/inventory")
async def inventory_list(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id=await authenticated_user(request)
    async with pool.acquire() as db:
        rows=await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.effect_value,m.image_url,m.auctionable,m.tradable,m.game_model,m.skin_name,
            (m.auctionable AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
             AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))) AS auction_available,
            (m.tradable AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
             AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))) AS trade_available,
            i.acquired_at,p.avatar,p.profile_frame,p.nickname_color,p.profile_prefix_item_id,p.profile_nickname_font,p.profile_nickname_effect,p.profile_decoration_item_id,
            EXISTS(SELECT 1 FROM player_equipped_case_items ei WHERE ei.telegram_id=i.telegram_id AND ei.item_id=m.id) AS case_equipped
            FROM player_inventory i JOIN market_items m ON m.id=i.item_id
            JOIN players p ON p.telegram_id=i.telegram_id
            WHERE i.telegram_id=$1 AND m.name NOT IN ('Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд','Ледяной ник') ORDER BY i.acquired_at DESC""",telegram_id)
        player=await db.fetchrow("SELECT avatar,profile_frame,nickname_color,profile_prefix_item_id,profile_nickname_font,profile_nickname_effect,profile_decoration_item_id FROM players WHERE telegram_id=$1",telegram_id)
    active={"avatar":player["avatar"],"frame":player["profile_frame"],"nickname_color":player["nickname_color"],"prefix_item_id":player["profile_prefix_item_id"],"nickname_font":player["profile_nickname_font"],"nickname_effect":player["profile_nickname_effect"],"decoration_item_id":player["profile_decoration_item_id"]}
    items=[]
    for r in rows:
        kind=r["item_type"]
        current={"avatar":r["avatar"],"frame":r["profile_frame"],"nickname_color":r["nickname_color"],"nickname_font":r["profile_nickname_font"],"nickname_effect":r["profile_nickname_effect"]}.get(kind,"")
        if kind=="prefix": equipped=int(r["id"])==int(r["profile_prefix_item_id"] or 0)
        elif kind=="decoration": equipped=int(r["id"])==int(r["profile_decoration_item_id"] or 0)
        elif kind=="nickname_color": equipped=bool(r["effect_value"] and (r["effect_value"]==r["profile_nickname_effect"] or r["effect_value"]==r["nickname_color"]))
        elif kind in {"avatar","frame","nickname_font"}: equipped=bool(r["effect_value"] and current==r["effect_value"])
        else: equipped=bool(r["case_equipped"])
        items.append({"id":r["id"],"name":r["name"],"description":r["description"],"rarity":r["rarity"],"game_model":r["game_model"],"skin_name":r["skin_name"],
            "type":kind,"effect_value":r["effect_value"],"image_url":r["image_url"],"auctionable":bool(r["auctionable"]),"tradable":bool(r["tradable"]),"auction_available":bool(r["auction_available"]),"trade_available":bool(r["trade_available"]),"equipped":equipped,
            "acquired_at":r["acquired_at"].isoformat()})
    return {"items":items,"active":active}


@app.post("/api/inventory/equip")
async def inventory_equip(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body,telegram_id=await authenticated_user(request)
    try:
        item_id=int(body.get("item_id",0))
    except (TypeError,ValueError):
        raise HTTPException(400,"Некорректный предмет")
    action=str(body.get("action","equip")).lower()
    if action not in {"equip","unequip"}:
        raise HTTPException(400,"Неизвестное действие")
    async with pool.acquire() as db:
        item=await db.fetchrow("""SELECT m.item_type,m.effect_value,m.image_url FROM market_items m
            JOIN player_inventory i ON i.item_id=m.id
            WHERE i.telegram_id=$1 AND m.id=$2""",telegram_id,item_id)
        if not item:
            raise HTTPException(404,"Предмет не найден в инвентаре")
        kind=item["item_type"]
        if kind=="decoration":
            await db.execute("UPDATE players SET profile_decoration_item_id=$1 WHERE telegram_id=$2",None if action=="unequip" else item_id,telegram_id)
            return {"success":True,"message":"Украшение снято" if action=="unequip" else "Украшение установлено на аватар"}
        if kind=="nickname_font":
            await db.execute("UPDATE players SET profile_nickname_font=$1 WHERE telegram_id=$2","default" if action=="unequip" else item["effect_value"],telegram_id)
            return {"success":True,"message":"Шрифт сброшен" if action=="unequip" else "Шрифт ника установлен"}
        if kind=="nickname_color":
            if action=="unequip":
                await db.execute("UPDATE players SET profile_nickname_effect='',nickname_color='' WHERE telegram_id=$1",telegram_id)
                return {"success":True,"message":"Цвет ника снят"}
            effect=item["effect_value"] if item["effect_value"] in {"gold","fire","ice","neon","rainbow","emerald","violet","crimson","ocean","aurora","silver","toxic","sunset"} else ""
            if effect:
                await db.execute("UPDATE players SET profile_nickname_effect=$1,nickname_color='' WHERE telegram_id=$2",effect,telegram_id)
                return {"success":True,"message":"Эффект ника установлен"}
            if not re.match(r"^#[0-9a-fA-F]{3,8}$",str(item["effect_value"] or "")):
                raise HTTPException(400,"Для цвета ника укажи корректный HEX-код")
            await db.execute("UPDATE players SET nickname_color=$1,profile_nickname_effect='' WHERE telegram_id=$2",item["effect_value"],telegram_id)
            return {"success":True,"message":"Цвет ника установлен"}
        if kind=="prefix":
            if action=="unequip":
                if str(telegram_id)==OWNER_TELEGRAM_ID or await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1)",telegram_id):
                    raise HTTPException(403,"Ролевой префикс нельзя снять")
                await db.execute("UPDATE players SET profile_prefix_item_id=NULL WHERE telegram_id=$1",telegram_id)
                return {"success":True,"message":"Префикс снят"}
            if str(telegram_id)==OWNER_TELEGRAM_ID:
                required_prefix_id=await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Разработчик' ORDER BY id LIMIT 1")
                if required_prefix_id and item_id!=int(required_prefix_id):
                    raise HTTPException(403,"Префикс разработчика является постоянным")
            elif await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1)",telegram_id):
                required_prefix_id=await db.fetchval("SELECT id FROM market_items WHERE name='Префикс · Администратор' ORDER BY id LIMIT 1")
                if required_prefix_id and item_id!=int(required_prefix_id):
                    raise HTTPException(403,"Префикс администратора закреплён за ролью")
            await db.execute("UPDATE players SET profile_prefix_item_id=$1 WHERE telegram_id=$2",item_id,telegram_id)
            return {"success":True,"message":"Префикс установлен рядом с ником"}
        if kind in {"avatar","frame"}:
            column="avatar" if kind=="avatar" else "profile_frame"
            if action=="unequip":
                await db.execute(f"UPDATE players SET {column}='' WHERE telegram_id=$1",telegram_id)
                return {"success":True,"message":"Предмет снят"}
            appearance=item["image_url"] if kind=="avatar" and item["image_url"] else item["effect_value"]
            if not appearance:
                raise HTTPException(400,"У предмета не настроен внешний вид")
            await db.execute(f"UPDATE players SET {column}=$1 WHERE telegram_id=$2",appearance,telegram_id)
            return {"success":True,"message":"Предмет применён к профилю"}
        if action=="unequip":
            await db.execute("DELETE FROM player_equipped_case_items WHERE telegram_id=$1 AND item_id=$2",telegram_id,item_id)
            return {"success":True,"message":"Предмет снят"}
        await db.execute("""INSERT INTO player_equipped_case_items(telegram_id,item_id,item_type) VALUES($1,$2,$3)
            ON CONFLICT(telegram_id,item_type) DO UPDATE SET item_id=EXCLUDED.item_id,created_at=NOW()""",telegram_id,item_id,kind)
        return {"success":True,"message":"Предмет надет"}


@app.post("/api/admin/cases")
async def admin_cases(request: Request):
    body, admin_id = await require_owner(request)
    action = str(body.get("action", "list"))
    async with pool.acquire() as db:
        definitions = await load_case_definitions(db)
        if action == "save":
            case_id = str(body.get("case_id", ""))
            if case_id not in definitions:
                raise HTTPException(400, "Неизвестный кейс")
            try:
                price = int(body.get("price_gold", 0))
                knife_weight = int(body.get("knife_weight", 0))
                odds_raw = body.get("odds", {})
                odds = {rarity: int(odds_raw.get(rarity, 0)) for rarity in CASE_RARITIES}
            except (TypeError, ValueError, AttributeError):
                raise HTTPException(400, "Цена и веса выпадения должны быть целыми числами")
            enabled = bool(body.get("enabled", False))
            if price < 0 or knife_weight < 0 or knife_weight >= 200 or any(v < 0 for v in odds.values()):
                raise HTTPException(400, "Цена и шансы должны быть неотрицательными; шанс ножей должен быть меньше 2%.")
            if enabled and (price <= 0 or sum(odds.values()) + knife_weight != 10000):
                raise HTTPException(400, "Для включения кейса задай цену и сумму весов ровно 10000 (включая шанс ножей).")
            definitions[case_id].update({"price": price, "knife_weight": knife_weight, "odds": odds, "enabled": enabled})
            await db.execute("UPDATE runtime_settings SET value=$1,updated_at=NOW() WHERE key='case_definitions_v1'",
                json.dumps(definitions, ensure_ascii=False))
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'case_config_save',$2::jsonb)",
                admin_id, json.dumps({"case_id": case_id, "enabled": enabled, "price": price}, ensure_ascii=False))
        return {"cases": [{"id": key, **definitions[key]} for key in CASE_DISPLAY_ORDER if key in definitions]}


@app.post("/api/admin/market")
async def admin_market(request: Request):
    body, admin_id = await require_owner(request)
    action=str(body.get("action","list"))
    async with pool.acquire() as db:
        if action=="toggle_market":
            current = str(await db.fetchval("SELECT value FROM runtime_settings WHERE key='market_enabled'") or 'true').lower() == 'true'
            market_enabled = not current
            await db.execute("INSERT INTO runtime_settings(key,value,updated_at) VALUES('market_enabled',$1,NOW()) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()", 'true' if market_enabled else 'false')
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'market_master_toggle',$2::jsonb)",admin_id,json.dumps({"enabled":market_enabled}))
        elif action=="toggle":
            item_id=int(body.get("id",0))
            await db.execute("UPDATE market_items SET enabled=NOT enabled,updated_at=NOW() WHERE id=$1",item_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id) VALUES($1,'market_toggle',$2)",admin_id,item_id)
        elif action=="delete":
            item_id=int(body.get("id",0))
            owned=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM player_inventory WHERE item_id=$1)
                OR EXISTS(SELECT 1 FROM daily_showcase_days WHERE item_id=$1)
                OR EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1)
                OR EXISTS(SELECT 1 FROM trade_offers WHERE offered_item_id=$1 OR requested_item_id=$1)""",item_id)
            if owned:
                await db.execute("UPDATE market_items SET enabled=FALSE,updated_at=NOW() WHERE id=$1",item_id)
            else:
                await db.execute("DELETE FROM market_items WHERE id=$1",item_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'market_delete',$2,$3::jsonb)",admin_id,item_id,json.dumps({"archived":bool(owned)}))
        elif action=="save":
            item_id=int(body.get("id",0) or 0)
            name=str(body.get("name","")).strip()[:100]
            description=str(body.get("description","")).strip()[:500]
            rarity=str(body.get("rarity","Обычный")).strip()[:40]
            item_type=str(body.get("item_type","collectible")).strip()
            case_id=str(body.get("case_id","")).strip()[:60]
            game_model=str(body.get("game_model","")).strip()[:100]
            skin_name=str(body.get("skin_name","")).strip()[:120]
            try: drop_weight=max(1,min(100000,int(body.get("drop_weight",100))))
            except (TypeError,ValueError): raise HTTPException(400,"Вес выпадения должен быть числом")
            effect_value=str(body.get("effect_value","")).strip()[:120]
            image_url=str(body.get("image_url","")).strip()[:1000]
            auctionable=bool(body.get("auctionable",True)); tradable=bool(body.get("tradable",True))
            if image_url and not image_url.startswith(("https://","http://","/static/items/")): raise HTTPException(400,"Изображение должно быть ссылкой HTTP(S) или локальным файлом каталога предметов")
            if item_type not in {"weapon_skin","knife_skin","glove_skin","charm","sticker"}: raise HTTPException(400,"Разрешены только предметы Standoff 2")
            if item_type in {"weapon_skin","knife_skin","glove_skin","charm","sticker"}:
                known_cases = await load_case_definitions(db)
                if case_id not in known_cases: raise HTTPException(400,"Выбери корректный кейс для предмета Standoff 2")
                if not game_model or not skin_name or not image_url: raise HTTPException(400,"Для предмета Standoff 2 нужны модель, название скина и ссылка на изображение")
            elif case_id or game_model or skin_name:
                raise HTTPException(400,"Поля Standoff 2 доступны только для игровых скинов, брелоков и наклеек")
            if item_type=="avatar" and not image_url and not effect_value: raise HTTPException(400,"Для аватара укажи ссылку на изображение")
            if item_type=="nickname_font" and effect_value not in {"default","serif","rounded","mono","display"}: raise HTTPException(400,"Выбери один из доступных шрифтов ника")
            if item_type=="nickname_color" and effect_value not in {"gold","fire","ice","neon","rainbow","emerald","violet","crimson","ocean","aurora","silver","toxic","sunset"} and not re.match(r"^#[0-9a-fA-F]{3,8}$",effect_value): raise HTTPException(400,"Для цвета/эффекта ника укажи HEX-код или один из эффектов: gold, fire, ice, neon, rainbow, emerald, violet, crimson, ocean, aurora, silver, toxic, sunset")
            if item_type=="decoration" and not effect_value and not image_url: raise HTTPException(400,"Для украшения укажи символ или ссылку на изображение")
            if item_type=="prefix" and (not effect_value or not description): raise HTTPException(400,"Для префикса укажи символ в значении эффекта и пояснение в описании")
            if item_type=="frame" and (len(effect_value) not in {4,7,9} or not effect_value.startswith("#") or any(ch not in "0123456789abcdefABCDEF" for ch in effect_value[1:])):
                raise HTTPException(400,"Для рамки укажи HEX-цвет, например #ffcc66")
            try: gold=int(body.get("price_gold",0)); stars=int(body.get("price_stars",0))
            except (TypeError,ValueError): raise HTTPException(400,"Цена должна быть числом")
            enabled=bool(body.get("enabled",True))
            if not name or gold<0 or stars<0: raise HTTPException(400,"Проверь название и цены")
            if item_id:
                await db.execute("""UPDATE market_items SET name=$1,description=$2,price_gold=$3,price_stars=$4,rarity=$5,enabled=$6,item_type=$7,effect_value=$8,image_url=$9,auctionable=$10,tradable=$11,case_id=$12,game_model=$13,skin_name=$14,drop_weight=$15,updated_at=NOW() WHERE id=$16""",name,description,str(gold),stars,rarity,enabled,item_type,effect_value,image_url,auctionable,tradable,case_id,game_model,skin_name,drop_weight,item_id)
            else:
                await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,image_url,auctionable,tradable,case_id,game_model,skin_name,drop_weight) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15)""",name,description,str(gold),stars,rarity,enabled,item_type,effect_value,image_url,auctionable,tradable,case_id,game_model,skin_name,drop_weight)
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'market_save',$2::jsonb)",admin_id,json.dumps({"id":item_id,"name":name}))
        market_enabled = str(await db.fetchval("SELECT value FROM runtime_settings WHERE key='market_enabled'") or 'true').lower() == 'true'
        rows=await db.fetch("""SELECT id,name,description,price_gold,price_stars,rarity,enabled,item_type,effect_value,image_url,auctionable,tradable,case_id,game_model,skin_name,drop_weight
            FROM market_items WHERE item_type IN ('weapon_skin','knife_skin','charm','sticker') ORDER BY id DESC""")
    return {"items":[{"id":r["id"],"name":r["name"],"description":r["description"],"price_gold":str(gold_to_int(r["price_gold"])),"price_stars":r["price_stars"],"rarity":r["rarity"],"enabled":r["enabled"],"type":r["item_type"],"effect_value":r["effect_value"],"image_url":r["image_url"],"auctionable":r["auctionable"],"tradable":r["tradable"],"case_id":r["case_id"],"game_model":r["game_model"],"skin_name":r["skin_name"],"drop_weight":r["drop_weight"]} for r in rows],"market_enabled":market_enabled}


@app.post("/api/admin/broadcast")
async def admin_broadcast(request: Request):
    body, admin_id = await require_owner(request)
    message_text = str(body.get("message", "")).strip()
    if not message_text or len(message_text) > 3500:
        raise HTTPException(400, "Сообщение должно содержать от 1 до 3500 символов")
    if not bot:
        raise HTTPException(503, "Telegram-бот не настроен")
    ids = await pool.fetch("SELECT telegram_id FROM players ORDER BY telegram_id")
    sent = 0
    failed = 0
    for row in ids:
        try:
            await bot.send_message(chat_id=row["telegram_id"], text=message_text)
            sent += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.04)
    async with pool.acquire() as db:
        await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'broadcast',$2::jsonb)",
            admin_id, json.dumps({"message":message_text[:500],"sent":sent,"failed":failed}))
    return {"sent":sent,"failed":failed,"total":len(ids)}





@app.post("/api/avatar/upload")
async def upload_avatar(request: Request):
    body,tid=await authenticated_user(request)
    data=str(body.get("data_url","")).strip()
    match=re.fullmatch(r"data:image/(png|jpeg|webp);base64,([A-Za-z0-9+/=]+)",data)
    if not match: raise HTTPException(400,"Поддерживаются только PNG, JPG и WEBP")
    try: raw=base64.b64decode(match.group(2),validate=True)
    except Exception: raise HTTPException(400,"Файл изображения повреждён")
    if len(raw)>400*1024: raise HTTPException(413,"Размер аватара не должен превышать 400 КБ")
    mime=match.group(1)
    valid=(mime=="png" and raw.startswith(b"\x89PNG\r\n\x1a\n")) or (mime=="jpeg" and raw.startswith(b"\xff\xd8\xff")) or (mime=="webp" and raw.startswith(b"RIFF") and raw[8:12]==b"WEBP")
    if not valid: raise HTTPException(400,"Формат файла не соответствует изображению")
    await pool.execute("UPDATE players SET avatar=$1 WHERE telegram_id=$2",data,tid)
    return {"success":True,"avatar":data}


@app.post("/api/account/delete")
async def delete_account(request: Request):
    _, telegram_id = await authenticated_user(request)
    if ADMIN_TELEGRAM_ID and str(telegram_id) == ADMIN_TELEGRAM_ID:
        raise HTTPException(400, "Владелец не может удалить аккаунт через эту функцию")
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow("SELECT is_deleted FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Аккаунт не найден")
            if player["is_deleted"]:
                return {"success": True}
            await db.execute("UPDATE players SET is_deleted=TRUE,deleted_at=NOW() WHERE telegram_id=$1", telegram_id)
            await db.execute("UPDATE trade_offers SET status='cancelled',updated_at=NOW() WHERE status='pending' AND (from_user=$1 OR to_user=$1)",telegram_id)
            await db.execute("UPDATE auction_listings SET status='cancelled' WHERE seller_id=$1 AND status='active' AND highest_bidder IS NULL",telegram_id)
            await db.execute("UPDATE auction_listings SET ends_at=NOW() WHERE seller_id=$1 AND status='active' AND highest_bidder IS NOT NULL",telegram_id)
            bids=await db.fetch("SELECT id,current_bid FROM auction_listings WHERE highest_bidder=$1 AND status='active' FOR UPDATE",telegram_id)
            for bid_row in bids:
                amount=gold_to_int(bid_row["current_bid"])
                if amount:
                    current=await db.fetchval("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
                    balance=gold_to_int(current)+amount
                    await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(balance),telegram_id)
                    await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Возврат ставки при удалении аккаунта',$4)",telegram_id,str(amount),"G"+str(balance),"auction:delete-refund:"+str(bid_row["id"])+":"+secrets.token_hex(4))
                await db.execute("UPDATE auction_listings SET highest_bidder=NULL,current_bid='0' WHERE id=$1",bid_row["id"])
            await db.execute("INSERT INTO account_events(telegram_id,event) VALUES($1,'deleted')", telegram_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'account_deleted',$2,'{}'::jsonb)", int(ADMIN_TELEGRAM_ID or 0), telegram_id)
    return {"success": True, "message": "Аккаунт удалён. Для восстановления обратись к владельцу."}


@app.post("/api/admin/deleted-accounts")
async def admin_deleted_accounts(request: Request):
    _, admin_id = await require_owner(request)
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT telegram_id,player_id,username,first_name,deleted_at
            FROM players WHERE is_deleted=TRUE ORDER BY deleted_at DESC LIMIT 100""")
    return {"players":[{"telegram_id":r["telegram_id"],"player_id":r["player_id"],"username":r["username"],
        "first_name":r["first_name"],"deleted_at":r["deleted_at"].isoformat() if r["deleted_at"] else None} for r in rows]}


@app.post("/api/admin/account/restore")
async def admin_restore_account(request: Request):
    body, admin_id = await require_owner(request)
    try: target_id=int(body.get("telegram_id",0))
    except (TypeError,ValueError): raise HTTPException(400,"Некорректный Telegram ID")
    async with pool.acquire() as db:
        async with db.transaction():
            row=await db.fetchrow("SELECT is_deleted FROM players WHERE telegram_id=$1 FOR UPDATE",target_id)
            if not row: raise HTTPException(404,"Аккаунт не найден")
            if not row["is_deleted"]: raise HTTPException(409,"Аккаунт уже активен")
            await db.execute("UPDATE players SET is_deleted=FALSE,deleted_at=NULL WHERE telegram_id=$1",target_id)
            await db.execute("INSERT INTO account_events(telegram_id,event,details) VALUES($1,'restored',$2::jsonb)",target_id,json.dumps({"admin_id":admin_id}))
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'account_restored',$2,'{}'::jsonb)",admin_id,target_id)
    return {"success":True,"message":"Аккаунт восстановлен. Прогресс и баланс сохранены."}


@app.post("/api/admin/account/reset")
async def admin_reset_account(request: Request):
    body, admin_id = await require_owner(request)
    scope = str(body.get("scope", "")).strip().lower()
    confirmation = str(body.get("confirmation", "")).strip()
    if scope == "player":
        try:
            target_id = int(body.get("target_id", 0))
        except (TypeError, ValueError):
            raise HTTPException(400, "Некорректный Telegram ID")
        if target_id <= 0:
            raise HTTPException(400, "Некорректный Telegram ID")
        if confirmation != "ОБНУЛИТЬ АККАУНТ " + str(target_id):
            raise HTTPException(400, "Подтверждение не совпадает. Аккаунт не изменён.")
    elif scope == "all":
        target_id = None
        if confirmation != "ОБНУЛИТЬ ВСЕ АККАУНТЫ":
            raise HTTPException(400, "Подтверждение не совпадает. Аккаунты не изменены.")
    else:
        raise HTTPException(400, "Неизвестный режим сброса")

    async with pool.acquire() as db:
        async with db.transaction():
            if scope == "player":
                player = await db.fetchrow(
                    "SELECT telegram_id FROM players WHERE telegram_id=$1 FOR UPDATE", target_id
                )
                if not player:
                    raise HTTPException(404, "Игрок не найден")
                target_ids = [target_id]
                # Cancel marketplace activity involving this player without creating refunds.
                await db.execute("""UPDATE trade_offers SET status='cancelled',updated_at=NOW()
                    WHERE status='pending' AND (from_user=$1 OR to_user=$1)""", target_id)
                await db.execute("""UPDATE auction_listings
                    SET status=CASE WHEN seller_id=$1 THEN 'cancelled' ELSE status END,
                        highest_bidder=CASE WHEN highest_bidder=$1 THEN NULL ELSE highest_bidder END,
                        current_bid=CASE WHEN highest_bidder=$1 THEN '0' ELSE current_bid END
                    WHERE status='active' AND (seller_id=$1 OR highest_bidder=$1)""", target_id)
            else:
                target_ids = [int(row["telegram_id"]) for row in await db.fetch(
                    "SELECT telegram_id FROM players ORDER BY telegram_id FOR UPDATE"
                )]
                await db.execute("UPDATE trade_offers SET status='cancelled',updated_at=NOW() WHERE status='pending'")
                await db.execute("""UPDATE auction_listings SET status='cancelled',
                    highest_bidder=NULL,current_bid='0' WHERE status='active'""")

            # Remove all player-owned history and progress. Shared catalog/settings remain untouched.
            player_tables = (
                "slot_games", "casino_games", "crash_bets", "transactions",
                "daily_claims", "progress_claims", "player_task_titles", "player_equipped_titles",
                "player_inventory", "player_equipped_case_items", "promo_code_claims", "global_chat_messages", "chat_mutes",
            )
            for table in player_tables:
                if scope == "all":
                    await db.execute(f"DELETE FROM {table}")
                else:
                    await db.execute(f"DELETE FROM {table} WHERE telegram_id=$1", target_id)

            if scope == "all":
                await db.execute("""UPDATE players SET gold='G1000',xp=0,level=1,
                    is_banned=FALSE,is_deleted=FALSE,deleted_at=NULL,ban_reason='',ban_until=NULL,
                    warning_count=0,is_vip=FALSE,avatar='',profile_frame='',nickname_color='',
                    profile_prefix_item_id=NULL,profile_nickname_font='default',
                    profile_nickname_effect='',profile_decoration_item_id=NULL""")
                await db.execute("""UPDATE player_records SET gold_balance=1000,games_played=0,wins=0,
                    biggest_win=0,updated_at=NOW()""")
                await db.execute("UPDATE promo_codes SET used_count=0")
                await db.execute("""INSERT INTO admin_actions(admin_id,action,details)
                    VALUES($1,'accounts_reset_all',$2::jsonb)""",
                    admin_id, json.dumps({"accounts": len(target_ids), "preserved": ["telegram_id", "player_id", "admin_users", "identity"]}))
            else:
                await db.execute("""UPDATE players SET gold='G1000',xp=0,level=1,
                    is_banned=FALSE,is_deleted=FALSE,deleted_at=NULL,ban_reason='',ban_until=NULL,
                    warning_count=0,is_vip=FALSE,avatar='',profile_frame='',nickname_color='',
                    profile_prefix_item_id=NULL,profile_nickname_font='default',
                    profile_nickname_effect='',profile_decoration_item_id=NULL
                    WHERE telegram_id=$1""", target_id)
                await db.execute("""UPDATE player_records SET gold_balance=1000,games_played=0,wins=0,
                    biggest_win=0,updated_at=NOW() WHERE telegram_id=$1""", target_id)
                await db.execute("""UPDATE promo_codes SET used_count=(
                    SELECT COUNT(*) FROM promo_code_claims WHERE code_id=promo_codes.id)""")
                await db.execute("""INSERT INTO account_events(telegram_id,event,details)
                    VALUES($1,'account_reset',$2::jsonb)""",
                    target_id, json.dumps({"admin_id": admin_id}))
                await db.execute("""INSERT INTO admin_actions(admin_id,action,target_id,details)
                    VALUES($1,'account_reset',$2,$3::jsonb)""",
                    admin_id, target_id, json.dumps({"scope": "player"}))

    return {"success": True, "scope": scope, "accounts": len(target_ids),
        "message": ("Все аккаунты возвращены к начальному состоянию." if scope == "all" else "Аккаунт игрока возвращён к начальному состоянию.") +
        " Telegram-привязки и постоянные ID сохранены."}


@app.post("/api/activity")
async def activity_history(request: Request):
    body, telegram_id = await authenticated_user(request)
    category=str(body.get("category","all"))
    date_from=str(body.get("date_from",""))[:10] or None
    date_to=str(body.get("date_to",""))[:10] or None
    async with pool.acquire() as db:
        tx=await db.fetch("""SELECT kind AS category,amount::numeric AS amount,description,created_at
            FROM transactions WHERE telegram_id=$1 AND kind<>'game'
            AND ($2='all' OR ($2='purchases' AND kind IN ('market','purchase')) OR
                 ($2='spending' AND amount::numeric<0) OR ($2='credits' AND amount::numeric>0) OR
                 ($2='trades' AND kind='trade') OR ($2='auction' AND kind='auction'))
            AND ($3::date IS NULL OR created_at >= $3::date)
            AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            ORDER BY created_at DESC LIMIT 100""",telegram_id,category,date_from,date_to)
        games=await db.fetch("""SELECT 'game' AS category,net::numeric AS amount,
            CASE WHEN net::numeric>0 THEN 'Выигрыш · '||game ELSE 'Проигрыш · '||game END AS description,created_at
            FROM casino_games WHERE telegram_id=$1 AND
            ($2='all' OR ($2='wins' AND net::numeric>0) OR ($2='losses' AND net::numeric<0))
            AND ($3::date IS NULL OR created_at >= $3::date) AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            UNION ALL
            SELECT 'game',net::numeric,CASE WHEN net::numeric>0 THEN 'Выигрыш · Слоты' ELSE 'Проигрыш · Слоты' END,created_at
            FROM slot_games WHERE telegram_id=$1 AND
            ($2='all' OR ($2='wins' AND net::numeric>0) OR ($2='losses' AND net::numeric<0))
            AND ($3::date IS NULL OR created_at >= $3::date) AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            ORDER BY created_at DESC LIMIT 100""",telegram_id,category,date_from,date_to)
    items=[{"category":r["category"],"amount":int(r["amount"]),"description":r["description"],"created_at":r["created_at"].isoformat()} for r in list(tx)+list(games)]
    items.sort(key=lambda x:x["created_at"],reverse=True)
    return {"items":items[:150]}


@app.post("/api/promo/redeem")
async def redeem_promo(request: Request):
    body, telegram_id = await authenticated_user(request)
    code=str(body.get("code","")).strip().upper()[:40]
    if not code: raise HTTPException(400,"Введи промокод")
    async with pool.acquire() as db:
        async with db.transaction():
            promo=await db.fetchrow("SELECT * FROM promo_codes WHERE code=$1 AND enabled=TRUE AND (expires_at IS NULL OR expires_at>NOW()) FOR UPDATE",code)
            if not promo: raise HTTPException(404,"Промокод не найден или срок его действия истёк")
            if promo["max_uses"]>0 and promo["used_count"]>=promo["max_uses"]: raise HTTPException(409,"Лимит активаций промокода исчерпан")
            already=await db.fetchval("SELECT EXISTS(SELECT 1 FROM promo_code_claims WHERE code_id=$1 AND telegram_id=$2)",promo["id"],telegram_id)
            if already: raise HTTPException(409,"Ты уже активировал этот промокод")
            player=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
            amount=gold_to_int(promo["reward_gold"]); balance=gold_to_int(player["gold"])+amount
            await db.execute("INSERT INTO promo_code_claims(code_id,telegram_id) VALUES($1,$2)",promo["id"],telegram_id)
            await db.execute("UPDATE promo_codes SET used_count=used_count+1 WHERE id=$1",promo["id"])
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(balance),telegram_id)
            await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'promo',$2,$3,$4,$5)",telegram_id,str(amount),"G"+str(balance),"Промокод: "+code,"promo:"+str(promo["id"])+":"+str(telegram_id))
    return {"success":True,"amount":amount,"balance":str(balance),"message":"Промокод активирован!"}


@app.post("/api/admin/promos")
async def admin_promos(request: Request):
    body, admin_id=await require_owner(request)
    action=str(body.get("action","list"))
    async with pool.acquire() as db:
        if action=="save":
            promo_id=int(body.get("id",0) or 0)
            code=str(body.get("code","")).strip().upper()[:40]
            try: reward=int(body.get("reward_gold",0)); limit=int(body.get("max_uses",0))
            except (TypeError,ValueError): raise HTTPException(400,"Награда и лимит должны быть числами")
            if not code or not code.replace("_","").isalnum() or reward<=0 or limit<0: raise HTTPException(400,"Проверь код, награду и лимит")
            expires_raw=str(body.get("expires_at","")).strip()
            expires=datetime.fromisoformat(expires_raw.replace("Z","+00:00")) if expires_raw else None
            if expires and expires.tzinfo is None: expires=expires.replace(tzinfo=timezone.utc)
            if promo_id:
                await db.execute("UPDATE promo_codes SET code=$1,reward_gold=$2,max_uses=$3,expires_at=$4,enabled=$5 WHERE id=$6",code,str(reward),limit,expires,bool(body.get("enabled",True)),promo_id)
            else:
                await db.execute("INSERT INTO promo_codes(code,reward_gold,max_uses,expires_at) VALUES($1,$2,$3,$4)",code,str(reward),limit,expires)
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'promo_save',$2::jsonb)",admin_id,json.dumps({"code":code,"reward":reward,"max_uses":limit}))
        elif action=="toggle":
            promo_id=int(body.get("id",0))
            await db.execute("UPDATE promo_codes SET enabled=NOT enabled WHERE id=$1",promo_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id) VALUES($1,'promo_toggle',$2)",admin_id,promo_id)
        elif action=="delete":
            promo_id=int(body.get("id",0))
            await db.execute("DELETE FROM promo_code_claims WHERE code_id=$1",promo_id)
            await db.execute("DELETE FROM promo_codes WHERE id=$1",promo_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id) VALUES($1,'promo_delete',$2)",admin_id,promo_id)
        rows=await db.fetch("SELECT id,code,reward_gold,max_uses,used_count,enabled,expires_at FROM promo_codes ORDER BY id DESC")
    return {"promos":[{"id":r["id"],"code":r["code"],"reward_gold":str(gold_to_int(r["reward_gold"])),"max_uses":r["max_uses"],"used_count":r["used_count"],"enabled":r["enabled"],"expires_at":r["expires_at"].isoformat() if r["expires_at"] else None} for r in rows]}


@app.post("/api/daily-showcase")
async def daily_showcase(request: Request):
    _, telegram_id=await authenticated_user(request)
    async with pool.acquire() as db:
        async with db.transaction():
            day=await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
            chosen=await db.fetchval("SELECT item_id FROM daily_showcase_days WHERE show_date=$1",day)
            if chosen is None:
                count=await db.fetchval("SELECT COUNT(*) FROM market_items WHERE enabled=TRUE")
                if count:
                    offset=await db.fetchval("SELECT (EXTRACT(EPOCH FROM $1::date)::bigint / 86400) % $2",day,count)
                    candidate=await db.fetchval("SELECT id FROM market_items WHERE enabled=TRUE ORDER BY id OFFSET $1 LIMIT 1",int(offset))
                    if candidate is not None:
                        await db.execute("INSERT INTO daily_showcase_days(show_date,item_id) VALUES($1,$2) ON CONFLICT(show_date) DO NOTHING",day,candidate)
                        chosen=await db.fetchval("SELECT item_id FROM daily_showcase_days WHERE show_date=$1",day)
            row=await db.fetchrow("""SELECT id,name,description,price_gold,price_stars,rarity,item_type,effect_value,image_url,
                EXISTS(SELECT 1 FROM player_inventory i WHERE i.telegram_id=$2 AND i.item_id=market_items.id) AS owned
                FROM market_items WHERE id=$1""",chosen,telegram_id) if chosen else None
            if row:
                item={"id":row["id"],"name":row["name"],"description":row["description"],"price_gold":str(gold_to_int(row["price_gold"])),"price_stars":row["price_stars"],"rarity":row["rarity"],"type":row["item_type"],"effect_value":row["effect_value"],"image_url":row["image_url"],"owned":bool(row["owned"])}
            else:
                item=None
        leaders=await db.fetch("""WITH daily AS (
            SELECT telegram_id,SUM(net::numeric) AS net FROM (
                SELECT telegram_id,net,created_at FROM slot_games
                UNION ALL SELECT telegram_id,net,created_at FROM casino_games
            ) g WHERE created_at >= (NOW() AT TIME ZONE 'UTC')::date
            GROUP BY telegram_id HAVING COUNT(*)>0
        ) SELECT p.player_id,p.first_name,p.username,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,d.net,
          CASE WHEN p.telegram_id::text=$1 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE((SELECT string_agg(et.title,' · ' ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),COALESCE(mi.effect_value,'')) END AS prefix_value,
          CASE WHEN p.telegram_id::text=$1 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' ELSE COALESCE(mi.description,'') END AS prefix_description
          FROM daily d JOIN players p ON p.telegram_id=d.telegram_id
          LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
          LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
          WHERE p.is_deleted=FALSE ORDER BY d.net DESC LIMIT 3""",OWNER_TELEGRAM_ID)
    return {"item":item,"leaders":[{"id":r["player_id"],"name":r["first_name"] or r["username"] or "Игрок","prefix":r["prefix_value"] or "","prefix_description":r["prefix_description"] or "","nickname_color":r["nickname_color"] or "","nickname_font":r["profile_nickname_font"] or "default","nickname_effect":r["profile_nickname_effect"] or "","net":str(int(r["net"]))} for r in leaders],"refresh_at":"00:00 UTC"}


async def auction_settlement_loop():
    while True:
        try: await settle_expired_auctions()
        except Exception: log.exception("Auction settlement failed")
        await asyncio.sleep(30)


async def settle_expired_auctions():
    async with pool.acquire() as db:
        async with db.transaction():
            rows=await db.fetch("SELECT id,seller_id,item_id,current_bid,highest_bidder FROM auction_listings WHERE status='active' AND ends_at<=NOW() FOR UPDATE SKIP LOCKED")
            for r in rows:
                if r["highest_bidder"] and gold_to_int(r["current_bid"])>0:
                    amount=gold_to_int(r["current_bid"])
                    seller=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",r["seller_id"])
                    if seller:
                        bal=gold_to_int(seller["gold"])+amount
                        await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(bal),r["seller_id"])
                        await db.execute("UPDATE player_inventory SET telegram_id=$1 WHERE telegram_id=$2 AND item_id=$3",r["highest_bidder"],r["seller_id"],r["item_id"])
                        await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Продажа предмета на аукционе',$4)",r["seller_id"],str(amount),"G"+str(bal),"auction:seller:"+str(r["id"]))
                await db.execute("UPDATE auction_listings SET status='finished' WHERE id=$1",r["id"])


@app.post("/api/auction")
async def auction_api(request: Request):
    body,tid=await authenticated_user(request)
    action=str(body.get("action","list"))
    if action != "list":
        raise HTTPException(503, "Аукцион временно закрыт вместе с рынком")
    async with pool.acquire() as db:
        if action=="create":
            try: item_id=int(body.get("item_id",0)); start=int(body.get("starting_price",0)); hours=int(body.get("hours",24))
            except (TypeError,ValueError): raise HTTPException(400,"Проверь цену и срок")
            if start<10000 or not 1<=hours<=72: raise HTTPException(400,"Минимум 10 000 GOLD, срок 1–72 часа")
            async with db.transaction():
                item=await db.fetchrow("SELECT m.auctionable FROM market_items m JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2 FOR UPDATE",tid,item_id)
                if not item or not item["auctionable"]: raise HTTPException(403,"Предмет нельзя выставить на аукцион")
                locked=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1 AND status='active')
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=$1 OR requested_item_id=$1))""",item_id)
                if locked: raise HTTPException(409,"Предмет уже участвует в другой операции")
                await db.execute("INSERT INTO auction_listings(seller_id,item_id,starting_price,ends_at) VALUES($1,$2,$3,NOW()+($4::text||' hours')::interval)",tid,item_id,str(start),hours)
        elif action=="bid":
            try: lid=int(body.get("listing_id",0)); bid=int(body.get("bid",0))
            except (TypeError,ValueError): raise HTTPException(400,"Некорректная ставка")
            async with db.transaction():
                a=await db.fetchrow("SELECT * FROM auction_listings WHERE id=$1 AND status='active' FOR UPDATE",lid)
                if not a or a["ends_at"]<=datetime.now(timezone.utc): raise HTTPException(404,"Аукцион завершён")
                if a["seller_id"]==tid: raise HTTPException(400,"Нельзя делать ставку на свой предмет")
                already_owns=await db.fetchval("SELECT EXISTS(SELECT 1 FROM player_inventory WHERE telegram_id=$1 AND item_id=$2)",tid,a["item_id"])
                if already_owns: raise HTTPException(409,"У тебя уже есть этот предмет")
                minimum=max(gold_to_int(a["starting_price"]),gold_to_int(a["current_bid"])+1)
                if bid<minimum: raise HTTPException(400,"Минимальная ставка: "+str(minimum)+" GOLD")
                p=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",tid)
                if gold_to_int(p["gold"])<bid: raise HTTPException(400,"Недостаточно GOLD")
                bal=gold_to_int(p["gold"])-bid
                await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(bal),tid)
                await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Ставка на аукционе',$4)",tid,str(-bid),"G"+str(bal),"auction:bid:"+str(lid)+":"+str(tid)+":"+secrets.token_hex(4))
                if a["highest_bidder"]:
                    oldid=a["highest_bidder"]; oldbid=gold_to_int(a["current_bid"])
                    old=await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE",oldid)
                    if old:
                        oldbal=gold_to_int(old["gold"])+oldbid
                        await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(oldbal),oldid)
                        await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'auction',$2,$3,'Возврат перебитой ставки',$4)",oldid,str(oldbid),"G"+str(oldbal),"auction:refund:"+str(lid)+":"+str(oldid)+":"+secrets.token_hex(4))
                await db.execute("UPDATE auction_listings SET current_bid=$1,highest_bidder=$2 WHERE id=$3",str(bid),tid,lid)
        elif action=="cancel":
            lid=int(body.get("listing_id",0))
            await db.execute("UPDATE auction_listings SET status='cancelled' WHERE id=$1 AND seller_id=$2 AND status='active' AND highest_bidder IS NULL",lid,tid)
        elif action!="list": raise HTTPException(400,"Неизвестное действие")
    await settle_expired_auctions()
    async with pool.acquire() as db:
        rows=await db.fetch("""SELECT a.id,a.item_id,a.starting_price,a.current_bid,a.highest_bidder,a.ends_at,m.name,m.rarity,m.image_url,
            p.player_id AS seller_player_id,p.first_name AS seller_name FROM auction_listings a
            JOIN market_items m ON m.id=a.item_id JOIN players p ON p.telegram_id=a.seller_id
            WHERE a.status='active' ORDER BY a.ends_at LIMIT 100""")
    balance=await pool.fetchval("SELECT gold FROM players WHERE telegram_id=$1",tid)
    return {"balance":str(gold_to_int(balance)),"auctions":[{"id":r["id"],"item_id":r["item_id"],"name":r["name"],"rarity":r["rarity"],"image_url":r["image_url"],
        "starting_price":gold_to_int(r["starting_price"]),"current_bid":gold_to_int(r["current_bid"]),
        "has_bid":bool(r["highest_bidder"]),"seller_id":r["seller_player_id"],"seller_name":r["seller_name"] or "Игрок",
        "ends_at":r["ends_at"].isoformat()} for r in rows]}


@app.post("/api/trades")
async def trades_api(request: Request):
    body,tid=await authenticated_user(request)
    action=str(body.get("action","list"))
    if action != "list":
        raise HTTPException(503, "Обмены временно закрыты вместе с рынком")
    async with pool.acquire() as db:
        if action=="create":
            try: to_id=int(body.get("to_player_id",0)); offered=int(body.get("offered_item_id",0)); requested=int(body.get("requested_item_id",0))
            except (TypeError,ValueError): raise HTTPException(400,"Проверь ID игрока и предметы")
            target=await db.fetchval("SELECT telegram_id FROM players WHERE player_id=$1 AND is_deleted=FALSE",to_id)
            if not target or target==tid: raise HTTPException(404,"Игрок не найден")
            async with db.transaction():
                valid=offered>0 and requested>0 and offered!=requested and await db.fetchval("SELECT COUNT(*)=2 AND COALESCE(BOOL_AND(tradable),FALSE) FROM market_items WHERE id=ANY($1::bigint[])",[offered,requested])
                if not valid:
                    raise HTTPException(400,"Один из выбранных предметов не разрешён для обмена")
                locked_rows=await db.fetch("SELECT telegram_id,item_id FROM player_inventory WHERE (telegram_id=$1 AND item_id=$2) OR (telegram_id=$3 AND item_id=$4) FOR UPDATE",tid,offered,target,requested)
                owned={(int(row["telegram_id"]),int(row["item_id"])) for row in locked_rows}
                if (int(tid),offered) not in owned or (int(target),requested) not in owned:
                    raise HTTPException(409,"Проверь: твой предмет и предмет игрока должны быть в их инвентарях")
                locked=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE status='active' AND item_id=ANY($1::bigint[]))
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=ANY($1::bigint[]) OR requested_item_id=ANY($1::bigint[])))""",[offered,requested])
                if locked: raise HTTPException(409,"Один из предметов уже участвует в сделке")
                await db.execute("INSERT INTO trade_offers(from_user,to_user,offered_item_id,requested_item_id) VALUES($1,$2,$3,$4)",tid,target,offered,requested)
        elif action=="accept":
            offer_id=int(body.get("offer_id",0))
            async with db.transaction():
                o=await db.fetchrow("SELECT * FROM trade_offers WHERE id=$1 AND to_user=$2 AND status='pending' FOR UPDATE",offer_id,tid)
                if not o: raise HTTPException(404,"Предложение не найдено")
                owned_rows=await db.fetch("SELECT telegram_id,item_id FROM player_inventory WHERE (telegram_id=$1 AND item_id=$2) OR (telegram_id=$3 AND item_id=$4) FOR UPDATE",o["from_user"],o["offered_item_id"],tid,o["requested_item_id"])
                if len(owned_rows)!=2: raise HTTPException(409,"Предмет больше не принадлежит участнику")
                item_ids=[o["offered_item_id"],o["requested_item_id"]]
                tradable=await db.fetchval("SELECT COUNT(*)=2 AND COALESCE(BOOL_AND(tradable),FALSE) FROM market_items WHERE id=ANY($1::bigint[])",item_ids)
                if not tradable: raise HTTPException(409,"Один из предметов больше нельзя обменивать")
                locked=await db.fetchval("""SELECT EXISTS(SELECT 1 FROM auction_listings WHERE status='active' AND item_id=ANY($1::bigint[]))
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND id<>$2 AND (offered_item_id=ANY($1::bigint[]) OR requested_item_id=ANY($1::bigint[])))""",item_ids,offer_id)
                if locked: raise HTTPException(409,"Один из предметов уже участвует в другой сделке")
                await db.execute("DELETE FROM player_inventory WHERE (telegram_id=$1 AND item_id=$2) OR (telegram_id=$3 AND item_id=$4)",o["from_user"],o["offered_item_id"],tid,o["requested_item_id"])
                await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2),($3,$4)",o["from_user"],o["requested_item_id"],tid,o["offered_item_id"])
                await db.execute("UPDATE trade_offers SET status='accepted',updated_at=NOW() WHERE id=$1",offer_id)
                await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'trade','0',(SELECT gold FROM players WHERE telegram_id=$1),'Обмен предметами',$2)",o["from_user"],"trade:"+str(offer_id)+":from")
                await db.execute("INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id) VALUES($1,'trade','0',(SELECT gold FROM players WHERE telegram_id=$1),'Обмен предметами',$2)",tid,"trade:"+str(offer_id)+":to")
        elif action=="reject":
            await db.execute("UPDATE trade_offers SET status='rejected',updated_at=NOW() WHERE id=$1 AND to_user=$2 AND status='pending'",int(body.get("offer_id",0)),tid)
        elif action=="cancel":
            await db.execute("UPDATE trade_offers SET status='cancelled',updated_at=NOW() WHERE id=$1 AND from_user=$2 AND status='pending'",int(body.get("offer_id",0)),tid)
        elif action!="list": raise HTTPException(400,"Неизвестное действие")
    async with pool.acquire() as db:
        me=await db.fetchval("SELECT player_id FROM players WHERE telegram_id=$1",tid)
        rows=await db.fetch("""SELECT t.id,t.from_user,t.to_user,t.offered_item_id,t.requested_item_id,t.status,t.created_at,
            p1.player_id AS from_player,p1.first_name AS from_name,p2.player_id AS to_player,p2.first_name AS to_name,
            m1.name AS offered_name,m2.name AS requested_name FROM trade_offers t
            JOIN players p1 ON p1.telegram_id=t.from_user JOIN players p2 ON p2.telegram_id=t.to_user
            JOIN market_items m1 ON m1.id=t.offered_item_id JOIN market_items m2 ON m2.id=t.requested_item_id
            WHERE t.from_user=$1 OR t.to_user=$1 ORDER BY t.id DESC LIMIT 100""",tid)
    return {"offers":[{"id":r["id"],"from_player":r["from_player"],"from_name":r["from_name"] or "Игрок",
        "to_player":r["to_player"],"to_name":r["to_name"] or "Игрок","offered_item_id":r["offered_item_id"],
        "requested_item_id":r["requested_item_id"],"offered_name":r["offered_name"],"requested_name":r["requested_name"],
        "status":r["status"],"incoming":r["to_player"]==me,"created_at":r["created_at"].isoformat()} for r in rows]}


@app.post("/api/chat")
async def global_chat(request: Request):
    body,tid=await authenticated_user(request)
    action=str(body.get("action","list"))
    async with pool.acquire() as db:
        if action=="send":
            mute = await db.fetchrow("SELECT muted_until,reason FROM chat_mutes WHERE telegram_id=$1",tid)
            if mute and mute["muted_until"] > datetime.now(timezone.utc):
                remaining = max(1, int((mute["muted_until"]-datetime.now(timezone.utc)).total_seconds()/60))
                raise HTTPException(403,"Ты не можешь писать в чате. Осталось примерно "+str(remaining)+" мин. Причина: "+(mute["reason"] or "Нарушение правил"))
            message=str(body.get("message","")).strip()
            if not message or len(message)>400: raise HTTPException(400,"Сообщение должно содержать от 1 до 400 символов")
            last=await db.fetchval("SELECT created_at FROM global_chat_messages WHERE telegram_id=$1 ORDER BY id DESC LIMIT 1",tid)
            if last and (datetime.now(timezone.utc)-last).total_seconds()<2: raise HTTPException(429,"Подожди немного перед следующим сообщением")
            await db.execute("INSERT INTO global_chat_messages(telegram_id,message) VALUES($1,$2)",tid,message)
        rows=await db.fetch("""SELECT c.id,p.player_id,p.first_name,p.username,c.message,c.created_at,p.nickname_color,p.profile_nickname_font,p.profile_nickname_effect,
            COALESCE((SELECT array_agg(et.title ORDER BY et.position,et.created_at) FROM player_equipped_titles et WHERE et.telegram_id=p.telegram_id),ARRAY[]::text[]) AS task_titles,
            CASE WHEN p.telegram_id::text=$1 THEN '[DEVELOPER]' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN '[ADMIN]' ELSE COALESCE(mi.effect_value,'') END AS prefix_value,
            CASE WHEN p.telegram_id::text=$1 THEN 'Создатель TOKYONIX PROJECT' WHEN p.is_admin OR au.telegram_id IS NOT NULL THEN 'Администратор TOKYONIX PROJECT' ELSE COALESCE(mi.description,'') END AS prefix_description
            FROM global_chat_messages c JOIN players p ON p.telegram_id=c.telegram_id
            LEFT JOIN admin_users au ON au.telegram_id=p.telegram_id
            LEFT JOIN market_items mi ON mi.id=p.profile_prefix_item_id AND EXISTS(SELECT 1 FROM player_inventory pi WHERE pi.telegram_id=p.telegram_id AND pi.item_id=mi.id)
            WHERE p.is_deleted=FALSE ORDER BY c.id DESC LIMIT 50""",OWNER_TELEGRAM_ID)
        mute_state=await db.fetchrow("SELECT muted_until,reason FROM chat_mutes WHERE telegram_id=$1 AND muted_until>NOW()",tid)
    return {"muted_until":mute_state["muted_until"].isoformat() if mute_state else None,
        "messages":[{"id":r["id"],"player_id":r["player_id"],"name":r["first_name"] or r["username"] or "Игрок",
        "message":r["message"],"prefix":r["prefix_value"] or "","prefix_description":r["prefix_description"] or "","task_titles":r["task_titles"] or [],"nickname_color":r["nickname_color"] or "","nickname_font":r["profile_nickname_font"] or "default","nickname_effect":r["profile_nickname_effect"] or "", "created_at":r["created_at"].isoformat()} for r in reversed(rows)]}


@app.post("/api/presence")
async def update_presence(request: Request):
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        await db.execute("UPDATE players SET last_seen=NOW() WHERE telegram_id=$1 AND is_deleted=FALSE", telegram_id)
        online = await db.fetchval("SELECT COUNT(*) FROM players WHERE is_deleted=FALSE AND is_banned=FALSE AND last_seen > NOW() - INTERVAL '2 minutes'")
    return {"online": int(online or 0)}


@app.get("/api/config")
async def config():
    return {"name": "TOKYONIX PROJECT", "currency": "GOLD", "stage": "multi-game", "games": ["slots", "roulette", "blackjack", "dice", "coin", "crash"]}