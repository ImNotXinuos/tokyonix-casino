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
import re
import ipaddress
import socket
import time
import threading
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from aiogram import Bot, Dispatcher
from aiogram.filters import Command, CommandStart
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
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
TELEGRAM_LOGIN_CLIENT_ID = os.getenv("TELEGRAM_LOGIN_CLIENT_ID", "").strip()
TELEGRAM_LOGIN_CLIENT_SECRET = os.getenv("TELEGRAM_LOGIN_CLIENT_SECRET", "").strip()
TELEGRAM_API_ID = os.getenv("TELEGRAM_API_ID", "").strip()
TELEGRAM_API_HASH = os.getenv("TELEGRAM_API_HASH", "").strip()
TELEGRAM_LOGIN_REDIRECT_URI = os.getenv("TELEGRAM_LOGIN_REDIRECT_URI", "https://tokyonix-casino.onrender.com/api/auth/telegram/callback").strip()
ANDROID_APP_URL_SCHEME = os.getenv("ANDROID_APP_URL_SCHEME", "com.tokyonix.project").strip()
TELEGRAM_OIDC_ISSUER = "https://oauth.telegram.org"
TELEGRAM_OIDC_JWKS = "https://oauth.telegram.org/.well-known/jwks.json"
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
        rarity_id = int(item.get("rarity_id", 0) or 0)
        rarity_labels = {
            1: "Common", 2: "Uncommon", 3: "Rare", 4: "Epic",
            5: "Legendary", 6: "Arcane", 7: "Nameless",
        }
        rarity = str(item.get("rarity", "")).strip()
        rarity_color = str(item.get("rarity_color", "")).strip()
        rarity_background = str(item.get("rarity_background", "")).strip()
        source_price = int(item.get("source_price_gold", 0) or 0)
        source_price_method = str(item.get("source_price_method", "")).strip()
        if rarity_id not in rarity_labels or rarity != rarity_labels[rarity_id]:
            raise RuntimeError(f"Skin {name} has missing or inconsistent KnifeDrop rarity metadata")
        if not rarity_color.startswith("#") or not rarity_background.startswith("linear-gradient("):
            raise RuntimeError(f"Skin {name} has incomplete KnifeDrop rarity styling")
        if source_price <= 0 or source_price_method not in {"upgrade_exact", "case_page_median"}:
            raise RuntimeError(f"Skin {name} has no verified starting GOLD price")
        price_min = max(1, source_price // 2)
        price_max = max(price_min, source_price * 5 // 2)
        item_by_key[key] = item
        item_rows.append((
            name, f"{model} — {skin_name}", str(source_price), rarity, item_type,
            model, skin_name, image_url, key, rarity_id, rarity_color,
            rarity_background, str(source_price), source_price_method,
            str(price_min), str(price_max),
        ))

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
        # Repair old skin rows without changing item IDs already referenced by inventories.
        legacy_rows = [
            (row[0], row[1], row[2], row[3], row[4], row[9], row[10], row[11],
             row[12], row[13], row[14], row[15])
            for row in item_rows
        ]
        await db.executemany(
            """UPDATE market_items AS m
                SET description=$2,
                    price_gold=CASE WHEN m.source_price_gold='0' OR m.price_gold='0'
                        THEN $3 ELSE m.price_gold END,
                    rarity=$4,rarity_id=$6,rarity_color=$7,rarity_background=$8,
                    source_price_gold=$9,source_price_method=$10,
                    base_price_gold=CASE WHEN m.base_price_gold='0' THEN $9 ELSE m.base_price_gold END,
                    price_min_gold=CASE WHEN m.price_min_gold='0' THEN $11 ELSE m.price_min_gold END,
                    price_max_gold=CASE WHEN m.price_max_gold='0' THEN $12 ELSE m.price_max_gold END,
                    next_price_change_at=COALESCE(m.next_price_change_at,NOW()+(6+random()*6)*INTERVAL '1 hour'),
                    price_updated_at=COALESCE(m.price_updated_at,NOW()),updated_at=NOW()
                WHERE m.external_key='' AND m.item_type=$5
                  AND (m.name=$1 OR m.description=$2)""",
            legacy_rows
        )
        await db.executemany(
            """INSERT INTO market_items
                (name,description,price_gold,price_stars,rarity,enabled,item_type,case_id,
                 game_model,skin_name,drop_weight,image_url,external_key,auctionable,tradable,
                 rarity_id,rarity_color,rarity_background,source_price_gold,source_price_method,
                 base_price_gold,price_min_gold,price_max_gold,next_price_change_at,price_updated_at)
                VALUES($1,$2,$3,0,$4,TRUE,$5,'__catalog__',$6,$7,100,$8,$9,FALSE,FALSE,
                       $10,$11,$12,$13,$14,$13,$15,$16,
                       NOW()+(6+random()*6)*INTERVAL '1 hour',NOW())
                ON CONFLICT (external_key) WHERE external_key <> '' DO UPDATE SET
                    name=EXCLUDED.name,description=EXCLUDED.description,enabled=TRUE,
                    item_type=EXCLUDED.item_type,case_id='__catalog__',
                    game_model=EXCLUDED.game_model,skin_name=EXCLUDED.skin_name,
                    drop_weight=100,image_url=EXCLUDED.image_url,
                    rarity=EXCLUDED.rarity,rarity_id=EXCLUDED.rarity_id,
                    rarity_color=EXCLUDED.rarity_color,rarity_background=EXCLUDED.rarity_background,
                    source_price_gold=EXCLUDED.source_price_gold,
                    source_price_method=EXCLUDED.source_price_method,
                    price_gold=CASE
                        WHEN regexp_replace(market_items.price_gold,'[^0-9]','','g') ~ '^[1-9][0-9]*$'
                        THEN market_items.price_gold ELSE EXCLUDED.price_gold END,
                    base_price_gold=CASE WHEN market_items.base_price_gold='0'
                        THEN EXCLUDED.base_price_gold ELSE market_items.base_price_gold END,
                    price_min_gold=CASE WHEN market_items.price_min_gold='0'
                        THEN EXCLUDED.price_min_gold ELSE market_items.price_min_gold END,
                    price_max_gold=CASE WHEN market_items.price_max_gold='0'
                        THEN EXCLUDED.price_max_gold ELSE market_items.price_max_gold END,
                    next_price_change_at=COALESCE(market_items.next_price_change_at,EXCLUDED.next_price_change_at),
                    price_updated_at=COALESCE(market_items.price_updated_at,EXCLUDED.price_updated_at),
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
        # A complete price_match set is authoritative for that case. Do not
        # append the archived 35-item set on top of it during startup.
        price_match_cases = await db.fetch(
            """SELECT case_id FROM case_item_assignments
               WHERE source='price_match'
               GROUP BY case_id HAVING COUNT(*)=35"""
        )
        protected_case_ids = {str(row["case_id"]) for row in price_match_cases}
        all_case_ids = sorted({case_id for case_id, _ in assignment_rows})
        reset_case_ids = [case_id for case_id in all_case_ids if case_id not in protected_case_ids]
        resolved_assignments = [
            row for row in resolved_assignments if row[0] not in protected_case_ids
        ]
        # Replace incomplete/stale sets atomically; preserve only complete
        # price-selected sets. This keeps every case at exactly 35 assignments.
        if reset_case_ids:
            await db.execute(
                """DELETE FROM case_item_assignments
                   WHERE case_id=ANY($1::text[])
                     AND source IN ('knifedrop','price_match')""",
                reset_case_ids
            )
        await db.executemany(
            """INSERT INTO case_item_assignments(case_id,item_id,source)
               VALUES($1,$2,$3)
               ON CONFLICT(case_id,item_id) DO UPDATE SET source=EXCLUDED.source""",
            resolved_assignments
        )
        # Correct older market rows whose category was inferred incorrectly.
        knife_models = ["Bayonet","Bowie Knife","Butterfly","Classic Knife","Dual Daggers","Falchion Knife","Fang","Flip Knife","Gut Knife","Huntsman Knife","Karambit","Kukri","Kunai","M9 Bayonet","Mantis","Navaja Knife","Nomad Knife","Paracord Knife","Scorpion","Shadow Daggers","Skeleton Knife","Stiletto","Survival Knife","Talon Knife","Tanto","Ursus Knife","jKommando"]
        await db.execute(
            """UPDATE market_items SET item_type='knife_skin'
               WHERE item_type='weapon_skin' AND (
                 game_model=ANY($1::text[])
                 OR LOWER(COALESCE(game_model,'')) ~ '(knife|bayonet|karambit|dagger|kukri|stiletto|navaja|ursus|falchion|bowie|skeleton|talon|nomad|survival|paracord|jkommando|flip)'
                 OR LOWER(COALESCE(name,'')) ~ '(^| )(flip knife|gut knife|bayonet|karambit|daggers|kukri|stiletto|navaja|ursus|falchion|bowie|skeleton|talon|nomad|survival|paracord)( |$)'
               )""",
            knife_models
        )
        await db.execute(
            """UPDATE market_items SET item_type='charm'
               WHERE item_type<>'charm' AND
                 (LOWER(COALESCE(game_model,''))='chibi'
                  OR LOWER(name) LIKE 'chibi %'
                  OR LOWER(COALESCE(description,'')) LIKE 'chibi %')"""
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
        await db.execute("""CREATE TABLE IF NOT EXISTS telegram_oidc_states (
            state_hash TEXT PRIMARY KEY, nonce TEXT NOT NULL, code_verifier TEXT NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS telegram_oidc_tickets (
            ticket_hash TEXT PRIMARY KEY, telegram_id BIGINT NOT NULL, username TEXT,
            first_name TEXT NOT NULL DEFAULT '', expires_at TIMESTAMPTZ NOT NULL
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS telegram_phone_login_requests (
            token_hash TEXT PRIMARY KEY, browser_hash TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
            telegram_id BIGINT, username TEXT, first_name TEXT NOT NULL DEFAULT '',
            ticket_issued BOOLEAN NOT NULL DEFAULT FALSE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), expires_at TIMESTAMPTZ NOT NULL
        )""")
        await db.execute("CREATE INDEX IF NOT EXISTS telegram_phone_login_expiry_idx ON telegram_phone_login_requests(expires_at)")
        await db.execute("""CREATE TABLE IF NOT EXISTS app_auth_sessions (
            token_hash TEXT PRIMARY KEY, telegram_id BIGINT NOT NULL,
            expires_at TIMESTAMPTZ NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )""")
        await db.execute("""CREATE TABLE IF NOT EXISTS runtime_settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        # Clear legacy operation descriptions once; preserve balances, inventories and catalog.
        await db.execute("""DO $clear_legacy_transactions$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM runtime_settings
                WHERE key='legacy_account_transactions_cleared_v1'
            ) THEN
                DELETE FROM transactions;
                INSERT INTO runtime_settings(key,value)
                VALUES('legacy_account_transactions_cleared_v1','done')
                ON CONFLICT(key) DO NOTHING;
            END IF;
        END
        $clear_legacy_transactions$""")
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
        await db.execute("ALTER TABLE case_item_assignments ADD COLUMN IF NOT EXISTS assignment_weight INTEGER NOT NULL DEFAULT 100")
        await db.execute("CREATE INDEX IF NOT EXISTS case_item_assignments_case_idx ON case_item_assignments(case_id)")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS auctionable BOOLEAN NOT NULL DEFAULT FALSE")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS tradable BOOLEAN NOT NULL DEFAULT FALSE")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS base_price_gold TEXT NOT NULL DEFAULT '0'")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS price_min_gold TEXT NOT NULL DEFAULT '0'")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS price_max_gold TEXT NOT NULL DEFAULT '0'")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS next_price_change_at TIMESTAMPTZ")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS price_updated_at TIMESTAMPTZ")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS rarity_id SMALLINT NOT NULL DEFAULT 0")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS rarity_color TEXT NOT NULL DEFAULT ''")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS rarity_background TEXT NOT NULL DEFAULT ''")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS source_price_gold TEXT NOT NULL DEFAULT '0'")
        await db.execute("ALTER TABLE market_items ADD COLUMN IF NOT EXISTS source_price_method TEXT NOT NULL DEFAULT ''")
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
              AND regexp_replace(price_gold,'[^0-9]','','g') ~ '^[1-9][0-9]*$'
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
        await db.execute("""CREATE TABLE IF NOT EXISTS player_market_listings (
            id BIGSERIAL PRIMARY KEY, seller_id BIGINT NOT NULL REFERENCES players(telegram_id),
            item_id BIGINT NOT NULL REFERENCES market_items(id), price_gold TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            sold_at TIMESTAMPTZ)""")
        await db.execute("CREATE UNIQUE INDEX IF NOT EXISTS player_market_one_active_item ON player_market_listings(item_id) WHERE status='active'")
        await db.execute("CREATE INDEX IF NOT EXISTS player_market_active_idx ON player_market_listings(status,created_at DESC)")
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
        await db.execute("""CREATE TABLE IF NOT EXISTS case_open_reservations (
            reservation_id TEXT PRIMARY KEY, telegram_id BIGINT NOT NULL, case_id TEXT NOT NULL,
            item_id BIGINT NOT NULL REFERENCES market_items(id) ON DELETE CASCADE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), expires_at TIMESTAMPTZ NOT NULL,
            consumed_at TIMESTAMPTZ)""")
        await db.execute("CREATE INDEX IF NOT EXISTS case_open_reservations_user_idx ON case_open_reservations(telegram_id,expires_at)")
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

        # One-time recovery for prices overwritten by the old case-price rebasing.
        # source_price_gold was preserved by that migration.
        await db.execute(
            "ALTER TABLE market_items ADD COLUMN IF NOT EXISTS case_price_basis_gold TEXT NOT NULL DEFAULT '0'"
        )
        recovery_marker = await db.fetchval(
            "SELECT value FROM runtime_settings WHERE key='case_price_rebase_recovery_source_v1'"
        )
        if recovery_marker != "done":
            async with db.transaction():
                restored = await db.execute(
                    """UPDATE market_items
                       SET price_gold=source_price_gold,
                           base_price_gold=source_price_gold,
                           price_min_gold=GREATEST(1,FLOOR(
                               regexp_replace(source_price_gold,'[^0-9]','','g')::numeric*0.50
                           ))::text,
                           price_max_gold=GREATEST(1,CEIL(
                               regexp_replace(source_price_gold,'[^0-9]','','g')::numeric*2.50
                           ))::text,
                           case_price_basis_gold='0',
                           next_price_change_at=NOW()+(6+random()*6)*INTERVAL '1 hour',
                           price_updated_at=NOW(),
                           updated_at=NOW()
                       WHERE case_price_basis_gold<>'0'
                         AND regexp_replace(source_price_gold,'[^0-9]','','g') ~ '^[1-9][0-9]*$'"""
                )
                unrecoverable = await db.fetchval(
                    """SELECT COUNT(*) FROM market_items
                       WHERE case_price_basis_gold<>'0'
                         AND regexp_replace(source_price_gold,'[^0-9]','','g') !~ '^[1-9][0-9]*$'"""
                )
                await db.execute(
                    """INSERT INTO runtime_settings(key,value)
                       VALUES('case_price_rebase_recovery_source_v1','done')
                       ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()"""
                )
            log.warning(
                "Recovered case-rebased skin prices from preserved source_price_gold: %s; rows without a valid source price: %s",
                restored, unrecoverable
            )

        await sync_case_item_assignments_by_price(db, await load_case_definitions(db), force=True)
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


async def authenticated_user(request: Request, allow_deleted: bool = False, allow_restricted: bool = False, allow_app_locked: bool = False):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Некорректный запрос")
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    if not user:
        raise HTTPException(401, "Не удалось подтвердить Telegram Mini App. Открой приложение из Telegram.")
    telegram_id = int(user["id"])
    if pool and not allow_app_locked and str(telegram_id) != OWNER_TELEGRAM_ID:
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


@dp.message(CommandStart())
async def start_handler(message: Message):
    await message.answer(
        "TOKYONIX PROJECT: сервер и игровые данные сохранены. Пользовательский интерфейс сейчас пересобирается."
    )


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
app.add_middleware(
    CORSMiddleware,
    allow_origins=["capacitor://localhost", "https://localhost", "http://localhost"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


PUBLIC_ROOT = Path(__file__).resolve().parent / "frontend-next" / "public"
APP_ROOT = Path(__file__).resolve().parent / "frontend-next" / "app"
app.mount("/skins", StaticFiles(directory=str(PUBLIC_ROOT / "skins")), name="skins")
app.mount("/case-art", StaticFiles(directory=str(PUBLIC_ROOT / "cases")), name="case-art")
app.mount("/app-assets", StaticFiles(directory=str(APP_ROOT)), name="app-assets")


@app.get("/", response_class=HTMLResponse)
async def home():
    index_file = APP_ROOT / "index.html"
    if not index_file.is_file():
        raise HTTPException(503, "TOKYONIX interface is not built")
    return HTMLResponse(index_file.read_text(encoding="utf-8"))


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
    _, telegram_id = await authenticated_user(request, allow_app_locked=True)
    locked = False
    if pool and str(telegram_id) != OWNER_TELEGRAM_ID:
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
    if not user:
        user = await pool.fetchrow("SELECT username,first_name FROM players WHERE telegram_id=$1", telegram_id)
        if not user:
            raise HTTPException(401, "Сначала открой профиль заново")
    async with pool.acquire() as db:
        await db.execute("""INSERT INTO players (telegram_id, username, first_name)
            VALUES ($1,$2,$3) ON CONFLICT (telegram_id) DO UPDATE
            SET username=EXCLUDED.username, first_name=EXCLUDED.first_name, last_seen=NOW()
            WHERE players.is_deleted=FALSE""",
            telegram_id, user.get("username"), user.get("first_name") or "Игрок")
        row = await db.fetchrow("SELECT telegram_id, player_id, username, first_name, gold, xp, level, is_vip, avatar, is_deleted, is_banned, ban_reason, ban_until FROM players WHERE telegram_id=$1", telegram_id)
    deleted=bool(row["is_deleted"])
    banned=bool(row["is_banned"] and (not row["ban_until"] or row["ban_until"] > __import__("datetime").datetime.now(__import__("datetime").timezone.utc)))
    return {"player": {"id": row["player_id"], "telegram_id": row["telegram_id"], "username": row["username"], "first_name": row["first_name"], "gold": str(gold_to_int(row["gold"])), "xp": row["xp"], "level": min(MAX_PLAYER_LEVEL, int(row["level"])), "vip": row["is_vip"], "avatar": row["avatar"] or ""}, "is_admin": bool(ADMIN_TELEGRAM_ID and str(telegram_id) == ADMIN_TELEGRAM_ID), "account_deleted":deleted,"banned":banned,"ban_reason":row["ban_reason"],"ban_until":row["ban_until"].isoformat() if row["ban_until"] else None}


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

async def automatic_prefixes_for_player(db, telegram_id):
    richest_id=await db.fetchval("""SELECT telegram_id FROM players
        WHERE is_deleted=FALSE ORDER BY substring(gold from 2)::numeric DESC,player_id ASC LIMIT 1""")
    luckiest_id=await db.fetchval("""WITH all_drops AS (
            SELECT co.telegram_id,
                CASE WHEN co.result_json #>> '{item,price_gold}' ~ '^[0-9]+
    definitions = await load_case_definitions(db)
    case_ids = list(definitions.keys())
    if not case_ids:
        return {"cases_opened":0,"gold_spent":"0","items_received":0,"best_drop":None,"favorite_case":None}
    totals = await db.fetchrow("""SELECT COUNT(*) AS cases_opened,
            COALESCE(SUM(paid_gold),0) AS gold_spent,
            COUNT(item_id) AS items_received
        FROM case_openings
        WHERE telegram_id=$1 AND case_id=ANY($2::text[])""", telegram_id, case_ids)
    best = await db.fetchrow("""SELECT case_id,
            result_json->'item'->>'name' AS item_name,
            CASE WHEN COALESCE(result_json->'item'->>'price_gold','') ~ '^[0-9]+$'
                 THEN (result_json->'item'->>'price_gold')::numeric ELSE 0 END AS price_gold
        FROM case_openings
        WHERE telegram_id=$1 AND case_id=ANY($2::text[]) AND item_id IS NOT NULL
        ORDER BY price_gold DESC,id DESC LIMIT 1""", telegram_id, case_ids)
    favorite = await db.fetchrow("""SELECT case_id,COUNT(*) AS opens
        FROM case_openings
        WHERE telegram_id=$1 AND case_id=ANY($2::text[])
        GROUP BY case_id ORDER BY COUNT(*) DESC,case_id ASC LIMIT 1""", telegram_id, case_ids)
    best_drop = None
    if best:
        best_drop = {"name":best["item_name"] or "Предмет","price_gold":str(int(best["price_gold"])),
            "case_id":best["case_id"],"case_name":(definitions.get(str(best["case_id"])) or {}).get("name",str(best["case_id"]))}
    favorite_case = None
    if favorite:
        favorite_case = {"case_id":favorite["case_id"],
            "name":(definitions.get(str(favorite["case_id"])) or {}).get("name",str(favorite["case_id"])),
            "opens":int(favorite["opens"])}
    return {"cases_opened":int(totals["cases_opened"]),
        "gold_spent":str(int(totals["gold_spent"])),
        "items_received":int(totals["items_received"]),
        "best_drop":best_drop,"favorite_case":favorite_case}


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
        case_stats = await case_profile_statistics(db, telegram_id)
        automatic_prefixes = await automatic_prefixes_for_player(db, telegram_id)
        task_titles = await db.fetch("SELECT title FROM player_task_titles WHERE telegram_id=$1 ORDER BY created_at,title",telegram_id)
        equipped_titles = await db.fetch("SELECT title FROM player_equipped_titles WHERE telegram_id=$1 ORDER BY position,created_at",telegram_id)
    unlocked_titles = list(dict.fromkeys(str(r["title"]) for r in task_titles if r["title"]))
    if telegram_id == int(OWNER_TELEGRAM_ID) and "Разработчик" not in unlocked_titles:
        unlocked_titles.insert(0, "Разработчик")
    if player["is_vip"] and "VIP" not in unlocked_titles:
        unlocked_titles.append("VIP")
    title_list = [str(r["title"]) for r in equipped_titles if str(r["title"]) in unlocked_titles][:3]
    return {"player":{"id":player["player_id"],"username":player["username"],"first_name":player["first_name"],"gold":str(gold_to_int(player["gold"])),"xp":player["xp"],"level":player["level"],"vip":player["is_vip"],"avatar":player["avatar"],"frame":player["profile_frame"],"nickname_color":player["nickname_color"],"nickname_font":player["profile_nickname_font"],"nickname_effect":player["profile_nickname_effect"],"decoration_value":player["decoration_value"] or "","decoration_image_url":player["decoration_image_url"] or "","prefix":player["prefix_value"] or "","prefix_description":player["prefix_description"] or "","automatic_prefixes":automatic_prefixes,"task_titles":title_list,"unlocked_titles":unlocked_titles,"created_at":player["created_at"].isoformat()},"stats":case_stats}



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
        case_stats = await case_profile_statistics(db, target_telegram_id)
        automatic_prefixes = await automatic_prefixes_for_player(db, target_telegram_id)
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
        "automatic_prefixes":automatic_prefixes,"task_titles":public_titles,"unlocked_titles":unlocked_public_titles,"created_at":player["created_at"].isoformat()},
        "tradable_items":[{"id":int(r["id"]),"name":r["name"],"rarity":r["rarity"],"type":r["item_type"],
            "effect_value":r["effect_value"],"image_url":r["image_url"]} for r in tradable_rows],
        "stats":case_stats}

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
        stats = await db.fetchrow("""SELECT
            (SELECT COUNT(*) FROM case_openings WHERE telegram_id=$1) AS cases_all,
            (SELECT COUNT(*) FROM case_openings WHERE telegram_id=$1 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) AS cases_daily,
            (SELECT COUNT(*) FROM case_openings WHERE telegram_id=$1 AND created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC')) AS cases_weekly,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event IN ('skin_upgrade_success','skin_upgrade_failed')) AS upgrades_all,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event IN ('skin_upgrade_success','skin_upgrade_failed') AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) AS upgrades_daily,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event IN ('skin_upgrade_success','skin_upgrade_failed') AND created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC')) AS upgrades_weekly,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event='skin_upgrade_success') AS upgrade_success_all,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event='skin_upgrade_success' AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) AS upgrade_success_daily,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event='skin_upgrade_success' AND created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC')) AS upgrade_success_weekly""",telegram_id)
        player = await db.fetchrow("""SELECT xp,level,
                (NOW() AT TIME ZONE 'UTC')::date AS today,
                date_trunc('week',NOW() AT TIME ZONE 'UTC')::date AS week_start
            FROM players WHERE telegram_id=$1""",telegram_id)
        claims=await db.fetch("SELECT reward_key,claim_date FROM progress_claims WHERE telegram_id=$1",telegram_id)
    if not player: raise HTTPException(404,"Профиль не найден")
    metric_values={
        ("permanent","cases"):int(stats["cases_all"]),
        ("daily","cases"):int(stats["cases_daily"]),
        ("weekly","cases"):int(stats["cases_weekly"]),
        ("permanent","upgrades"):int(stats["upgrades_all"]),
        ("daily","upgrades"):int(stats["upgrades_daily"]),
        ("weekly","upgrades"):int(stats["upgrades_weekly"]),
        ("permanent","upgrade_success"):int(stats["upgrade_success_all"]),
        ("daily","upgrade_success"):int(stats["upgrade_success_daily"]),
        ("weekly","upgrade_success"):int(stats["upgrade_success_weekly"]),
        ("permanent","level"):int(player["level"]),
    }
    definitions={
        "d_case_1":("daily","Первый кейс","Открой один кейс сегодня","cases",1,50,0,""),
        "d_case_3":("daily","Три открытия","Открой три кейса сегодня","cases",3,120,0,""),
        "d_upgrade_1":("daily","Первая попытка","Сделай одну попытку апгрейда сегодня","upgrades",1,100,0,""),
        "w_case_10":("weekly","Коллекционер недели","Открой 10 кейсов за неделю","cases",10,600,0,""),
        "w_upgrade_5":("weekly","Неделя улучшений","Сделай 5 попыток апгрейда за неделю","upgrades",5,700,0,""),
        "w_upgrade_success_3":("weekly","Точный расчёт","Успешно улучши 3 предмета за неделю","upgrade_success",3,1000,0,""),
        "p_case_100":("permanent","Сотня открытий","Открой 100 кейсов","cases",100,0,200,""),
        "p_upgrade_25":("permanent","Путь улучшений","Сделай 25 попыток апгрейда","upgrades",25,0,250,""),
        "p_upgrade_success_10":("permanent","Мастер апгрейда","Успешно улучши 10 предметов","upgrade_success",10,1500,300,"Титул «Мастер апгрейда»"),
        "p_level_5":("permanent","Первые ступени","Достигни 5 уровня","level",5,0,100,""),
        "p_level_25":("permanent","Ветеран TOKYONIX","Достигни 25 уровня","level",25,3000,500,"Титул «Ветеран TOKYONIX»"),
    }
    groups={"daily_tasks":[],"weekly_tasks":[],"permanent_tasks":[]}
    scope_dates={"daily":str(player["today"]),"weekly":str(player["week_start"]),"permanent":"2000-01-01"}
    claimed={(str(r["reward_key"]),str(r["claim_date"])) for r in claims}
    for key,(scope,title,description,metric,target,reward_gold,reward_xp,special_reward) in definitions.items():
        value=metric_values[(scope,metric)]
        date_key=scope_dates[scope]
        groups[scope+"_tasks"].append({"id":key,"title":title,"description":description,
            "progress":min(value,target),"target":target,"reward_gold":reward_gold,"reward_xp":reward_xp,
            "special_reward":special_reward,"completed":value>=target,"claimed":(key,date_key) in claimed})
    return {**groups,"date":str(player["today"]),"week_start":str(player["week_start"])}


@app.post("/api/progress/claim")
async def claim_progress_reward(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503,"Bot is not configured")
    body,telegram_id=await authenticated_user(request)
    reward_key=str(body.get("id",""))
    definitions={
        "d_case_1":("daily","cases",1,50,0,""),
        "d_case_3":("daily","cases",3,120,0,""),
        "d_upgrade_1":("daily","upgrades",1,100,0,""),
        "w_case_10":("weekly","cases",10,600,0,""),
        "w_upgrade_5":("weekly","upgrades",5,700,0,""),
        "w_upgrade_success_3":("weekly","upgrade_success",3,1000,0,""),
        "p_case_100":("permanent","cases",100,0,200,""),
        "p_upgrade_25":("permanent","upgrades",25,0,250,""),
        "p_upgrade_success_10":("permanent","upgrade_success",10,1500,300,"Титул «Мастер апгрейда»"),
        "p_level_5":("permanent","level",5,0,100,""),
        "p_level_25":("permanent","level",25,3000,500,"Титул «Ветеран TOKYONIX»"),
    }
    if reward_key not in definitions: raise HTTPException(400,"Неизвестная награда")
    scope,metric,target,reward_gold,reward_xp,special_reward=definitions[reward_key]
    async with pool.acquire() as db:
        async with db.transaction():
            player=await db.fetchrow("SELECT gold,xp,level FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
            if not player: raise HTTPException(404,"Профиль не найден")
            today=await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
            week_start=await db.fetchval("SELECT date_trunc('week',NOW() AT TIME ZONE 'UTC')::date")
            claim_date=today if scope=="daily" else week_start if scope=="weekly" else await db.fetchval("SELECT DATE '2000-01-01'")
            already=await db.fetchval("SELECT EXISTS(SELECT 1 FROM progress_claims WHERE telegram_id=$1 AND reward_key=$2 AND claim_date=$3)",telegram_id,reward_key,claim_date)
            if already: raise HTTPException(409,"Эта награда уже получена")
            if metric=="level":
                value=int(player["level"])
            else:
                table="case_openings" if metric=="cases" else "account_events"
                if metric=="cases":
                    event_filter=""
                elif metric=="upgrades":
                    event_filter=" AND event IN ('skin_upgrade_success','skin_upgrade_failed')"
                else:
                    event_filter=" AND event='skin_upgrade_success'"
                if scope=="permanent":
                    query="SELECT COUNT(*) FROM "+table+" WHERE telegram_id=$1"+event_filter
                    value=int(await db.fetchval(query,telegram_id))
                else:
                    period_end=claim_date+timedelta(days=1 if scope=="daily" else 7)
                    query="SELECT COUNT(*) FROM "+table+" WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date"+event_filter
                    value=int(await db.fetchval(query,telegram_id,claim_date,period_end))
            if value<target: raise HTTPException(400,"Задание ещё не выполнено")
            progress=await apply_xp_progress(db,telegram_id,player,gold_to_int(player["gold"]),reward_xp)
            balance=progress["balance"]+reward_gold
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(balance),telegram_id)
            await db.execute("INSERT INTO progress_claims (telegram_id,reward_key,claim_date,amount,reward_xp,special_reward) VALUES ($1,$2,$3,$4,$5,$6)",
                telegram_id,reward_key,claim_date,str(reward_gold),reward_xp,special_reward)
            if special_reward:
                await db.execute("INSERT INTO player_task_titles(telegram_id,reward_key,title) VALUES($1,$2,$3) ON CONFLICT(telegram_id,reward_key) DO NOTHING",
                    telegram_id,reward_key,special_reward)
            if reward_gold:
                await db.execute("""INSERT INTO transactions (telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES ($1,'reward',$2,$3,$4,$5)""",telegram_id,str(reward_gold),"G"+str(balance),"Награда за задание: "+reward_key,
                    "progress:"+str(telegram_id)+":"+reward_key+":"+str(claim_date))
    return {"claimed":True,"amount":reward_gold,"xp":reward_xp,"level":progress["level"],
        "level_rewards":progress["level_rewards"],"special_reward":special_reward,
        "balance":str(balance),"message":"Награда за задание получена!"}




# ------------------------- OWNER ADMIN PANEL -------------------------
@app.post("/api/admin/check")
async def admin_check(request: Request):
    _, admin_id = await require_admin(request)
    return {"authorized": True, "admin_id": admin_id, "owner": str(admin_id) == OWNER_TELEGRAM_ID}


@app.post("/api/admin/logs")
async def admin_logs(request: Request):
    _, admin_id = await require_owner(request)
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT a.id,a.admin_id,a.action,a.target_id,a.details,a.created_at,
            COALESCE(NULLIF(ad.first_name,''),NULLIF(ad.username,''),'') AS admin_name,
            COALESCE(NULLIF(t.first_name,''),NULLIF(t.username,''),'') AS target_name
            FROM admin_actions a
            LEFT JOIN players ad ON ad.telegram_id=a.admin_id
            LEFT JOIN players t ON t.telegram_id=a.target_id
            ORDER BY a.id DESC LIMIT 100""")
    return {"logs":[{"id":r["id"],"admin_id":r["admin_id"],"admin_name":r["admin_name"],
        "action":r["action"],"action_label":ADMIN_ACTION_LABELS.get(r["action"],r["action"]),
        "target_id":r["target_id"],"target_name":r["target_name"],
        "details":r["details"] or {},"created_at":r["created_at"].isoformat()} for r in rows]}


@app.post("/api/admin/overview")
async def admin_overview(request: Request):
    _, admin_id = await require_owner(request)
    async with pool.acquire() as db:
        players = await db.fetchrow("""SELECT COUNT(*) AS total,
            COUNT(*) FILTER (WHERE last_seen > NOW() - INTERVAL '15 minutes') AS active,
            COALESCE(SUM(substring(gold from 2)::numeric),0) AS gold FROM players WHERE is_deleted=FALSE""")
        cases = await db.fetchrow("""SELECT COUNT(*) AS opened,COALESCE(SUM(paid_gold::numeric),0) AS spent
            FROM case_openings""")
    return {"players":int(players["total"]),"active":int(players["active"]),
        "gold":str(int(players["gold"])),"cases_opened":int(cases["opened"]),
        "gold_spent":str(int(cases["spent"]))}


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
                ORDER BY CASE WHEN telegram_id::text=$2 OR player_id::text=$2 THEN 0 ELSE 1 END,last_seen DESC LIMIT $3 OFFSET $4""", "%"+query+"%", query, limit+1, offset)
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
    if target_id<=0 or action not in {"remove","clear","grant"}:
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
            if action=="grant":
                if item_id<=0:
                    raise HTTPException(400,"Не выбран предмет")
                item=await db.fetchrow("SELECT id,name,item_type FROM market_items WHERE id=$1",item_id)
                if not item:
                    raise HTTPException(404,"Предмет каталога не найден")
                if item["name"] == "Префикс · Разработчик" and target_id != int(OWNER_TELEGRAM_ID):
                    raise HTTPException(403,"Префикс разработчика нельзя выдавать другим игрокам")
                if item["name"] == "Префикс · Администратор":
                    target_is_admin = await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)", target_id)
                    if not target_is_admin:
                        raise HTTPException(403,"Администраторский префикс доступен только администраторам")
                inserted=await db.fetchval("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING RETURNING item_id",target_id,item_id)
                details={"action":"grant","item_id":item_id,"item_type":item["item_type"]}
                await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'inventory_manage',$2,$3::jsonb)",admin_id,target_id,json.dumps(details))
                return {"success":True,"message":"Предмет «"+str(item["name"])+"» выдан." if inserted else "Этот предмет уже есть в инвентаре."}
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
    action = str(body.get("action", "ban")).strip().lower()
    reason = str(body.get("reason", "")).strip()[:500] or "Нарушение правил чата"
    if action not in {"ban", "unban"}:
        raise HTTPException(400, "Неизвестное действие")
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
        if action == "unban":
            await db.execute("UPDATE players SET is_banned=FALSE,ban_reason='',ban_until=NULL,warning_count=0 WHERE telegram_id=$1", target_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'player_ban',$2,$3::jsonb)", admin_id, target_id, json.dumps({"action":"unban"}))
            return {"success":True,"message":"Блокировка снята, счётчик предупреждений обнулён."}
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
        values=body.get("values",{})
        if not isinstance(values,dict) or "stars_rate" not in values:
            raise HTTPException(400,"Можно изменить только курс Telegram Stars")
        try: rate=int(values["stars_rate"])
        except (TypeError,ValueError): raise HTTPException(400,"Курс должен быть целым числом GOLD")
        if rate<1 or rate>10**12: raise HTTPException(400,"Курс должен быть от 1 до 1 000 000 000 000 GOLD за Star")
        async with pool.acquire() as db:
            await db.execute("""INSERT INTO runtime_settings(key,value) VALUES('stars_rate',$1)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",str(rate))
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'settings_update',$2::jsonb)",admin_id,json.dumps({"stars_rate":rate}))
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


# knife_weight is stored in basis points: 100 = 1.00%; total knife chance is always below 2%.
CASE_DEFINITIONS = {
    "starter": {"name":"Nebula","legacy_name":"Первый шаг","art_key":"nebula","price":500,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "premium": {"name":"Anubis","legacy_name":"Премиум","art_key":"anubis","price":5000,"knife_weight":120,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "elite": {"name":"Golden","legacy_name":"Элитный","art_key":"golden","price":27000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "abyss": {"name":"Abyss","art_key":"abyss","price":90000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "frost": {"name":"Frost","art_key":"frost","price":3000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "phantom": {"name":"Phantom","art_key":"phantom","price":20000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "blaze": {"name":"Blaze","art_key":"blaze","price":11000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "blood": {"name":"Blood","art_key":"blood","price":15000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "blizzard": {"name":"Blizzard","art_key":"blizzard","price":8000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "relic": {"name":"Relic","art_key":"relic","price":225000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "apex": {"name":"Apex","art_key":"apex","price":300000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "ronin": {"name":"Ronin","art_key":"ronin","price":35000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "pharaoh": {"name":"Pharaoh","art_key":"pharaoh","price":115000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "cosmic": {"name":"Cosmic","art_key":"cosmic","price":250000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "carbon": {"name":"Carbon","art_key":"carbon","price":70000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "shadow": {"name":"Shadow","art_key":"shadow","price":45000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "leviathan": {"name":"Leviathan","art_key":"leviathan","price":900000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "cyber": {"name":"Cyber","art_key":"cyber","price":180000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "reactor": {"name":"Reactor","art_key":"reactor","price":145000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "venom": {"name":"Venom","art_key":"venom","price":55000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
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


# Each case has a hard ceiling for every possible item, including its top prize.
CASE_PRIZE_CAPS = {
    "starter": 1500, "frost": 5000, "premium": 8000, "blizzard": 12000,
    "blaze": 17000, "blood": 24000, "phantom": 32000, "elite": 45000,
    "ronin": 60000, "shadow": 80000, "venom": 100000, "carbon": 130000,
    "abyss": 170000, "pharaoh": 210000, "reactor": 240000, "cyber": 280000,
    "relic": 330000, "cosmic": 380000, "apex": 433944, "leviathan": 1864773,
}
GOLD_SKULL_ITEM_ID = 2328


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


async def sync_case_item_assignments_by_price(db, definitions, force=False):
    """Build 35-item regular pools plus exclusive high-value prizes.

    Regular pools use price bands tied to each case. Exclusive top-prize IDs
    are assigned to exactly one case and are never reused in regular pools.
    Catalogue prices, rarity metadata, player inventory and balances are read-only.
    """
    priced_cases = {}
    for case_id in sorted(
        CASE_DISPLAY_ORDER,
        key=lambda key: int((definitions.get(key) or {}).get("price", 0) or 0),
        reverse=True,
    ):
        definition = definitions.get(case_id) or {}
        price = int(definition.get("price", 0) or 0)
        if price > 0:
            priced_cases[case_id] = price
    if not priced_cases:
        return

    rows = await db.fetch(
        """SELECT id,rarity,rarity_id,item_type,image_url,price_gold
           FROM market_items
           WHERE enabled=TRUE
             AND item_type=ANY($1::text[])
             AND image_url<>''""",
        list(CASE_ITEM_TYPES)
    )
    candidates_by_type = {item_type: [] for item_type in CASE_ITEM_TYPES}
    pool_signature = []
    rarity_id_map = {
        1: "Common", 2: "Uncommon", 3: "Rare", 4: "Epic",
        5: "Legendary", 6: "Arcane", 7: "Nameless"
    }
    for row in rows:
        try:
            item_price = gold_to_int(row["price_gold"])
        except (TypeError, ValueError):
            continue
        if item_price <= 0:
            continue
        rarity_name = str(row["rarity"] or "").strip()
        rarity_folded = rarity_name.casefold()
        rarity = next(
            (value for value in ("Common", "Uncommon", "Rare", "Epic", "Legendary", "Arcane", "Nameless")
             if value.casefold() == rarity_folded),
            None
        )
        if not rarity:
            try:
                rarity = rarity_id_map.get(int(row["rarity_id"] or 0))
            except (TypeError, ValueError):
                rarity = None
        if not rarity:
            continue
        item_type = str(row["item_type"])
        item_id = int(row["id"])
        candidate = {"id": item_id, "price": item_price, "rarity": rarity, "item_type": item_type}
        candidates_by_type[item_type].append(candidate)
        # Current market price changes independently. It must not reshuffle a
        # case on every market tick; only catalogue membership/type/rarity matter.
        pool_signature.append((item_id, item_type, rarity, item_price))
    pool_signature.sort()

    # Reserve one best prize per case, plus Gold Skull and the next three
    # strongest prizes for Leviathan. Every prize stays below its case ceiling.
    all_candidates = [item for items in candidates_by_type.values() for item in items]
    exclusive_prizes = {"leviathan": [GOLD_SKULL_ITEM_ID]}
    reserved_prize_ids = {GOLD_SKULL_ITEM_ID}
    leviathan_top = sorted(
        (item for item in all_candidates
         if item["id"] != GOLD_SKULL_ITEM_ID
         and item["price"] < int(definitions["leviathan"]["price"])),
        key=lambda item: (-item["price"], item["id"])
    )[:3]
    exclusive_prizes["leviathan"].extend(item["id"] for item in leviathan_top)
    reserved_prize_ids.update(item["id"] for item in leviathan_top)

    for case_id, case_price in priced_cases.items():
        if case_id == "leviathan":
            continue
        cap = int(CASE_PRIZE_CAPS.get(case_id, case_price * 2))
        allowed_types = {"weapon_skin", "knife_skin"} if case_id == "starter" else set(CASE_ITEM_TYPES)
        choices = [
            item for item in all_candidates
            if item["id"] not in reserved_prize_ids
            and item["item_type"] in allowed_types
            and case_price < item["price"] <= cap
        ]
        if not choices:
            raise RuntimeError(
                f"No exclusive prize in allowed price range for {case_id}: open={case_price}, cap={cap}"
            )
        prize = max(choices, key=lambda item: (item["price"], -item["id"]))
        exclusive_prizes[case_id] = [prize["id"]]
        reserved_prize_ids.add(prize["id"])

    signature_payload = {
        "algorithm": "case-price-caps-exclusive-ladder-v6",
        "exclusive_prizes": exclusive_prizes,
        "prize_caps": CASE_PRIZE_CAPS,
        "cases": [
            (case_id, price, [
                int((definitions[case_id].get("odds") or CASE_DEFINITIONS["starter"]["odds"]).get(rarity, 0) or 0)
                for rarity in CASE_RARITIES
            ], int(definitions[case_id].get("knife_weight", 0) or 0))
            for case_id, price in priced_cases.items()
        ],
        "pool": pool_signature
    }
    signature = json.dumps(signature_payload, separators=(",", ":"), ensure_ascii=False)
    signature_row = await db.fetchrow(
        "SELECT value FROM runtime_settings WHERE key='case_item_balanced_assignment_signature_v6'"
    )
    if not force and signature_row and str(signature_row["value"]) == signature:
        return

    # Nebula is intentionally weapon-and-knife-only to respect its 1,500 GOLD cap.
    standard_required_counts = {
        "knife_skin": {"Arcane": 8},
        "glove_skin": {"Arcane": 5},
        "sticker": {"Rare": 1, "Epic": 1},
        "charm": {"Arcane": 1},
    }
    log.info(
        "Case selector candidates (positive-price catalogue): %s",
        {kind: len(candidates_by_type[kind]) for kind in CASE_ITEM_TYPES}
    )

    global_usage = {}
    assignment_rows = []
    successful_case_ids = []
    skipped = []

    for case_id, case_price in priced_cases.items():
        rng = random.Random(f"balanced-35:{case_id}:{case_price}:{signature}")
        selected = set()
        case_assignments = []
        failure = None

        case_min_price = max(100, min(10000, int(case_price * 0.02)))
        case_max_price = int(CASE_PRIZE_CAPS.get(case_id, case_price * 2))
        required_counts = (
            {"knife_skin": {"Arcane": 8}}
            if case_id == "starter"
            else standard_required_counts
        )

        def pick(item_type, rarity, *, min_price=case_min_price, max_price=case_max_price, weight=100):
            choices = [
                item for item in candidates_by_type[item_type]
                if item["id"] not in selected
                and item["rarity"] == rarity
                and item["id"] not in reserved_prize_ids
                and item["price"] >= min_price
                and (max_price is None or item["price"] <= max_price)
            ]
            if not choices:
                return False
            # Reuse an item in fewer cases first, then prefer stronger-valued
            # examples within the same rarity. Stable tie-break keeps results
            # reproducible until the catalogue itself changes.
            # Match the skin's individual market value to this case's
            # price tier. Higher-priced cases receive stronger examples of
            # each rarity; item rarity/drop weights remain unchanged.
            target_multipliers = {
                "weapon_skin": {"Rare": 0.65, "Epic": 1.25, "Legendary": 3.0, "Arcane": 6.0, "Nameless": 18.0},
                "knife_skin": {"Arcane": 5.0, "Nameless": 18.0},
                "glove_skin": {"Arcane": 3.5},
                "sticker": {"Rare": 0.6, "Epic": 1.4, "Legendary": 2.5, "Arcane": 5.0},
                "charm": {"Nameless": 18.0, "Arcane": 4.0},
            }
            target_price = max(100, int(case_price * target_multipliers.get(item_type, {}).get(rarity, 1.0)))
            choices.sort(key=lambda item: (
                global_usage.get(item["id"], 0),
                abs(math.log(max(1, item["price"]) / target_price)),
                item["id"]
            ))
            chosen = choices[0]
            selected.add(chosen["id"])
            case_assignments.append((case_id, chosen["id"], "price_match", weight))
            return True

        # No forced 10k–20k Legendary filler. The price floor rises with the
        # case price; the exclusive prize list is kept out of this regular pool.
        remaining_weapon_counts = (
            {"Rare": 8, "Epic": 3, "Legendary": 8, "Arcane": 8}
            if case_id == "starter"
            else {"Epic": 3, "Legendary": 8, "Arcane": 8}
        )
        if not failure:
            for rarity, count in remaining_weapon_counts.items():
                for _ in range(count):
                    if not pick("weapon_skin", rarity):
                        failure = f"not enough priced weapon skins for rarity {rarity}"
                        break
                if failure:
                    break

        if not failure:
            for item_type, rarity_counts in required_counts.items():
                for rarity, count in rarity_counts.items():
                    for _ in range(count):
                        if not pick(item_type, rarity):
                            failure = f"not enough priced {item_type} items for rarity {rarity}"
                            break
                    if failure:
                        break
                if failure:
                    break

        if failure:
            skipped.append((case_id, failure))
            continue
        if len(selected) != 35:
            skipped.append((case_id, f"selected {len(selected)} unique items instead of 35"))
            continue

        successful_case_ids.append(case_id)
        assignment_rows.extend(case_assignments)
        for _, item_id, _, _ in case_assignments:
            global_usage[item_id] = global_usage.get(item_id, 0) + 1

        counts = {
            kind: sum(
                1 for _, item_id, _, _ in case_assignments
                if any(item["id"] == item_id for item in candidates_by_type[kind])
            )
            for kind in CASE_ITEM_TYPES
        }
        prices = [item["price"] for kind in CASE_ITEM_TYPES for item in candidates_by_type[kind]
                  if item["id"] in selected]
        log.info(
            "Prepared %s balanced case: 35 unique items, %s–%s GOLD; type counts=%s",
            case_id, min(prices), max(prices), counts
        )

    # Add the exclusive prize ladder only after the regular 35-item pool is
    # built. Prize IDs are reserved globally, so no other case can contain them.
    for case_id in successful_case_ids:
        for item_id in exclusive_prizes.get(case_id, []):
            assignment_rows.append((case_id, item_id, "exclusive_top_prize", 1))

    async with db.transaction():
        if successful_case_ids:
            await db.execute(
                "DELETE FROM case_item_assignments WHERE case_id=ANY($1::text[])",
                successful_case_ids
            )
            await db.executemany(
                """INSERT INTO case_item_assignments(case_id,item_id,source,assignment_weight)
                   VALUES($1,$2,$3,$4)
                   ON CONFLICT(case_id,item_id) DO UPDATE SET
                     source=EXCLUDED.source,assignment_weight=EXCLUDED.assignment_weight""",
                assignment_rows
            )
        await db.execute(
            """INSERT INTO runtime_settings(key,value)
               VALUES('case_item_balanced_assignment_signature_v6',$1)
               ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",
            signature
        )

    for case_id, reason in skipped:
        log.warning("Keeping previous assignments for %s: %s", case_id, reason)
    log.info(
        "Balanced case assignment complete: %s cases updated, %s cases retained, %s items assigned; market item prices untouched",
        len(successful_case_ids), len(skipped), len(assignment_rows)
    )


@app.post("/api/cases")
async def cases_list(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    is_next_engine = str(body.get("engine", "")) == "next"
    async with pool.acquire() as db:
        definitions = await load_case_definitions(db)
        if is_next_engine:
            await sync_case_item_assignments_by_price(db, definitions)
            definitions = {key: definitions[key] for key in CASE_DISPLAY_ORDER if key in definitions}
        else:
            definitions = {key: definitions[key] for key in ("starter", "premium", "elite") if key in definitions}
        if is_next_engine:
            rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                    m.source_price_gold,m.item_type,m.image_url,m.price_gold,
                    m.game_model,m.skin_name,a.case_id AS case_id,COALESCE(a.assignment_weight,m.drop_weight) AS drop_weight
                FROM market_items m
                JOIN case_item_assignments a ON a.item_id=m.id
                WHERE m.enabled=TRUE AND a.case_id=ANY($1::text[])
                  AND m.item_type=ANY($2::text[]) AND m.image_url<>''
                ORDER BY a.case_id,m.id""",
                list(definitions.keys()), list(CASE_ITEM_TYPES))
        else:
            rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                    m.source_price_gold,m.item_type,m.image_url,m.price_gold,
                    m.game_model,m.skin_name,COALESCE(a.case_id,m.case_id) AS case_id,COALESCE(a.assignment_weight,m.drop_weight) AS drop_weight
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
                "rarity_id":int(r["rarity_id"] or 0),"rarity_color":r["rarity_color"],
                "rarity_background":r["rarity_background"],"source_price_gold":str(gold_to_int(r["source_price_gold"])),
                "type":r["item_type"],"image_url":r["image_url"],"price_gold":str(gold_to_int(r["price_gold"])),"drop_weight":int(r["drop_weight"] or 1)})
        rarity_aliases = {
            "rare": {"rare", "uncommon", "common", "редкий", "необычный", "обычный"},
            "epic": {"epic", "эпический", "эпическая", "эпическое"},
            "legendary": {"legendary", "легендарный", "легендарная", "легендарное"},
            "arcane": {"arcane", "тайный", "тайная", "тайное"},
            "nameless": {"nameless", "безымянный", "безымянная", "безымянное"},
        }
        for case_id, contents in case_contents.items():
            definition = definitions[case_id]
            knife_items = [item for item in contents if item["type"] == "knife_skin"]
            knife_weight = max(0, int(definition.get("knife_weight", 0)))
            knife_total_weight = sum(case_item_weight(item) for item in knife_items)
            for item in knife_items:
                item["drop_chance"] = round(
                    (knife_weight / 10000) * 100 * case_item_weight(item) / knife_total_weight, 6
                ) if knife_total_weight else 0

            odds = definition.get("odds") or CASE_DEFINITIONS["starter"]["odds"]
            if not definition.get("odds"):
                knife_weight = int(CASE_DEFINITIONS["starter"]["knife_weight"])
            rarity_pools = {}
            for rarity, weight in odds.items():
                aliases = rarity_aliases.get(str(rarity).casefold(), {str(rarity).casefold()})
                pool_items = [
                    item for item in contents
                    if item["type"] != "knife_skin"
                    and str(item.get("rarity", "")).casefold() in aliases
                ]
                if pool_items:
                    rarity_pools[str(rarity)] = (int(weight), pool_items)
            available_weight = sum(weight for weight, _ in rarity_pools.values())
            non_knife_probability = sum(int(value) for value in odds.values()) / 10000
            for weight, pool_items in rarity_pools.values():
                pool_weight = sum(case_item_weight(item) for item in pool_items)
                for item in pool_items:
                    item["drop_chance"] = round(
                        non_knife_probability * (weight / available_weight) * 100
                        * case_item_weight(item) / pool_weight, 6
                    ) if available_weight and pool_weight else 0
        recent = await db.fetch("""SELECT c.case_id,c.result_json,c.created_at
            FROM case_openings c
            WHERE c.telegram_id=$1
              AND COALESCE(c.result_json->'item'->>'name','') NOT IN
                ('Золотая корона','Джекпот','Аметистовая рамка','Золотая рамка','Ледяной ник','Рубиновый ник','Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд')
            ORDER BY c.id DESC LIMIT 8""",telegram_id)
    return {"cases":[{"id":key,"name":value["name"] if is_next_engine else value.get("legacy_name", value["name"]),"art_key":value["art_key"],
        "image_url":value.get("image_url") or "/static/next-engine/cases/"+value["art_key"]+".webp","enabled":bool(value.get("enabled",False)),
        "price_gold":str(value.get("price",0)),
        "odds":value.get("odds") or CASE_DEFINITIONS["starter"]["odds"],
        "knife_chance":int(value.get("knife_weight") or CASE_DEFINITIONS["starter"]["knife_weight"])/100,
        "items_count":len(case_contents[key]),
        "ready":bool(value.get("enabled",False) and len(case_contents[key])>0),
        "contents":case_contents[key]} for key,value in definitions.items()],
        "recent":[{"case_id":r["case_id"],"result":jsonb_object(r["result_json"]),"created_at":r["created_at"].isoformat()} for r in recent]}


@app.post("/api/live-drops")
async def live_drops(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        definitions = await load_case_definitions(db)
        rows = await db.fetch("""SELECT c.id,c.case_id,c.result_json,c.created_at,
                    p.player_id,
                    COALESCE(NULLIF(p.first_name,''),NULLIF(p.username,''),'Игрок') AS player_name,
                    COALESCE(p.username,'') AS player_username,
                    COALESCE(p.avatar,'') AS player_avatar
            FROM case_openings c
            JOIN players p ON p.telegram_id=c.telegram_id
            WHERE c.item_id IS NOT NULL
              AND COALESCE(c.result_json->'item'->>'name','') NOT IN
                ('Золотая корона','Джекпот','Аметистовая рамка','Золотая рамка','Ледяной ник','Рубиновый ник','Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд')
            ORDER BY c.id DESC LIMIT 12""")
    return {"drops":[{"id":int(r["id"]),"case_id":r["case_id"],
        "case_name":(definitions.get(str(r["case_id"])) or {}).get("name",str(r["case_id"])),
        "case_image_url":(definitions.get(str(r["case_id"])) or {}).get("image_url") or "/static/next-engine/cases/"+str((definitions.get(str(r["case_id"])) or {}).get("art_key") or r["case_id"])+".webp",
        "case_price_gold":str((definitions.get(str(r["case_id"])) or {}).get("price",0)),
        "item":jsonb_object(r["result_json"]).get("item",{}),
        "player_id":int(r["player_id"] or 0),"player_name":r["player_name"],
        "player_username":r["player_username"],"player_avatar":r["player_avatar"],
        "created_at":r["created_at"].isoformat()} for r in rows]}

async def choose_case_reward(db, definition, case_id, is_next_engine=True):
    is_next_engine = bool(is_next_engine)
    if is_next_engine:
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                m.source_price_gold,m.price_gold,m.item_type,m.effect_value,m.image_url,
                m.auctionable,m.tradable,m.game_model,m.skin_name,COALESCE(a.assignment_weight,m.drop_weight) AS drop_weight
            FROM market_items m
            JOIN case_item_assignments a ON a.item_id=m.id
            WHERE m.enabled=TRUE AND a.case_id=$1
              AND m.item_type=ANY($2::text[]) AND m.image_url<>''
            ORDER BY CASE WHEN m.item_type='knife_skin' THEN 1 ELSE 0 END,m.id ASC""",case_id,list(CASE_ITEM_TYPES))
    else:
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                m.source_price_gold,m.price_gold,m.item_type,m.effect_value,m.image_url,
                m.auctionable,m.tradable,m.game_model,m.skin_name,COALESCE(a.assignment_weight,m.drop_weight) AS drop_weight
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
            "rare": {
                "rare", "редкий", "редкая", "редкое",
                "common", "обычный", "обычная", "обычное",
                "uncommon", "необычный", "необычная", "необычное",
            },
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
    return reward


@app.post("/api/cases/prepare")
async def case_prepare(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    case_id = str(body.get("case_id", ""))
    async with pool.acquire() as db:
        async with db.transaction():
            definitions = await load_case_definitions(db)
            is_next_engine = str(body.get("engine", "")) == "next"
            if is_next_engine:
                await sync_case_item_assignments_by_price(db, definitions)
            definition = definitions.get(case_id)
            if not definition or not definition.get("enabled") or int(definition.get("price", 0)) <= 0:
                raise HTTPException(400, "Этот кейс пока не настроен владельцем.")
            if int(definition.get("knife_weight", 0)) < 0 or int(definition.get("knife_weight", 0)) >= 200:
                raise HTTPException(503, "Некорректный шанс выпадения ножей.")
            if sum(int(v) for v in definition.get("odds", {}).values()) + int(definition.get("knife_weight", 0)) != 10000:
                raise HTTPException(503, "Шансы кейса ещё не настроены на 100%.")
            player = await db.fetchrow("SELECT gold,is_vip FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Профиль не найден")
            price = int(definition["price"] * (0.5 if player["is_vip"] else 1))
            if gold_to_int(player["gold"]) < price:
                raise HTTPException(400, "Недостаточно GOLD для открытия кейса")
            reward = await choose_case_reward(db, definition, case_id, is_next_engine)
            reservation_id = secrets.token_urlsafe(32)
            await db.execute("""INSERT INTO case_open_reservations(reservation_id,telegram_id,case_id,item_id,expires_at)
                VALUES($1,$2,$3,$4,NOW() + INTERVAL '30 minutes')""", reservation_id, telegram_id, case_id, reward["id"])
            item = {"id":int(reward["id"]),"name":reward["name"],"skin_name":reward["skin_name"],
                "game_model":reward["game_model"],"description":reward["description"],"rarity":reward["rarity"],
                "rarity_id":int(reward["rarity_id"] or 0),"rarity_color":reward["rarity_color"],
                "rarity_background":reward["rarity_background"],"price_gold":str(gold_to_int(reward["price_gold"])),
                "source_price_gold":str(gold_to_int(reward["source_price_gold"])),"type":reward["item_type"],
                "effect_value":reward["effect_value"],"image_url":reward["image_url"],
                "auctionable":bool(reward["auctionable"]),"tradable":bool(reward["tradable"])}
            return {"reservationId":reservation_id,"item":item}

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
            if str(body.get("engine", "")) == "next":
                await sync_case_item_assignments_by_price(db, definitions)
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
            reservation_id = str(body.get("reservationId", ""))[:120]
            if reservation_id:
                reservation = await db.fetchrow("""SELECT telegram_id,case_id,item_id,expires_at > NOW() AS valid,consumed_at
                    FROM case_open_reservations WHERE reservation_id=$1 FOR UPDATE""", reservation_id)
                if not reservation or int(reservation["telegram_id"]) != int(telegram_id) or str(reservation["case_id"]) != case_id:
                    raise HTTPException(409, "Результат открытия устарел. Закрой и снова открой кейс.")
                if not reservation["valid"] or reservation["consumed_at"] is not None:
                    raise HTTPException(409, "Время подготовки результата истекло. Открой кейс заново.")
                reward = await db.fetchrow("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                    m.source_price_gold,m.price_gold,m.item_type,m.effect_value,m.image_url,m.auctionable,m.tradable,m.game_model,m.skin_name
                    FROM market_items m WHERE m.id=$1 AND m.enabled=TRUE AND m.image_url<>''""", reservation["item_id"])
                if not reward:
                    raise HTTPException(409, "Подготовленный предмет больше недоступен. Открой кейс заново.")
                await db.execute("UPDATE case_open_reservations SET consumed_at=NOW() WHERE reservation_id=$1", reservation_id)
            else:
                reward = await choose_case_reward(db, definition, case_id, str(body.get("engine", "")) == "next")
            inserted = await db.fetchval("""INSERT INTO player_inventory(telegram_id,item_id)
                VALUES($1,$2) ON CONFLICT DO NOTHING RETURNING item_id""",telegram_id,reward["id"])
            duplicate = inserted is None
            # Duplicate items do not generate a GOLD compensation.
            refund = 0
            new_balance = balance - price
            await db.execute("UPDATE players SET gold='G'||$2::text WHERE telegram_id=$1",telegram_id,str(new_balance))
            case_name = definition["name"] if str(body.get("engine", "")) == "next" else definition.get("legacy_name", definition["name"])
            await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'case_open', $2,'G'||$3::text,$4,$5)""",
                telegram_id,str(-price),"G"+str(new_balance),"Открытие кейса: "+case_name,"case:"+request_id)
            result = {"success":True,"case_id":case_id,"case_name":case_name,
                "paid":str(price),"balance":"G"+str(new_balance),"duplicate":duplicate,
                "compensation":str(refund),"item":{"id":int(reward["id"]),"name":reward["name"],
                "skin_name":reward["skin_name"],"game_model":reward["game_model"],
                "description":reward["description"],"rarity":reward["rarity"],
                "rarity_id":int(reward["rarity_id"] or 0),"rarity_color":reward["rarity_color"],
                "rarity_background":reward["rarity_background"],
                "price_gold":str(gold_to_int(reward["price_gold"])),
                "source_price_gold":str(gold_to_int(reward["source_price_gold"])),
                "type":reward["item_type"],"effect_value":reward["effect_value"],"image_url":reward["image_url"],
                "auctionable":bool(reward["auctionable"]),"tradable":bool(reward["tradable"])}}
            await db.execute("""INSERT INTO case_openings(request_id,telegram_id,case_id,paid_gold,item_id,result_json)
                VALUES($1,$2,$3,$4,$5,$6::jsonb)""",request_id,telegram_id,case_id,price,reward["id"],json.dumps(result,ensure_ascii=False))
    return result

@app.post("/api/cases/sell")
async def case_sell(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    try:
        item_id = int(body.get("item_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный предмет")
    request_id = str(body.get("request_id", ""))[:100]
    if not item_id or not request_id:
        raise HTTPException(400, "Не хватает данных о продаже")
    async with pool.acquire() as db:
        async with db.transaction():
            opening = await db.fetchrow(
                """SELECT item_id,result_json FROM case_openings
                   WHERE request_id=$1 AND telegram_id=$2 FOR UPDATE""",
                request_id, telegram_id
            )
            if not opening or int(opening["item_id"] or 0) != item_id:
                raise HTTPException(404, "Награда этого открытия не найдена")
            result_data = jsonb_object(opening["result_json"])
            if result_data.get("duplicate"):
                raise HTTPException(409, "Повторный предмет уже компенсирован")
            item = await db.fetchrow(
                """SELECT m.name,m.price_gold FROM market_items m
                   JOIN player_inventory i ON i.item_id=m.id
                   WHERE i.telegram_id=$1 AND m.id=$2 FOR UPDATE OF i,m""",
                telegram_id, item_id
            )
            if not item:
                raise HTTPException(409, "Предмет уже забран, продан или отсутствует в инвентаре")
            locked = await db.fetchval(
                """SELECT EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1 AND status='active')
                   OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending'
                     AND (offered_item_id=$1 OR requested_item_id=$1))""",
                item_id
            )
            if locked:
                raise HTTPException(409, "Предмет участвует в обмене или аукционе")
            amount = gold_to_int(item["price_gold"])
            if amount <= 0:
                raise HTTPException(400, "У предмета не настроена цена")
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Профиль не найден")
            balance = gold_to_int(player["gold"]) + amount
            await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2", telegram_id, item_id)
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G"+str(balance), telegram_id)
            await db.execute(
                """INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                   VALUES($1,'case_sell',$2,$3,$4,$5)""",
                telegram_id, str(amount), "G"+str(balance), "Продажа предмета из кейса: "+item["name"],
                "case:sell:"+request_id
            )
    return {"success": True, "amount": str(amount), "balance": str(balance)}


@app.post("/api/upgrade")
async def skin_upgrade(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    action = str(body.get("action", "options")).lower()
    def chance_for(source, target):
        # Upgrade odds must follow the actual current GOLD prices, not rarity labels.
        # 80% at equal value, then decrease proportionally as the target gets more expensive.
        source_price = max(1, gold_to_int(source["price_gold"]))
        target_price = max(source_price + 1, gold_to_int(target["price_gold"]))
        return max(10, min(8000, int(8000 * source_price / target_price)))
    async with pool.acquire() as db:
        if action == "options":
            try:
                source_id = int(body.get("source_id", 0))
            except (TypeError, ValueError):
                raise HTTPException(400, "Некорректный исходный предмет")
            source = await db.fetchrow("""SELECT m.id,m.name,m.rarity,m.item_type,m.price_gold FROM market_items m
                JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2
                AND m.item_type IN ('weapon_skin','knife_skin')""", telegram_id, source_id)
            if not source:
                raise HTTPException(404, "Этот скин не найден в твоём инвентаре")
            targets = await db.fetch("""SELECT DISTINCT ON (
                    m.item_type,
                    lower(trim(COALESCE(NULLIF(m.game_model,''), m.name))),
                    lower(trim(COALESCE(NULLIF(m.skin_name,''), m.name)))
                ) m.id,m.name,m.rarity,m.item_type,m.image_url,m.price_gold
                FROM market_items m WHERE m.enabled=TRUE AND m.item_type IN ('weapon_skin','knife_skin')
                AND m.image_url<>'' AND m.id<>$1
                AND NOT EXISTS(SELECT 1 FROM player_inventory i WHERE i.telegram_id=$2 AND i.item_id=m.id)
                AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
                AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
                ORDER BY
                    m.item_type,
                    lower(trim(COALESCE(NULLIF(m.game_model,''), m.name))),
                    lower(trim(COALESCE(NULLIF(m.skin_name,''), m.name))),
                    m.id DESC""", source_id, telegram_id)
            # Only equal or more expensive targets are allowed. DISTINCT ON
            # collapses duplicate catalog rows for the same model/skin pair.
            source_price = gold_to_int(source["price_gold"])
            result = []
            seen_targets = set()
            for target in targets:
                target_price = gold_to_int(target["price_gold"])
                if target_price < source_price:
                    continue
                identity = (str(target["item_type"]).lower(),
                            str(target["game_model"] or "").strip().lower() if "game_model" in target else "",
                            str(target["name"]).strip().lower())
                if identity in seen_targets:
                    continue
                seen_targets.add(identity)
                chance = chance_for(source, target)
                result.append({"id": int(target["id"]), "name": target["name"], "rarity": target["rarity"],
                    "type": target["item_type"], "image_url": target["image_url"], "price_gold": str(gold_to_int(target["price_gold"])),
                    "chance_percent": round(chance / 100, 2)})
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
            source = await db.fetchrow("""SELECT m.id,m.name,m.rarity,m.item_type,m.price_gold FROM market_items m
                JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2
                AND m.item_type IN ('weapon_skin','knife_skin') FOR UPDATE OF i""", telegram_id, source_id)
            if not source:
                raise HTTPException(404, "Исходный скин уже отсутствует в инвентаре")
            target = await db.fetchrow("""SELECT id,name,rarity,item_type,image_url,price_gold FROM market_items m
                WHERE id=$1 AND enabled=TRUE AND item_type IN ('weapon_skin','knife_skin') AND image_url<>''
                AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
                AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
                FOR UPDATE""", target_id)
            if not target:
                raise HTTPException(404, "Целевой скин больше недоступен")
            if gold_to_int(target["price_gold"]) < gold_to_int(source["price_gold"]):
                raise HTTPException(400, "Целевой скин должен быть не дешевле исходного")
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
            FROM market_items m WHERE m.enabled=TRUE AND m.case_id='' AND m.item_type IN ('weapon_skin','knife_skin','glove_skin','charm','sticker') ORDER BY m.id DESC""", telegram_id)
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
                  AND COALESCE(case_id,'')='' AND item_type IN ('weapon_skin','knife_skin','glove_skin','charm','sticker')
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
        rows=await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.effect_value,m.image_url,m.price_gold,m.auctionable,m.tradable,m.game_model,m.skin_name,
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
            "type":kind,"effect_value":r["effect_value"],"image_url":r["image_url"],"price_gold":str(gold_to_int(r["price_gold"])),"auctionable":bool(r["auctionable"]),"tradable":bool(r["tradable"]),"auction_available":bool(r["auction_available"]),"trade_available":bool(r["trade_available"]),"equipped":equipped,
            "acquired_at":r["acquired_at"].isoformat()})
    return {"items":items,"active":active}


@app.post("/api/inventory/sell")
async def inventory_sell(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    try:
        item_id = int(body.get("item_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный предмет")
    if item_id <= 0:
        raise HTTPException(400, "Некорректный предмет")

    reference_id = "inventory:sell:" + str(telegram_id) + ":" + str(item_id) + ":" + secrets.token_hex(8)
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow(
                "SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id
            )
            if not player:
                raise HTTPException(404, "Профиль не найден")
            item = await db.fetchrow("""SELECT m.id,m.name,m.item_type,m.effect_value,m.image_url,m.price_gold
                FROM player_inventory i JOIN market_items m ON m.id=i.item_id
                WHERE i.telegram_id=$1 AND i.item_id=$2
                FOR UPDATE OF i,m""", telegram_id, item_id)
            if not item:
                raise HTTPException(404, "Предмет уже отсутствует в инвентаре")
            if item["name"] in {"Префикс · Разработчик", "Префикс · Администратор"}:
                raise HTTPException(403, "Ролевой префикс нельзя продать")
            locked = await db.fetchval("""SELECT
                EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1 AND status='active')
                OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending'
                    AND (offered_item_id=$1 OR requested_item_id=$1))""", item_id)
            if locked:
                raise HTTPException(409, "Предмет участвует в активной сделке и пока не может быть продан")
            price = gold_to_int(item["price_gold"])
            if price <= 0:
                raise HTTPException(400, "У этого предмета не настроена цена продажи")
            balance = gold_to_int(player["gold"])
            new_balance = balance + price
            deleted = await db.fetchrow(
                "DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2 RETURNING item_id",
                telegram_id, item_id
            )
            if not deleted:
                raise HTTPException(409, "Предмет уже был продан или перемещён")
            kind = item["item_type"]
            await db.execute("DELETE FROM player_equipped_case_items WHERE telegram_id=$1 AND item_id=$2", telegram_id, item_id)
            if kind == "prefix":
                await db.execute("UPDATE players SET profile_prefix_item_id=NULL WHERE telegram_id=$1 AND profile_prefix_item_id=$2", telegram_id, item_id)
            elif kind == "decoration":
                await db.execute("UPDATE players SET profile_decoration_item_id=NULL WHERE telegram_id=$1 AND profile_decoration_item_id=$2", telegram_id, item_id)
            elif kind == "avatar":
                await db.execute("UPDATE players SET avatar='' WHERE telegram_id=$1 AND avatar=$2", telegram_id, item["image_url"] or "")
            elif kind == "frame":
                await db.execute("UPDATE players SET profile_frame='' WHERE telegram_id=$1 AND profile_frame=$2", telegram_id, item["effect_value"] or "")
            elif kind == "nickname_font":
                await db.execute("UPDATE players SET profile_nickname_font='default' WHERE telegram_id=$1 AND profile_nickname_font=$2", telegram_id, item["effect_value"] or "")
            elif kind == "nickname_color":
                await db.execute("""UPDATE players SET
                    nickname_color=CASE WHEN nickname_color=$2 THEN '' ELSE nickname_color END,
                    profile_nickname_effect=CASE WHEN profile_nickname_effect=$3 THEN '' ELSE profile_nickname_effect END
                    WHERE telegram_id=$1""", telegram_id, item["effect_value"] or "", item["effect_value"] or "")
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G" + str(new_balance), telegram_id)
            await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'market',$2,$3,$4,$5)""", telegram_id, str(price), "G" + str(new_balance),
                "Продажа: " + str(item["name"]), reference_id)

    return {"success": True, "balance": "G" + str(new_balance), "sold": str(price),
            "message": "Предмет продан за " + format(price, ",").replace(",", " ") + " GOLD"}


@app.post("/api/player-market")
async def player_market_api(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, tid = await authenticated_user(request)
    action = str(body.get("action", "list")).lower()
    async with pool.acquire() as db:
        market_enabled = str(await db.fetchval("SELECT value FROM runtime_settings WHERE key='market_enabled'") or 'true').lower() == 'true'
        if not market_enabled and action in {"create","buy"}:
            raise HTTPException(503,"Рынок временно отключён владельцем проекта")
        if action == "create":
            try:
                item_id = int(body.get("item_id", 0))
                price = int(str(body.get("price_gold", "")).strip())
            except (TypeError, ValueError):
                raise HTTPException(400, "Укажи целую цену в GOLD")
            if item_id <= 0 or price < 1 or price > 1_000_000_000_000_000:
                raise HTTPException(400, "Цена должна быть от 1 до 1 000 000 000 000 000 GOLD")
            async with db.transaction():
                item = await db.fetchrow("""SELECT m.id,m.name,m.item_type,m.effect_value
                    FROM player_inventory i JOIN market_items m ON m.id=i.item_id
                    WHERE i.telegram_id=$1 AND i.item_id=$2 FOR UPDATE OF i,m""", tid, item_id)
                if not item:
                    raise HTTPException(404, "Предмет не найден в твоём инвентаре")
                if item["name"] in {"Префикс · Разработчик", "Префикс · Администратор"} or item["effect_value"] in {"[DEVELOPER]", "[ADMIN]"}:
                    raise HTTPException(403, "Служебный префикс нельзя выставить на рынок")
                locked = await db.fetchval("""SELECT
                    EXISTS(SELECT 1 FROM player_market_listings WHERE item_id=$1 AND status='active')
                    OR EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1 AND status='active')
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=$1 OR requested_item_id=$1))""", item_id)
                if locked:
                    raise HTTPException(409, "Предмет уже участвует в другой сделке")
                removed = await db.fetchrow("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2 RETURNING item_id", tid, item_id)
                if not removed:
                    raise HTTPException(409, "Предмет уже перемещён")
                await db.execute("DELETE FROM player_equipped_case_items WHERE telegram_id=$1 AND item_id=$2", tid, item_id)
                if item["item_type"] == "prefix":
                    await db.execute("UPDATE players SET profile_prefix_item_id=NULL WHERE telegram_id=$1 AND profile_prefix_item_id=$2", tid, item_id)
                elif item["item_type"] == "decoration":
                    await db.execute("UPDATE players SET profile_decoration_item_id=NULL WHERE telegram_id=$1 AND profile_decoration_item_id=$2", tid, item_id)
                await db.execute("INSERT INTO player_market_listings(seller_id,item_id,price_gold) VALUES($1,$2,$3)", tid, str(price))
        elif action == "buy":
            try:
                listing_id = int(body.get("listing_id", 0))
            except (TypeError, ValueError):
                raise HTTPException(400, "Некорректное объявление")
            async with db.transaction():
                listing = await db.fetchrow("""SELECT l.*,m.name FROM player_market_listings l
                    JOIN market_items m ON m.id=l.item_id
                    WHERE l.id=$1 AND l.status='active' FOR UPDATE OF l""", listing_id)
                if not listing:
                    raise HTTPException(404, "Объявление уже недоступно")
                if int(listing["seller_id"]) == int(tid):
                    raise HTTPException(400, "Нельзя купить собственный предмет")
                if await db.fetchval("SELECT EXISTS(SELECT 1 FROM player_inventory WHERE telegram_id=$1 AND item_id=$2)", tid, listing["item_id"]):
                    raise HTTPException(409, "Этот предмет уже есть у тебя")
                participants = await db.fetch("SELECT telegram_id,gold FROM players WHERE telegram_id=ANY($1::bigint[]) ORDER BY telegram_id FOR UPDATE",
                    sorted([int(tid), int(listing["seller_id"])]))
                people = {int(p["telegram_id"]): p for p in participants}
                buyer, seller = people.get(int(tid)), people.get(int(listing["seller_id"]))
                if not buyer or not seller:
                    raise HTTPException(404, "Профиль покупателя или продавца не найден")
                price = gold_to_int(listing["price_gold"])
                buyer_balance = gold_to_int(buyer["gold"])
                if buyer_balance < price:
                    raise HTTPException(400, "Недостаточно GOLD")
                seller_balance = gold_to_int(seller["gold"]) + price
                await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G"+str(buyer_balance-price), tid)
                await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G"+str(seller_balance), listing["seller_id"])
                moved = await db.fetchrow("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING RETURNING item_id", tid, listing["item_id"])
                if not moved:
                    raise HTTPException(409, "Не удалось передать предмет покупателю")
                await db.execute("UPDATE player_market_listings SET status='sold',sold_at=NOW() WHERE id=$1 AND status='active'", listing_id)
                await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES($1,'market',$2,$3,$4,$5)""", tid, str(-price), "G"+str(buyer_balance-price),
                    "Покупка у игрока: "+str(listing["name"]), "player-market:buyer:"+str(listing_id))
                await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES($1,'market',$2,$3,$4,$5)""", listing["seller_id"], str(price), "G"+str(seller_balance),
                    "Продажа игроку: "+str(listing["name"]), "player-market:seller:"+str(listing_id))
            return {"success": True, "balance": "G"+str(buyer_balance-price), "message": "Предмет куплен у игрока"}
        elif action == "cancel":
            try:
                listing_id = int(body.get("listing_id", 0))
            except (TypeError, ValueError):
                raise HTTPException(400, "Некорректное объявление")
            async with db.transaction():
                listing = await db.fetchrow("SELECT * FROM player_market_listings WHERE id=$1 AND seller_id=$2 AND status='active' FOR UPDATE", listing_id, tid)
                if not listing:
                    raise HTTPException(404, "Активное объявление не найдено")
                await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING", tid, listing["item_id"])
                await db.execute("UPDATE player_market_listings SET status='cancelled' WHERE id=$1", listing_id)
        elif action != "list":
            raise HTTPException(400, "Неизвестное действие")
        rows = await db.fetch("""SELECT l.id,l.item_id,l.seller_id,l.price_gold,l.created_at,
                m.name,m.rarity,m.item_type,m.image_url,p.player_id AS seller_player_id,p.first_name AS seller_name
            FROM player_market_listings l JOIN market_items m ON m.id=l.item_id
            JOIN players p ON p.telegram_id=l.seller_id
            WHERE l.status='active' ORDER BY l.created_at DESC LIMIT 100""")
        own = await db.fetch("""SELECT l.id,l.item_id,l.price_gold,l.created_at,m.name,m.rarity,m.image_url
            FROM player_market_listings l JOIN market_items m ON m.id=l.item_id
            WHERE l.status='active' AND l.seller_id=$1 ORDER BY l.created_at DESC""", tid)
    def listing_json(r, mine=False):
        return {"id":int(r["id"]),"item_id":int(r["item_id"]),"name":r["name"],"rarity":r["rarity"],
            "type":"player_listing" if mine else r["item_type"],"image_url":r["image_url"],
            "price_gold":str(gold_to_int(r["price_gold"])),"seller_id":int(tid) if mine else int(r["seller_player_id"]),
            "seller_name":"Ты" if mine else (r["seller_name"] or "Игрок"),"created_at":r["created_at"].isoformat()}
    return {"listings":[listing_json(r) for r in rows],"own_listings":[listing_json(r,True) for r in own]}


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
            FROM market_items WHERE item_type IN ('weapon_skin','knife_skin','glove_skin','charm','sticker') ORDER BY id DESC""")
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
    if not data:
        await pool.execute("UPDATE players SET avatar='' WHERE telegram_id=$1",tid)
        return {"success":True,"avatar":""}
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
    body,telegram_id=await authenticated_user(request)
    category=str(body.get("category","all"))
    date_from=str(body.get("date_from",""))[:10] or None
    date_to=str(body.get("date_to",""))[:10] or None
    async with pool.acquire() as db:
        tx=await db.fetch("""SELECT kind AS category,amount::numeric AS amount,description,created_at
            FROM transactions WHERE telegram_id=$1 AND kind NOT IN ('game','case_open')
            AND ($2='all'
                OR ($2='purchases' AND kind IN ('market','purchase')
                    AND (description ILIKE 'Покупка:%' OR description ILIKE 'Покупка у игрока:%'))
                OR ($2='spending' AND amount::numeric<0)
                OR ($2='credits' AND amount::numeric>0)
                OR ($2='trades' AND kind='trade')
                OR ($2='auction' AND kind='auction'))
            AND ($3::date IS NULL OR created_at >= $3::date)
            AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            ORDER BY created_at DESC LIMIT 100""",telegram_id,category,date_from,date_to)
        case_rows=await db.fetch("""SELECT 'case_open' AS category,-paid_gold::numeric AS amount,
            'Открытие кейса: '||case_id||COALESCE(' · '||(result_json->'item'->>'name'),'') AS description,created_at
            FROM case_openings WHERE telegram_id=$1 AND ($2='all' OR $2='spending')
            AND ($3::date IS NULL OR created_at >= $3::date)
            AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            ORDER BY created_at DESC LIMIT 100""",telegram_id,category,date_from,date_to)
    items=[{"category":r["category"],"amount":int(r["amount"]),"description":r["description"],"created_at":r["created_at"].isoformat()} for r in list(tx)+list(case_rows)]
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
                          AND regexp_replace(price_gold,'[^0-9]','','g') ~ '^[1-9][0-9]*$'
                          AND next_price_change_at<=NOW()
                        ORDER BY next_price_change_at
                        FOR UPDATE SKIP LOCKED LIMIT 200""",
                        ["weapon_skin","knife_skin","glove_skin","charm","sticker"])
                    for item in due:
                        old_price = max(1, int(re.sub(r"[^0-9]", "", str(item["price_gold"]))))
                        base_price = max(1, int(re.sub(r"[^0-9]", "", str(item["base_price_gold"] or "0")) or old_price))
                        minimum = max(1, int(re.sub(r"[^0-9]", "", str(item["price_min_gold"] or "0")) or max(1, base_price // 2)))
                        maximum = max(minimum, int(re.sub(r"[^0-9]", "", str(item["price_max_gold"] or "0")) or base_price * 5 // 2))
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
            await db.execute("INSERT INTO global_chat_messages(telegram_id,message) VALUES($1,$2)",tid,message)
            return {"sent":True}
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

                     THEN (co.result_json #>> '{item,price_gold}')::numeric ELSE 0 END AS value
            FROM case_openings co
            UNION ALL
            SELECT e.telegram_id,m.price_gold::numeric AS value
            FROM account_events e
            JOIN market_items m ON m.id=CASE WHEN e.details->>'target_id' ~ '^[0-9]+
    definitions = await load_case_definitions(db)
    case_ids = list(definitions.keys())
    if not case_ids:
        return {"cases_opened":0,"gold_spent":"0","items_received":0,"best_drop":None,"favorite_case":None}
    totals = await db.fetchrow("""SELECT COUNT(*) AS cases_opened,
            COALESCE(SUM(paid_gold),0) AS gold_spent,
            COUNT(item_id) AS items_received
        FROM case_openings
        WHERE telegram_id=$1 AND case_id=ANY($2::text[])""", telegram_id, case_ids)
    best = await db.fetchrow("""SELECT case_id,
            result_json->'item'->>'name' AS item_name,
            CASE WHEN COALESCE(result_json->'item'->>'price_gold','') ~ '^[0-9]+$'
                 THEN (result_json->'item'->>'price_gold')::numeric ELSE 0 END AS price_gold
        FROM case_openings
        WHERE telegram_id=$1 AND case_id=ANY($2::text[]) AND item_id IS NOT NULL
        ORDER BY price_gold DESC,id DESC LIMIT 1""", telegram_id, case_ids)
    favorite = await db.fetchrow("""SELECT case_id,COUNT(*) AS opens
        FROM case_openings
        WHERE telegram_id=$1 AND case_id=ANY($2::text[])
        GROUP BY case_id ORDER BY COUNT(*) DESC,case_id ASC LIMIT 1""", telegram_id, case_ids)
    best_drop = None
    if best:
        best_drop = {"name":best["item_name"] or "Предмет","price_gold":str(int(best["price_gold"])),
            "case_id":best["case_id"],"case_name":(definitions.get(str(best["case_id"])) or {}).get("name",str(best["case_id"]))}
    favorite_case = None
    if favorite:
        favorite_case = {"case_id":favorite["case_id"],
            "name":(definitions.get(str(favorite["case_id"])) or {}).get("name",str(favorite["case_id"])),
            "opens":int(favorite["opens"])}
    return {"cases_opened":int(totals["cases_opened"]),
        "gold_spent":str(int(totals["gold_spent"])),
        "items_received":int(totals["items_received"]),
        "best_drop":best_drop,"favorite_case":favorite_case}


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
        case_stats = await case_profile_statistics(db, telegram_id)
        task_titles = await db.fetch("SELECT title FROM player_task_titles WHERE telegram_id=$1 ORDER BY created_at,title",telegram_id)
        equipped_titles = await db.fetch("SELECT title FROM player_equipped_titles WHERE telegram_id=$1 ORDER BY position,created_at",telegram_id)
    unlocked_titles = list(dict.fromkeys(str(r["title"]) for r in task_titles if r["title"]))
    if telegram_id == int(OWNER_TELEGRAM_ID) and "Разработчик" not in unlocked_titles:
        unlocked_titles.insert(0, "Разработчик")
    if player["is_vip"] and "VIP" not in unlocked_titles:
        unlocked_titles.append("VIP")
    title_list = [str(r["title"]) for r in equipped_titles if str(r["title"]) in unlocked_titles][:3]
    return {"player":{"id":player["player_id"],"username":player["username"],"first_name":player["first_name"],"gold":str(gold_to_int(player["gold"])),"xp":player["xp"],"level":player["level"],"vip":player["is_vip"],"avatar":player["avatar"],"frame":player["profile_frame"],"nickname_color":player["nickname_color"],"nickname_font":player["profile_nickname_font"],"nickname_effect":player["profile_nickname_effect"],"decoration_value":player["decoration_value"] or "","decoration_image_url":player["decoration_image_url"] or "","prefix":player["prefix_value"] or "","prefix_description":player["prefix_description"] or "","task_titles":title_list,"unlocked_titles":unlocked_titles,"created_at":player["created_at"].isoformat()},"stats":case_stats}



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
        case_stats = await case_profile_statistics(db, target_telegram_id)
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
        "stats":case_stats}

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
        stats = await db.fetchrow("""SELECT
            (SELECT COUNT(*) FROM case_openings WHERE telegram_id=$1) AS cases_all,
            (SELECT COUNT(*) FROM case_openings WHERE telegram_id=$1 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) AS cases_daily,
            (SELECT COUNT(*) FROM case_openings WHERE telegram_id=$1 AND created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC')) AS cases_weekly,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event IN ('skin_upgrade_success','skin_upgrade_failed')) AS upgrades_all,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event IN ('skin_upgrade_success','skin_upgrade_failed') AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) AS upgrades_daily,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event IN ('skin_upgrade_success','skin_upgrade_failed') AND created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC')) AS upgrades_weekly,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event='skin_upgrade_success') AS upgrade_success_all,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event='skin_upgrade_success' AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) AS upgrade_success_daily,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event='skin_upgrade_success' AND created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC')) AS upgrade_success_weekly""",telegram_id)
        player = await db.fetchrow("""SELECT xp,level,
                (NOW() AT TIME ZONE 'UTC')::date AS today,
                date_trunc('week',NOW() AT TIME ZONE 'UTC')::date AS week_start
            FROM players WHERE telegram_id=$1""",telegram_id)
        claims=await db.fetch("SELECT reward_key,claim_date FROM progress_claims WHERE telegram_id=$1",telegram_id)
    if not player: raise HTTPException(404,"Профиль не найден")
    metric_values={
        ("permanent","cases"):int(stats["cases_all"]),
        ("daily","cases"):int(stats["cases_daily"]),
        ("weekly","cases"):int(stats["cases_weekly"]),
        ("permanent","upgrades"):int(stats["upgrades_all"]),
        ("daily","upgrades"):int(stats["upgrades_daily"]),
        ("weekly","upgrades"):int(stats["upgrades_weekly"]),
        ("permanent","upgrade_success"):int(stats["upgrade_success_all"]),
        ("daily","upgrade_success"):int(stats["upgrade_success_daily"]),
        ("weekly","upgrade_success"):int(stats["upgrade_success_weekly"]),
        ("permanent","level"):int(player["level"]),
    }
    definitions={
        "d_case_1":("daily","Первый кейс","Открой один кейс сегодня","cases",1,50,0,""),
        "d_case_3":("daily","Три открытия","Открой три кейса сегодня","cases",3,120,0,""),
        "d_upgrade_1":("daily","Первая попытка","Сделай одну попытку апгрейда сегодня","upgrades",1,100,0,""),
        "w_case_10":("weekly","Коллекционер недели","Открой 10 кейсов за неделю","cases",10,600,0,""),
        "w_upgrade_5":("weekly","Неделя улучшений","Сделай 5 попыток апгрейда за неделю","upgrades",5,700,0,""),
        "w_upgrade_success_3":("weekly","Точный расчёт","Успешно улучши 3 предмета за неделю","upgrade_success",3,1000,0,""),
        "p_case_100":("permanent","Сотня открытий","Открой 100 кейсов","cases",100,0,200,""),
        "p_upgrade_25":("permanent","Путь улучшений","Сделай 25 попыток апгрейда","upgrades",25,0,250,""),
        "p_upgrade_success_10":("permanent","Мастер апгрейда","Успешно улучши 10 предметов","upgrade_success",10,1500,300,"Титул «Мастер апгрейда»"),
        "p_level_5":("permanent","Первые ступени","Достигни 5 уровня","level",5,0,100,""),
        "p_level_25":("permanent","Ветеран TOKYONIX","Достигни 25 уровня","level",25,3000,500,"Титул «Ветеран TOKYONIX»"),
    }
    groups={"daily_tasks":[],"weekly_tasks":[],"permanent_tasks":[]}
    scope_dates={"daily":str(player["today"]),"weekly":str(player["week_start"]),"permanent":"2000-01-01"}
    claimed={(str(r["reward_key"]),str(r["claim_date"])) for r in claims}
    for key,(scope,title,description,metric,target,reward_gold,reward_xp,special_reward) in definitions.items():
        value=metric_values[(scope,metric)]
        date_key=scope_dates[scope]
        groups[scope+"_tasks"].append({"id":key,"title":title,"description":description,
            "progress":min(value,target),"target":target,"reward_gold":reward_gold,"reward_xp":reward_xp,
            "special_reward":special_reward,"completed":value>=target,"claimed":(key,date_key) in claimed})
    return {**groups,"date":str(player["today"]),"week_start":str(player["week_start"])}


@app.post("/api/progress/claim")
async def claim_progress_reward(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503,"Bot is not configured")
    body,telegram_id=await authenticated_user(request)
    reward_key=str(body.get("id",""))
    definitions={
        "d_case_1":("daily","cases",1,50,0,""),
        "d_case_3":("daily","cases",3,120,0,""),
        "d_upgrade_1":("daily","upgrades",1,100,0,""),
        "w_case_10":("weekly","cases",10,600,0,""),
        "w_upgrade_5":("weekly","upgrades",5,700,0,""),
        "w_upgrade_success_3":("weekly","upgrade_success",3,1000,0,""),
        "p_case_100":("permanent","cases",100,0,200,""),
        "p_upgrade_25":("permanent","upgrades",25,0,250,""),
        "p_upgrade_success_10":("permanent","upgrade_success",10,1500,300,"Титул «Мастер апгрейда»"),
        "p_level_5":("permanent","level",5,0,100,""),
        "p_level_25":("permanent","level",25,3000,500,"Титул «Ветеран TOKYONIX»"),
    }
    if reward_key not in definitions: raise HTTPException(400,"Неизвестная награда")
    scope,metric,target,reward_gold,reward_xp,special_reward=definitions[reward_key]
    async with pool.acquire() as db:
        async with db.transaction():
            player=await db.fetchrow("SELECT gold,xp,level FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
            if not player: raise HTTPException(404,"Профиль не найден")
            today=await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
            week_start=await db.fetchval("SELECT date_trunc('week',NOW() AT TIME ZONE 'UTC')::date")
            claim_date=today if scope=="daily" else week_start if scope=="weekly" else await db.fetchval("SELECT DATE '2000-01-01'")
            already=await db.fetchval("SELECT EXISTS(SELECT 1 FROM progress_claims WHERE telegram_id=$1 AND reward_key=$2 AND claim_date=$3)",telegram_id,reward_key,claim_date)
            if already: raise HTTPException(409,"Эта награда уже получена")
            if metric=="level":
                value=int(player["level"])
            else:
                table="case_openings" if metric=="cases" else "account_events"
                if metric=="cases":
                    event_filter=""
                elif metric=="upgrades":
                    event_filter=" AND event IN ('skin_upgrade_success','skin_upgrade_failed')"
                else:
                    event_filter=" AND event='skin_upgrade_success'"
                if scope=="permanent":
                    query="SELECT COUNT(*) FROM "+table+" WHERE telegram_id=$1"+event_filter
                    value=int(await db.fetchval(query,telegram_id))
                else:
                    period_end=claim_date+timedelta(days=1 if scope=="daily" else 7)
                    query="SELECT COUNT(*) FROM "+table+" WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date"+event_filter
                    value=int(await db.fetchval(query,telegram_id,claim_date,period_end))
            if value<target: raise HTTPException(400,"Задание ещё не выполнено")
            progress=await apply_xp_progress(db,telegram_id,player,gold_to_int(player["gold"]),reward_xp)
            balance=progress["balance"]+reward_gold
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(balance),telegram_id)
            await db.execute("INSERT INTO progress_claims (telegram_id,reward_key,claim_date,amount,reward_xp,special_reward) VALUES ($1,$2,$3,$4,$5,$6)",
                telegram_id,reward_key,claim_date,str(reward_gold),reward_xp,special_reward)
            if special_reward:
                await db.execute("INSERT INTO player_task_titles(telegram_id,reward_key,title) VALUES($1,$2,$3) ON CONFLICT(telegram_id,reward_key) DO NOTHING",
                    telegram_id,reward_key,special_reward)
            if reward_gold:
                await db.execute("""INSERT INTO transactions (telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES ($1,'reward',$2,$3,$4,$5)""",telegram_id,str(reward_gold),"G"+str(balance),"Награда за задание: "+reward_key,
                    "progress:"+str(telegram_id)+":"+reward_key+":"+str(claim_date))
    return {"claimed":True,"amount":reward_gold,"xp":reward_xp,"level":progress["level"],
        "level_rewards":progress["level_rewards"],"special_reward":special_reward,
        "balance":str(balance),"message":"Награда за задание получена!"}




# ------------------------- OWNER ADMIN PANEL -------------------------
@app.post("/api/admin/check")
async def admin_check(request: Request):
    _, admin_id = await require_admin(request)
    return {"authorized": True, "admin_id": admin_id, "owner": str(admin_id) == OWNER_TELEGRAM_ID}


@app.post("/api/admin/logs")
async def admin_logs(request: Request):
    _, admin_id = await require_owner(request)
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT a.id,a.admin_id,a.action,a.target_id,a.details,a.created_at,
            COALESCE(NULLIF(ad.first_name,''),NULLIF(ad.username,''),'') AS admin_name,
            COALESCE(NULLIF(t.first_name,''),NULLIF(t.username,''),'') AS target_name
            FROM admin_actions a
            LEFT JOIN players ad ON ad.telegram_id=a.admin_id
            LEFT JOIN players t ON t.telegram_id=a.target_id
            ORDER BY a.id DESC LIMIT 100""")
    return {"logs":[{"id":r["id"],"admin_id":r["admin_id"],"admin_name":r["admin_name"],
        "action":r["action"],"action_label":ADMIN_ACTION_LABELS.get(r["action"],r["action"]),
        "target_id":r["target_id"],"target_name":r["target_name"],
        "details":r["details"] or {},"created_at":r["created_at"].isoformat()} for r in rows]}


@app.post("/api/admin/overview")
async def admin_overview(request: Request):
    _, admin_id = await require_owner(request)
    async with pool.acquire() as db:
        players = await db.fetchrow("""SELECT COUNT(*) AS total,
            COUNT(*) FILTER (WHERE last_seen > NOW() - INTERVAL '15 minutes') AS active,
            COALESCE(SUM(substring(gold from 2)::numeric),0) AS gold FROM players WHERE is_deleted=FALSE""")
        cases = await db.fetchrow("""SELECT COUNT(*) AS opened,COALESCE(SUM(paid_gold::numeric),0) AS spent
            FROM case_openings""")
    return {"players":int(players["total"]),"active":int(players["active"]),
        "gold":str(int(players["gold"])),"cases_opened":int(cases["opened"]),
        "gold_spent":str(int(cases["spent"]))}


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
    if target_id<=0 or action not in {"remove","clear","grant"}:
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
            if action=="grant":
                if item_id<=0:
                    raise HTTPException(400,"Не выбран предмет")
                item=await db.fetchrow("SELECT id,name,item_type FROM market_items WHERE id=$1",item_id)
                if not item:
                    raise HTTPException(404,"Предмет каталога не найден")
                if item["name"] == "Префикс · Разработчик" and target_id != int(OWNER_TELEGRAM_ID):
                    raise HTTPException(403,"Префикс разработчика нельзя выдавать другим игрокам")
                if item["name"] == "Префикс · Администратор":
                    target_is_admin = await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)", target_id)
                    if not target_is_admin:
                        raise HTTPException(403,"Администраторский префикс доступен только администраторам")
                inserted=await db.fetchval("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING RETURNING item_id",target_id,item_id)
                details={"action":"grant","item_id":item_id,"item_type":item["item_type"]}
                await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'inventory_manage',$2,$3::jsonb)",admin_id,target_id,json.dumps(details))
                return {"success":True,"message":"Предмет «"+str(item["name"])+"» выдан." if inserted else "Этот предмет уже есть в инвентаре."}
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
    action = str(body.get("action", "ban")).strip().lower()
    reason = str(body.get("reason", "")).strip()[:500] or "Нарушение правил чата"
    if action not in {"ban", "unban"}:
        raise HTTPException(400, "Неизвестное действие")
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
        if action == "unban":
            await db.execute("UPDATE players SET is_banned=FALSE,ban_reason='',ban_until=NULL,warning_count=0 WHERE telegram_id=$1", target_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'player_ban',$2,$3::jsonb)", admin_id, target_id, json.dumps({"action":"unban"}))
            return {"success":True,"message":"Блокировка снята, счётчик предупреждений обнулён."}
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
        values=body.get("values",{})
        if not isinstance(values,dict) or "stars_rate" not in values:
            raise HTTPException(400,"Можно изменить только курс Telegram Stars")
        try: rate=int(values["stars_rate"])
        except (TypeError,ValueError): raise HTTPException(400,"Курс должен быть целым числом GOLD")
        if rate<1 or rate>10**12: raise HTTPException(400,"Курс должен быть от 1 до 1 000 000 000 000 GOLD за Star")
        async with pool.acquire() as db:
            await db.execute("""INSERT INTO runtime_settings(key,value) VALUES('stars_rate',$1)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",str(rate))
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'settings_update',$2::jsonb)",admin_id,json.dumps({"stars_rate":rate}))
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


# knife_weight is stored in basis points: 100 = 1.00%; total knife chance is always below 2%.
CASE_DEFINITIONS = {
    "starter": {"name":"Nebula","legacy_name":"Первый шаг","art_key":"nebula","price":500,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "premium": {"name":"Anubis","legacy_name":"Премиум","art_key":"anubis","price":5000,"knife_weight":120,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "elite": {"name":"Golden","legacy_name":"Элитный","art_key":"golden","price":27000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "abyss": {"name":"Abyss","art_key":"abyss","price":90000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "frost": {"name":"Frost","art_key":"frost","price":3000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "phantom": {"name":"Phantom","art_key":"phantom","price":20000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "blaze": {"name":"Blaze","art_key":"blaze","price":11000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "blood": {"name":"Blood","art_key":"blood","price":15000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "blizzard": {"name":"Blizzard","art_key":"blizzard","price":8000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "relic": {"name":"Relic","art_key":"relic","price":225000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "apex": {"name":"Apex","art_key":"apex","price":300000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "ronin": {"name":"Ronin","art_key":"ronin","price":35000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "pharaoh": {"name":"Pharaoh","art_key":"pharaoh","price":115000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "cosmic": {"name":"Cosmic","art_key":"cosmic","price":250000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "carbon": {"name":"Carbon","art_key":"carbon","price":70000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "shadow": {"name":"Shadow","art_key":"shadow","price":45000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "leviathan": {"name":"Leviathan","art_key":"leviathan","price":900000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "cyber": {"name":"Cyber","art_key":"cyber","price":180000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "reactor": {"name":"Reactor","art_key":"reactor","price":145000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "venom": {"name":"Venom","art_key":"venom","price":55000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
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


# Each case has a hard ceiling for every possible item, including its top prize.
CASE_PRIZE_CAPS = {
    "starter": 1500, "frost": 5000, "premium": 8000, "blizzard": 12000,
    "blaze": 17000, "blood": 24000, "phantom": 32000, "elite": 45000,
    "ronin": 60000, "shadow": 80000, "venom": 100000, "carbon": 130000,
    "abyss": 170000, "pharaoh": 210000, "reactor": 240000, "cyber": 280000,
    "relic": 330000, "cosmic": 380000, "apex": 433944, "leviathan": 1864773,
}
GOLD_SKULL_ITEM_ID = 2328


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


async def sync_case_item_assignments_by_price(db, definitions, force=False):
    """Build 35-item regular pools plus exclusive high-value prizes.

    Regular pools use price bands tied to each case. Exclusive top-prize IDs
    are assigned to exactly one case and are never reused in regular pools.
    Catalogue prices, rarity metadata, player inventory and balances are read-only.
    """
    priced_cases = {}
    for case_id in sorted(
        CASE_DISPLAY_ORDER,
        key=lambda key: int((definitions.get(key) or {}).get("price", 0) or 0),
        reverse=True,
    ):
        definition = definitions.get(case_id) or {}
        price = int(definition.get("price", 0) or 0)
        if price > 0:
            priced_cases[case_id] = price
    if not priced_cases:
        return

    rows = await db.fetch(
        """SELECT id,rarity,rarity_id,item_type,image_url,price_gold
           FROM market_items
           WHERE enabled=TRUE
             AND item_type=ANY($1::text[])
             AND image_url<>''""",
        list(CASE_ITEM_TYPES)
    )
    candidates_by_type = {item_type: [] for item_type in CASE_ITEM_TYPES}
    pool_signature = []
    rarity_id_map = {
        1: "Common", 2: "Uncommon", 3: "Rare", 4: "Epic",
        5: "Legendary", 6: "Arcane", 7: "Nameless"
    }
    for row in rows:
        try:
            item_price = gold_to_int(row["price_gold"])
        except (TypeError, ValueError):
            continue
        if item_price <= 0:
            continue
        rarity_name = str(row["rarity"] or "").strip()
        rarity_folded = rarity_name.casefold()
        rarity = next(
            (value for value in ("Common", "Uncommon", "Rare", "Epic", "Legendary", "Arcane", "Nameless")
             if value.casefold() == rarity_folded),
            None
        )
        if not rarity:
            try:
                rarity = rarity_id_map.get(int(row["rarity_id"] or 0))
            except (TypeError, ValueError):
                rarity = None
        if not rarity:
            continue
        item_type = str(row["item_type"])
        item_id = int(row["id"])
        candidate = {"id": item_id, "price": item_price, "rarity": rarity, "item_type": item_type}
        candidates_by_type[item_type].append(candidate)
        # Current market price changes independently. It must not reshuffle a
        # case on every market tick; only catalogue membership/type/rarity matter.
        pool_signature.append((item_id, item_type, rarity, item_price))
    pool_signature.sort()

    # Reserve one best prize per case, plus Gold Skull and the next three
    # strongest prizes for Leviathan. Every prize stays below its case ceiling.
    all_candidates = [item for items in candidates_by_type.values() for item in items]
    exclusive_prizes = {"leviathan": [GOLD_SKULL_ITEM_ID]}
    reserved_prize_ids = {GOLD_SKULL_ITEM_ID}
    leviathan_top = sorted(
        (item for item in all_candidates
         if item["id"] != GOLD_SKULL_ITEM_ID
         and item["price"] < int(definitions["leviathan"]["price"])),
        key=lambda item: (-item["price"], item["id"])
    )[:3]
    exclusive_prizes["leviathan"].extend(item["id"] for item in leviathan_top)
    reserved_prize_ids.update(item["id"] for item in leviathan_top)

    for case_id, case_price in priced_cases.items():
        if case_id == "leviathan":
            continue
        cap = int(CASE_PRIZE_CAPS.get(case_id, case_price * 2))
        allowed_types = {"weapon_skin", "knife_skin"} if case_id == "starter" else set(CASE_ITEM_TYPES)
        choices = [
            item for item in all_candidates
            if item["id"] not in reserved_prize_ids
            and item["item_type"] in allowed_types
            and case_price < item["price"] <= cap
        ]
        if not choices:
            raise RuntimeError(
                f"No exclusive prize in allowed price range for {case_id}: open={case_price}, cap={cap}"
            )
        prize = max(choices, key=lambda item: (item["price"], -item["id"]))
        exclusive_prizes[case_id] = [prize["id"]]
        reserved_prize_ids.add(prize["id"])

    signature_payload = {
        "algorithm": "case-price-caps-exclusive-ladder-v6",
        "exclusive_prizes": exclusive_prizes,
        "prize_caps": CASE_PRIZE_CAPS,
        "cases": [
            (case_id, price, [
                int((definitions[case_id].get("odds") or CASE_DEFINITIONS["starter"]["odds"]).get(rarity, 0) or 0)
                for rarity in CASE_RARITIES
            ], int(definitions[case_id].get("knife_weight", 0) or 0))
            for case_id, price in priced_cases.items()
        ],
        "pool": pool_signature
    }
    signature = json.dumps(signature_payload, separators=(",", ":"), ensure_ascii=False)
    signature_row = await db.fetchrow(
        "SELECT value FROM runtime_settings WHERE key='case_item_balanced_assignment_signature_v6'"
    )
    if not force and signature_row and str(signature_row["value"]) == signature:
        return

    # Nebula is intentionally weapon-and-knife-only to respect its 1,500 GOLD cap.
    standard_required_counts = {
        "knife_skin": {"Arcane": 8},
        "glove_skin": {"Arcane": 5},
        "sticker": {"Rare": 1, "Epic": 1},
        "charm": {"Arcane": 1},
    }
    log.info(
        "Case selector candidates (positive-price catalogue): %s",
        {kind: len(candidates_by_type[kind]) for kind in CASE_ITEM_TYPES}
    )

    global_usage = {}
    assignment_rows = []
    successful_case_ids = []
    skipped = []

    for case_id, case_price in priced_cases.items():
        rng = random.Random(f"balanced-35:{case_id}:{case_price}:{signature}")
        selected = set()
        case_assignments = []
        failure = None

        case_min_price = max(100, min(10000, int(case_price * 0.02)))
        case_max_price = int(CASE_PRIZE_CAPS.get(case_id, case_price * 2))
        required_counts = (
            {"knife_skin": {"Arcane": 8}}
            if case_id == "starter"
            else standard_required_counts
        )

        def pick(item_type, rarity, *, min_price=case_min_price, max_price=case_max_price, weight=100):
            choices = [
                item for item in candidates_by_type[item_type]
                if item["id"] not in selected
                and item["rarity"] == rarity
                and item["id"] not in reserved_prize_ids
                and item["price"] >= min_price
                and (max_price is None or item["price"] <= max_price)
            ]
            if not choices:
                return False
            # Reuse an item in fewer cases first, then prefer stronger-valued
            # examples within the same rarity. Stable tie-break keeps results
            # reproducible until the catalogue itself changes.
            # Match the skin's individual market value to this case's
            # price tier. Higher-priced cases receive stronger examples of
            # each rarity; item rarity/drop weights remain unchanged.
            target_multipliers = {
                "weapon_skin": {"Rare": 0.65, "Epic": 1.25, "Legendary": 3.0, "Arcane": 6.0, "Nameless": 18.0},
                "knife_skin": {"Arcane": 5.0, "Nameless": 18.0},
                "glove_skin": {"Arcane": 3.5},
                "sticker": {"Rare": 0.6, "Epic": 1.4, "Legendary": 2.5, "Arcane": 5.0},
                "charm": {"Nameless": 18.0, "Arcane": 4.0},
            }
            target_price = max(100, int(case_price * target_multipliers.get(item_type, {}).get(rarity, 1.0)))
            choices.sort(key=lambda item: (
                global_usage.get(item["id"], 0),
                abs(math.log(max(1, item["price"]) / target_price)),
                item["id"]
            ))
            chosen = choices[0]
            selected.add(chosen["id"])
            case_assignments.append((case_id, chosen["id"], "price_match", weight))
            return True

        # No forced 10k–20k Legendary filler. The price floor rises with the
        # case price; the exclusive prize list is kept out of this regular pool.
        remaining_weapon_counts = (
            {"Rare": 8, "Epic": 3, "Legendary": 8, "Arcane": 8}
            if case_id == "starter"
            else {"Epic": 3, "Legendary": 8, "Arcane": 8}
        )
        if not failure:
            for rarity, count in remaining_weapon_counts.items():
                for _ in range(count):
                    if not pick("weapon_skin", rarity):
                        failure = f"not enough priced weapon skins for rarity {rarity}"
                        break
                if failure:
                    break

        if not failure:
            for item_type, rarity_counts in required_counts.items():
                for rarity, count in rarity_counts.items():
                    for _ in range(count):
                        if not pick(item_type, rarity):
                            failure = f"not enough priced {item_type} items for rarity {rarity}"
                            break
                    if failure:
                        break
                if failure:
                    break

        if failure:
            skipped.append((case_id, failure))
            continue
        if len(selected) != 35:
            skipped.append((case_id, f"selected {len(selected)} unique items instead of 35"))
            continue

        successful_case_ids.append(case_id)
        assignment_rows.extend(case_assignments)
        for _, item_id, _, _ in case_assignments:
            global_usage[item_id] = global_usage.get(item_id, 0) + 1

        counts = {
            kind: sum(
                1 for _, item_id, _, _ in case_assignments
                if any(item["id"] == item_id for item in candidates_by_type[kind])
            )
            for kind in CASE_ITEM_TYPES
        }
        prices = [item["price"] for kind in CASE_ITEM_TYPES for item in candidates_by_type[kind]
                  if item["id"] in selected]
        log.info(
            "Prepared %s balanced case: 35 unique items, %s–%s GOLD; type counts=%s",
            case_id, min(prices), max(prices), counts
        )

    # Add the exclusive prize ladder only after the regular 35-item pool is
    # built. Prize IDs are reserved globally, so no other case can contain them.
    for case_id in successful_case_ids:
        for item_id in exclusive_prizes.get(case_id, []):
            assignment_rows.append((case_id, item_id, "exclusive_top_prize", 1))

    async with db.transaction():
        if successful_case_ids:
            await db.execute(
                "DELETE FROM case_item_assignments WHERE case_id=ANY($1::text[])",
                successful_case_ids
            )
            await db.executemany(
                """INSERT INTO case_item_assignments(case_id,item_id,source,assignment_weight)
                   VALUES($1,$2,$3,$4)
                   ON CONFLICT(case_id,item_id) DO UPDATE SET
                     source=EXCLUDED.source,assignment_weight=EXCLUDED.assignment_weight""",
                assignment_rows
            )
        await db.execute(
            """INSERT INTO runtime_settings(key,value)
               VALUES('case_item_balanced_assignment_signature_v6',$1)
               ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",
            signature
        )

    for case_id, reason in skipped:
        log.warning("Keeping previous assignments for %s: %s", case_id, reason)
    log.info(
        "Balanced case assignment complete: %s cases updated, %s cases retained, %s items assigned; market item prices untouched",
        len(successful_case_ids), len(skipped), len(assignment_rows)
    )


@app.post("/api/cases")
async def cases_list(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    is_next_engine = str(body.get("engine", "")) == "next"
    async with pool.acquire() as db:
        definitions = await load_case_definitions(db)
        if is_next_engine:
            await sync_case_item_assignments_by_price(db, definitions)
            definitions = {key: definitions[key] for key in CASE_DISPLAY_ORDER if key in definitions}
        else:
            definitions = {key: definitions[key] for key in ("starter", "premium", "elite") if key in definitions}
        if is_next_engine:
            rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                    m.source_price_gold,m.item_type,m.image_url,m.price_gold,
                    m.game_model,m.skin_name,a.case_id AS case_id,COALESCE(a.assignment_weight,m.drop_weight) AS drop_weight
                FROM market_items m
                JOIN case_item_assignments a ON a.item_id=m.id
                WHERE m.enabled=TRUE AND a.case_id=ANY($1::text[])
                  AND m.item_type=ANY($2::text[]) AND m.image_url<>''
                ORDER BY a.case_id,m.id""",
                list(definitions.keys()), list(CASE_ITEM_TYPES))
        else:
            rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                    m.source_price_gold,m.item_type,m.image_url,m.price_gold,
                    m.game_model,m.skin_name,COALESCE(a.case_id,m.case_id) AS case_id,COALESCE(a.assignment_weight,m.drop_weight) AS drop_weight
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
                "rarity_id":int(r["rarity_id"] or 0),"rarity_color":r["rarity_color"],
                "rarity_background":r["rarity_background"],"source_price_gold":str(gold_to_int(r["source_price_gold"])),
                "type":r["item_type"],"image_url":r["image_url"],"price_gold":str(gold_to_int(r["price_gold"])),"drop_weight":int(r["drop_weight"] or 1)})
        rarity_aliases = {
            "rare": {"rare", "uncommon", "common", "редкий", "необычный", "обычный"},
            "epic": {"epic", "эпический", "эпическая", "эпическое"},
            "legendary": {"legendary", "легендарный", "легендарная", "легендарное"},
            "arcane": {"arcane", "тайный", "тайная", "тайное"},
            "nameless": {"nameless", "безымянный", "безымянная", "безымянное"},
        }
        for case_id, contents in case_contents.items():
            definition = definitions[case_id]
            knife_items = [item for item in contents if item["type"] == "knife_skin"]
            knife_weight = max(0, int(definition.get("knife_weight", 0)))
            knife_total_weight = sum(case_item_weight(item) for item in knife_items)
            for item in knife_items:
                item["drop_chance"] = round(
                    (knife_weight / 10000) * 100 * case_item_weight(item) / knife_total_weight, 6
                ) if knife_total_weight else 0

            odds = definition.get("odds") or CASE_DEFINITIONS["starter"]["odds"]
            if not definition.get("odds"):
                knife_weight = int(CASE_DEFINITIONS["starter"]["knife_weight"])
            rarity_pools = {}
            for rarity, weight in odds.items():
                aliases = rarity_aliases.get(str(rarity).casefold(), {str(rarity).casefold()})
                pool_items = [
                    item for item in contents
                    if item["type"] != "knife_skin"
                    and str(item.get("rarity", "")).casefold() in aliases
                ]
                if pool_items:
                    rarity_pools[str(rarity)] = (int(weight), pool_items)
            available_weight = sum(weight for weight, _ in rarity_pools.values())
            non_knife_probability = sum(int(value) for value in odds.values()) / 10000
            for weight, pool_items in rarity_pools.values():
                pool_weight = sum(case_item_weight(item) for item in pool_items)
                for item in pool_items:
                    item["drop_chance"] = round(
                        non_knife_probability * (weight / available_weight) * 100
                        * case_item_weight(item) / pool_weight, 6
                    ) if available_weight and pool_weight else 0
        recent = await db.fetch("""SELECT c.case_id,c.result_json,c.created_at
            FROM case_openings c
            WHERE c.telegram_id=$1
              AND COALESCE(c.result_json->'item'->>'name','') NOT IN
                ('Золотая корона','Джекпот','Аметистовая рамка','Золотая рамка','Ледяной ник','Рубиновый ник','Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд')
            ORDER BY c.id DESC LIMIT 8""",telegram_id)
    return {"cases":[{"id":key,"name":value["name"] if is_next_engine else value.get("legacy_name", value["name"]),"art_key":value["art_key"],
        "image_url":value.get("image_url") or "/static/next-engine/cases/"+value["art_key"]+".webp","enabled":bool(value.get("enabled",False)),
        "price_gold":str(value.get("price",0)),
        "odds":value.get("odds") or CASE_DEFINITIONS["starter"]["odds"],
        "knife_chance":int(value.get("knife_weight") or CASE_DEFINITIONS["starter"]["knife_weight"])/100,
        "items_count":len(case_contents[key]),
        "ready":bool(value.get("enabled",False) and len(case_contents[key])>0),
        "contents":case_contents[key]} for key,value in definitions.items()],
        "recent":[{"case_id":r["case_id"],"result":jsonb_object(r["result_json"]),"created_at":r["created_at"].isoformat()} for r in recent]}


@app.post("/api/live-drops")
async def live_drops(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        definitions = await load_case_definitions(db)
        rows = await db.fetch("""SELECT c.id,c.case_id,c.result_json,c.created_at,
                    p.player_id,
                    COALESCE(NULLIF(p.first_name,''),NULLIF(p.username,''),'Игрок') AS player_name,
                    COALESCE(p.username,'') AS player_username,
                    COALESCE(p.avatar,'') AS player_avatar
            FROM case_openings c
            JOIN players p ON p.telegram_id=c.telegram_id
            WHERE c.item_id IS NOT NULL
              AND COALESCE(c.result_json->'item'->>'name','') NOT IN
                ('Золотая корона','Джекпот','Аметистовая рамка','Золотая рамка','Ледяной ник','Рубиновый ник','Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд')
            ORDER BY c.id DESC LIMIT 12""")
    return {"drops":[{"id":int(r["id"]),"case_id":r["case_id"],
        "case_name":(definitions.get(str(r["case_id"])) or {}).get("name",str(r["case_id"])),
        "case_image_url":(definitions.get(str(r["case_id"])) or {}).get("image_url") or "/static/next-engine/cases/"+str((definitions.get(str(r["case_id"])) or {}).get("art_key") or r["case_id"])+".webp",
        "case_price_gold":str((definitions.get(str(r["case_id"])) or {}).get("price",0)),
        "item":jsonb_object(r["result_json"]).get("item",{}),
        "player_id":int(r["player_id"] or 0),"player_name":r["player_name"],
        "player_username":r["player_username"],"player_avatar":r["player_avatar"],
        "created_at":r["created_at"].isoformat()} for r in rows]}

async def choose_case_reward(db, definition, case_id, is_next_engine=True):
    is_next_engine = bool(is_next_engine)
    if is_next_engine:
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                m.source_price_gold,m.price_gold,m.item_type,m.effect_value,m.image_url,
                m.auctionable,m.tradable,m.game_model,m.skin_name,COALESCE(a.assignment_weight,m.drop_weight) AS drop_weight
            FROM market_items m
            JOIN case_item_assignments a ON a.item_id=m.id
            WHERE m.enabled=TRUE AND a.case_id=$1
              AND m.item_type=ANY($2::text[]) AND m.image_url<>''
            ORDER BY CASE WHEN m.item_type='knife_skin' THEN 1 ELSE 0 END,m.id ASC""",case_id,list(CASE_ITEM_TYPES))
    else:
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                m.source_price_gold,m.price_gold,m.item_type,m.effect_value,m.image_url,
                m.auctionable,m.tradable,m.game_model,m.skin_name,COALESCE(a.assignment_weight,m.drop_weight) AS drop_weight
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
            "rare": {
                "rare", "редкий", "редкая", "редкое",
                "common", "обычный", "обычная", "обычное",
                "uncommon", "необычный", "необычная", "необычное",
            },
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
    return reward


@app.post("/api/cases/prepare")
async def case_prepare(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    case_id = str(body.get("case_id", ""))
    async with pool.acquire() as db:
        async with db.transaction():
            definitions = await load_case_definitions(db)
            is_next_engine = str(body.get("engine", "")) == "next"
            if is_next_engine:
                await sync_case_item_assignments_by_price(db, definitions)
            definition = definitions.get(case_id)
            if not definition or not definition.get("enabled") or int(definition.get("price", 0)) <= 0:
                raise HTTPException(400, "Этот кейс пока не настроен владельцем.")
            if int(definition.get("knife_weight", 0)) < 0 or int(definition.get("knife_weight", 0)) >= 200:
                raise HTTPException(503, "Некорректный шанс выпадения ножей.")
            if sum(int(v) for v in definition.get("odds", {}).values()) + int(definition.get("knife_weight", 0)) != 10000:
                raise HTTPException(503, "Шансы кейса ещё не настроены на 100%.")
            player = await db.fetchrow("SELECT gold,is_vip FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Профиль не найден")
            price = int(definition["price"] * (0.5 if player["is_vip"] else 1))
            if gold_to_int(player["gold"]) < price:
                raise HTTPException(400, "Недостаточно GOLD для открытия кейса")
            reward = await choose_case_reward(db, definition, case_id, is_next_engine)
            reservation_id = secrets.token_urlsafe(32)
            await db.execute("""INSERT INTO case_open_reservations(reservation_id,telegram_id,case_id,item_id,expires_at)
                VALUES($1,$2,$3,$4,NOW() + INTERVAL '30 minutes')""", reservation_id, telegram_id, case_id, reward["id"])
            item = {"id":int(reward["id"]),"name":reward["name"],"skin_name":reward["skin_name"],
                "game_model":reward["game_model"],"description":reward["description"],"rarity":reward["rarity"],
                "rarity_id":int(reward["rarity_id"] or 0),"rarity_color":reward["rarity_color"],
                "rarity_background":reward["rarity_background"],"price_gold":str(gold_to_int(reward["price_gold"])),
                "source_price_gold":str(gold_to_int(reward["source_price_gold"])),"type":reward["item_type"],
                "effect_value":reward["effect_value"],"image_url":reward["image_url"],
                "auctionable":bool(reward["auctionable"]),"tradable":bool(reward["tradable"])}
            return {"reservationId":reservation_id,"item":item}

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
            if str(body.get("engine", "")) == "next":
                await sync_case_item_assignments_by_price(db, definitions)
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
            reservation_id = str(body.get("reservationId", ""))[:120]
            if reservation_id:
                reservation = await db.fetchrow("""SELECT telegram_id,case_id,item_id,expires_at > NOW() AS valid,consumed_at
                    FROM case_open_reservations WHERE reservation_id=$1 FOR UPDATE""", reservation_id)
                if not reservation or int(reservation["telegram_id"]) != int(telegram_id) or str(reservation["case_id"]) != case_id:
                    raise HTTPException(409, "Результат открытия устарел. Закрой и снова открой кейс.")
                if not reservation["valid"] or reservation["consumed_at"] is not None:
                    raise HTTPException(409, "Время подготовки результата истекло. Открой кейс заново.")
                reward = await db.fetchrow("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                    m.source_price_gold,m.price_gold,m.item_type,m.effect_value,m.image_url,m.auctionable,m.tradable,m.game_model,m.skin_name
                    FROM market_items m WHERE m.id=$1 AND m.enabled=TRUE AND m.image_url<>''""", reservation["item_id"])
                if not reward:
                    raise HTTPException(409, "Подготовленный предмет больше недоступен. Открой кейс заново.")
                await db.execute("UPDATE case_open_reservations SET consumed_at=NOW() WHERE reservation_id=$1", reservation_id)
            else:
                reward = await choose_case_reward(db, definition, case_id, str(body.get("engine", "")) == "next")
            inserted = await db.fetchval("""INSERT INTO player_inventory(telegram_id,item_id)
                VALUES($1,$2) ON CONFLICT DO NOTHING RETURNING item_id""",telegram_id,reward["id"])
            duplicate = inserted is None
            # Duplicate items do not generate a GOLD compensation.
            refund = 0
            new_balance = balance - price
            await db.execute("UPDATE players SET gold='G'||$2::text WHERE telegram_id=$1",telegram_id,str(new_balance))
            case_name = definition["name"] if str(body.get("engine", "")) == "next" else definition.get("legacy_name", definition["name"])
            await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'case_open', $2,'G'||$3::text,$4,$5)""",
                telegram_id,str(-price),"G"+str(new_balance),"Открытие кейса: "+case_name,"case:"+request_id)
            result = {"success":True,"case_id":case_id,"case_name":case_name,
                "paid":str(price),"balance":"G"+str(new_balance),"duplicate":duplicate,
                "compensation":str(refund),"item":{"id":int(reward["id"]),"name":reward["name"],
                "skin_name":reward["skin_name"],"game_model":reward["game_model"],
                "description":reward["description"],"rarity":reward["rarity"],
                "rarity_id":int(reward["rarity_id"] or 0),"rarity_color":reward["rarity_color"],
                "rarity_background":reward["rarity_background"],
                "price_gold":str(gold_to_int(reward["price_gold"])),
                "source_price_gold":str(gold_to_int(reward["source_price_gold"])),
                "type":reward["item_type"],"effect_value":reward["effect_value"],"image_url":reward["image_url"],
                "auctionable":bool(reward["auctionable"]),"tradable":bool(reward["tradable"])}}
            await db.execute("""INSERT INTO case_openings(request_id,telegram_id,case_id,paid_gold,item_id,result_json)
                VALUES($1,$2,$3,$4,$5,$6::jsonb)""",request_id,telegram_id,case_id,price,reward["id"],json.dumps(result,ensure_ascii=False))
    return result

@app.post("/api/cases/sell")
async def case_sell(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    try:
        item_id = int(body.get("item_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный предмет")
    request_id = str(body.get("request_id", ""))[:100]
    if not item_id or not request_id:
        raise HTTPException(400, "Не хватает данных о продаже")
    async with pool.acquire() as db:
        async with db.transaction():
            opening = await db.fetchrow(
                """SELECT item_id,result_json FROM case_openings
                   WHERE request_id=$1 AND telegram_id=$2 FOR UPDATE""",
                request_id, telegram_id
            )
            if not opening or int(opening["item_id"] or 0) != item_id:
                raise HTTPException(404, "Награда этого открытия не найдена")
            result_data = jsonb_object(opening["result_json"])
            if result_data.get("duplicate"):
                raise HTTPException(409, "Повторный предмет уже компенсирован")
            item = await db.fetchrow(
                """SELECT m.name,m.price_gold FROM market_items m
                   JOIN player_inventory i ON i.item_id=m.id
                   WHERE i.telegram_id=$1 AND m.id=$2 FOR UPDATE OF i,m""",
                telegram_id, item_id
            )
            if not item:
                raise HTTPException(409, "Предмет уже забран, продан или отсутствует в инвентаре")
            locked = await db.fetchval(
                """SELECT EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1 AND status='active')
                   OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending'
                     AND (offered_item_id=$1 OR requested_item_id=$1))""",
                item_id
            )
            if locked:
                raise HTTPException(409, "Предмет участвует в обмене или аукционе")
            amount = gold_to_int(item["price_gold"])
            if amount <= 0:
                raise HTTPException(400, "У предмета не настроена цена")
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Профиль не найден")
            balance = gold_to_int(player["gold"]) + amount
            await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2", telegram_id, item_id)
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G"+str(balance), telegram_id)
            await db.execute(
                """INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                   VALUES($1,'case_sell',$2,$3,$4,$5)""",
                telegram_id, str(amount), "G"+str(balance), "Продажа предмета из кейса: "+item["name"],
                "case:sell:"+request_id
            )
    return {"success": True, "amount": str(amount), "balance": str(balance)}


@app.post("/api/upgrade")
async def skin_upgrade(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    action = str(body.get("action", "options")).lower()
    def chance_for(source, target):
        # Upgrade odds must follow the actual current GOLD prices, not rarity labels.
        # 80% at equal value, then decrease proportionally as the target gets more expensive.
        source_price = max(1, gold_to_int(source["price_gold"]))
        target_price = max(source_price + 1, gold_to_int(target["price_gold"]))
        return max(10, min(8000, int(8000 * source_price / target_price)))
    async with pool.acquire() as db:
        if action == "options":
            try:
                source_id = int(body.get("source_id", 0))
            except (TypeError, ValueError):
                raise HTTPException(400, "Некорректный исходный предмет")
            source = await db.fetchrow("""SELECT m.id,m.name,m.rarity,m.item_type,m.price_gold FROM market_items m
                JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2
                AND m.item_type IN ('weapon_skin','knife_skin')""", telegram_id, source_id)
            if not source:
                raise HTTPException(404, "Этот скин не найден в твоём инвентаре")
            targets = await db.fetch("""SELECT DISTINCT ON (
                    m.item_type,
                    lower(trim(COALESCE(NULLIF(m.game_model,''), m.name))),
                    lower(trim(COALESCE(NULLIF(m.skin_name,''), m.name)))
                ) m.id,m.name,m.rarity,m.item_type,m.image_url,m.price_gold
                FROM market_items m WHERE m.enabled=TRUE AND m.item_type IN ('weapon_skin','knife_skin')
                AND m.image_url<>'' AND m.id<>$1
                AND NOT EXISTS(SELECT 1 FROM player_inventory i WHERE i.telegram_id=$2 AND i.item_id=m.id)
                AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
                AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
                ORDER BY
                    m.item_type,
                    lower(trim(COALESCE(NULLIF(m.game_model,''), m.name))),
                    lower(trim(COALESCE(NULLIF(m.skin_name,''), m.name))),
                    m.id DESC""", source_id, telegram_id)
            # Only equal or more expensive targets are allowed. DISTINCT ON
            # collapses duplicate catalog rows for the same model/skin pair.
            source_price = gold_to_int(source["price_gold"])
            result = []
            seen_targets = set()
            for target in targets:
                target_price = gold_to_int(target["price_gold"])
                if target_price < source_price:
                    continue
                identity = (str(target["item_type"]).lower(),
                            str(target["game_model"] or "").strip().lower() if "game_model" in target else "",
                            str(target["name"]).strip().lower())
                if identity in seen_targets:
                    continue
                seen_targets.add(identity)
                chance = chance_for(source, target)
                result.append({"id": int(target["id"]), "name": target["name"], "rarity": target["rarity"],
                    "type": target["item_type"], "image_url": target["image_url"], "price_gold": str(gold_to_int(target["price_gold"])),
                    "chance_percent": round(chance / 100, 2)})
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
            source = await db.fetchrow("""SELECT m.id,m.name,m.rarity,m.item_type,m.price_gold FROM market_items m
                JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2
                AND m.item_type IN ('weapon_skin','knife_skin') FOR UPDATE OF i""", telegram_id, source_id)
            if not source:
                raise HTTPException(404, "Исходный скин уже отсутствует в инвентаре")
            target = await db.fetchrow("""SELECT id,name,rarity,item_type,image_url,price_gold FROM market_items m
                WHERE id=$1 AND enabled=TRUE AND item_type IN ('weapon_skin','knife_skin') AND image_url<>''
                AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
                AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
                FOR UPDATE""", target_id)
            if not target:
                raise HTTPException(404, "Целевой скин больше недоступен")
            if gold_to_int(target["price_gold"]) < gold_to_int(source["price_gold"]):
                raise HTTPException(400, "Целевой скин должен быть не дешевле исходного")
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
            FROM market_items m WHERE m.enabled=TRUE AND m.case_id='' AND m.item_type IN ('weapon_skin','knife_skin','glove_skin','charm','sticker') ORDER BY m.id DESC""", telegram_id)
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
                  AND COALESCE(case_id,'')='' AND item_type IN ('weapon_skin','knife_skin','glove_skin','charm','sticker')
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
        rows=await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.effect_value,m.image_url,m.price_gold,m.auctionable,m.tradable,m.game_model,m.skin_name,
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
            "type":kind,"effect_value":r["effect_value"],"image_url":r["image_url"],"price_gold":str(gold_to_int(r["price_gold"])),"auctionable":bool(r["auctionable"]),"tradable":bool(r["tradable"]),"auction_available":bool(r["auction_available"]),"trade_available":bool(r["trade_available"]),"equipped":equipped,
            "acquired_at":r["acquired_at"].isoformat()})
    return {"items":items,"active":active}


@app.post("/api/inventory/sell")
async def inventory_sell(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    try:
        item_id = int(body.get("item_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный предмет")
    if item_id <= 0:
        raise HTTPException(400, "Некорректный предмет")

    reference_id = "inventory:sell:" + str(telegram_id) + ":" + str(item_id) + ":" + secrets.token_hex(8)
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow(
                "SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id
            )
            if not player:
                raise HTTPException(404, "Профиль не найден")
            item = await db.fetchrow("""SELECT m.id,m.name,m.item_type,m.effect_value,m.image_url,m.price_gold
                FROM player_inventory i JOIN market_items m ON m.id=i.item_id
                WHERE i.telegram_id=$1 AND i.item_id=$2
                FOR UPDATE OF i,m""", telegram_id, item_id)
            if not item:
                raise HTTPException(404, "Предмет уже отсутствует в инвентаре")
            if item["name"] in {"Префикс · Разработчик", "Префикс · Администратор"}:
                raise HTTPException(403, "Ролевой префикс нельзя продать")
            locked = await db.fetchval("""SELECT
                EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1 AND status='active')
                OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending'
                    AND (offered_item_id=$1 OR requested_item_id=$1))""", item_id)
            if locked:
                raise HTTPException(409, "Предмет участвует в активной сделке и пока не может быть продан")
            price = gold_to_int(item["price_gold"])
            if price <= 0:
                raise HTTPException(400, "У этого предмета не настроена цена продажи")
            balance = gold_to_int(player["gold"])
            new_balance = balance + price
            deleted = await db.fetchrow(
                "DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2 RETURNING item_id",
                telegram_id, item_id
            )
            if not deleted:
                raise HTTPException(409, "Предмет уже был продан или перемещён")
            kind = item["item_type"]
            await db.execute("DELETE FROM player_equipped_case_items WHERE telegram_id=$1 AND item_id=$2", telegram_id, item_id)
            if kind == "prefix":
                await db.execute("UPDATE players SET profile_prefix_item_id=NULL WHERE telegram_id=$1 AND profile_prefix_item_id=$2", telegram_id, item_id)
            elif kind == "decoration":
                await db.execute("UPDATE players SET profile_decoration_item_id=NULL WHERE telegram_id=$1 AND profile_decoration_item_id=$2", telegram_id, item_id)
            elif kind == "avatar":
                await db.execute("UPDATE players SET avatar='' WHERE telegram_id=$1 AND avatar=$2", telegram_id, item["image_url"] or "")
            elif kind == "frame":
                await db.execute("UPDATE players SET profile_frame='' WHERE telegram_id=$1 AND profile_frame=$2", telegram_id, item["effect_value"] or "")
            elif kind == "nickname_font":
                await db.execute("UPDATE players SET profile_nickname_font='default' WHERE telegram_id=$1 AND profile_nickname_font=$2", telegram_id, item["effect_value"] or "")
            elif kind == "nickname_color":
                await db.execute("""UPDATE players SET
                    nickname_color=CASE WHEN nickname_color=$2 THEN '' ELSE nickname_color END,
                    profile_nickname_effect=CASE WHEN profile_nickname_effect=$3 THEN '' ELSE profile_nickname_effect END
                    WHERE telegram_id=$1""", telegram_id, item["effect_value"] or "", item["effect_value"] or "")
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G" + str(new_balance), telegram_id)
            await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'market',$2,$3,$4,$5)""", telegram_id, str(price), "G" + str(new_balance),
                "Продажа: " + str(item["name"]), reference_id)

    return {"success": True, "balance": "G" + str(new_balance), "sold": str(price),
            "message": "Предмет продан за " + format(price, ",").replace(",", " ") + " GOLD"}


@app.post("/api/player-market")
async def player_market_api(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, tid = await authenticated_user(request)
    action = str(body.get("action", "list")).lower()
    async with pool.acquire() as db:
        if action == "create":
            try:
                item_id = int(body.get("item_id", 0))
                price = int(str(body.get("price_gold", "")).strip())
            except (TypeError, ValueError):
                raise HTTPException(400, "Укажи целую цену в GOLD")
            if item_id <= 0 or price < 1 or price > 1_000_000_000_000_000:
                raise HTTPException(400, "Цена должна быть от 1 до 1 000 000 000 000 000 GOLD")
            async with db.transaction():
                item = await db.fetchrow("""SELECT m.id,m.name,m.item_type,m.effect_value
                    FROM player_inventory i JOIN market_items m ON m.id=i.item_id
                    WHERE i.telegram_id=$1 AND i.item_id=$2 FOR UPDATE OF i,m""", tid, item_id)
                if not item:
                    raise HTTPException(404, "Предмет не найден в твоём инвентаре")
                if item["name"] in {"Префикс · Разработчик", "Префикс · Администратор"} or item["effect_value"] in {"[DEVELOPER]", "[ADMIN]"}:
                    raise HTTPException(403, "Служебный префикс нельзя выставить на рынок")
                locked = await db.fetchval("""SELECT
                    EXISTS(SELECT 1 FROM player_market_listings WHERE item_id=$1 AND status='active')
                    OR EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1 AND status='active')
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=$1 OR requested_item_id=$1))""", item_id)
                if locked:
                    raise HTTPException(409, "Предмет уже участвует в другой сделке")
                removed = await db.fetchrow("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2 RETURNING item_id", tid, item_id)
                if not removed:
                    raise HTTPException(409, "Предмет уже перемещён")
                await db.execute("DELETE FROM player_equipped_case_items WHERE telegram_id=$1 AND item_id=$2", tid, item_id)
                if item["item_type"] == "prefix":
                    await db.execute("UPDATE players SET profile_prefix_item_id=NULL WHERE telegram_id=$1 AND profile_prefix_item_id=$2", tid, item_id)
                elif item["item_type"] == "decoration":
                    await db.execute("UPDATE players SET profile_decoration_item_id=NULL WHERE telegram_id=$1 AND profile_decoration_item_id=$2", tid, item_id)
                await db.execute("INSERT INTO player_market_listings(seller_id,item_id,price_gold) VALUES($1,$2,$3)", tid, str(price))
        elif action == "buy":
            try:
                listing_id = int(body.get("listing_id", 0))
            except (TypeError, ValueError):
                raise HTTPException(400, "Некорректное объявление")
            async with db.transaction():
                listing = await db.fetchrow("""SELECT l.*,m.name FROM player_market_listings l
                    JOIN market_items m ON m.id=l.item_id
                    WHERE l.id=$1 AND l.status='active' FOR UPDATE OF l""", listing_id)
                if not listing:
                    raise HTTPException(404, "Объявление уже недоступно")
                if int(listing["seller_id"]) == int(tid):
                    raise HTTPException(400, "Нельзя купить собственный предмет")
                if await db.fetchval("SELECT EXISTS(SELECT 1 FROM player_inventory WHERE telegram_id=$1 AND item_id=$2)", tid, listing["item_id"]):
                    raise HTTPException(409, "Этот предмет уже есть у тебя")
                participants = await db.fetch("SELECT telegram_id,gold FROM players WHERE telegram_id=ANY($1::bigint[]) ORDER BY telegram_id FOR UPDATE",
                    sorted([int(tid), int(listing["seller_id"])]))
                people = {int(p["telegram_id"]): p for p in participants}
                buyer, seller = people.get(int(tid)), people.get(int(listing["seller_id"]))
                if not buyer or not seller:
                    raise HTTPException(404, "Профиль покупателя или продавца не найден")
                price = gold_to_int(listing["price_gold"])
                buyer_balance = gold_to_int(buyer["gold"])
                if buyer_balance < price:
                    raise HTTPException(400, "Недостаточно GOLD")
                seller_balance = gold_to_int(seller["gold"]) + price
                await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G"+str(buyer_balance-price), tid)
                await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G"+str(seller_balance), listing["seller_id"])
                moved = await db.fetchrow("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING RETURNING item_id", tid, listing["item_id"])
                if not moved:
                    raise HTTPException(409, "Не удалось передать предмет покупателю")
                await db.execute("UPDATE player_market_listings SET status='sold',sold_at=NOW() WHERE id=$1 AND status='active'", listing_id)
                await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES($1,'market',$2,$3,$4,$5)""", tid, str(-price), "G"+str(buyer_balance-price),
                    "Покупка у игрока: "+str(listing["name"]), "player-market:buyer:"+str(listing_id))
                await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES($1,'market',$2,$3,$4,$5)""", listing["seller_id"], str(price), "G"+str(seller_balance),
                    "Продажа игроку: "+str(listing["name"]), "player-market:seller:"+str(listing_id))
            return {"success": True, "balance": "G"+str(buyer_balance-price), "message": "Предмет куплен у игрока"}
        elif action == "cancel":
            try:
                listing_id = int(body.get("listing_id", 0))
            except (TypeError, ValueError):
                raise HTTPException(400, "Некорректное объявление")
            async with db.transaction():
                listing = await db.fetchrow("SELECT * FROM player_market_listings WHERE id=$1 AND seller_id=$2 AND status='active' FOR UPDATE", listing_id, tid)
                if not listing:
                    raise HTTPException(404, "Активное объявление не найдено")
                await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING", tid, listing["item_id"])
                await db.execute("UPDATE player_market_listings SET status='cancelled' WHERE id=$1", listing_id)
        elif action != "list":
            raise HTTPException(400, "Неизвестное действие")
        rows = await db.fetch("""SELECT l.id,l.item_id,l.seller_id,l.price_gold,l.created_at,
                m.name,m.rarity,m.item_type,m.image_url,p.player_id AS seller_player_id,p.first_name AS seller_name
            FROM player_market_listings l JOIN market_items m ON m.id=l.item_id
            JOIN players p ON p.telegram_id=l.seller_id
            WHERE l.status='active' ORDER BY l.created_at DESC LIMIT 100""")
        own = await db.fetch("""SELECT l.id,l.item_id,l.price_gold,l.created_at,m.name,m.rarity,m.image_url
            FROM player_market_listings l JOIN market_items m ON m.id=l.item_id
            WHERE l.status='active' AND l.seller_id=$1 ORDER BY l.created_at DESC""", tid)
    def listing_json(r, mine=False):
        return {"id":int(r["id"]),"item_id":int(r["item_id"]),"name":r["name"],"rarity":r["rarity"],
            "type":"player_listing" if mine else r["item_type"],"image_url":r["image_url"],
            "price_gold":str(gold_to_int(r["price_gold"])),"seller_id":int(tid) if mine else int(r["seller_player_id"]),
            "seller_name":"Ты" if mine else (r["seller_name"] or "Игрок"),"created_at":r["created_at"].isoformat()}
    return {"listings":[listing_json(r) for r in rows],"own_listings":[listing_json(r,True) for r in own]}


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
            FROM market_items WHERE item_type IN ('weapon_skin','knife_skin','glove_skin','charm','sticker') ORDER BY id DESC""")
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
    if not data:
        await pool.execute("UPDATE players SET avatar='' WHERE telegram_id=$1",tid)
        return {"success":True,"avatar":""}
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
    body,telegram_id=await authenticated_user(request)
    category=str(body.get("category","all"))
    date_from=str(body.get("date_from",""))[:10] or None
    date_to=str(body.get("date_to",""))[:10] or None
    async with pool.acquire() as db:
        tx=await db.fetch("""SELECT kind AS category,amount::numeric AS amount,description,created_at
            FROM transactions WHERE telegram_id=$1 AND kind NOT IN ('game','case_open')
            AND ($2='all'
                OR ($2='purchases' AND kind IN ('market','purchase')
                    AND (description ILIKE 'Покупка:%' OR description ILIKE 'Покупка у игрока:%'))
                OR ($2='spending' AND amount::numeric<0)
                OR ($2='credits' AND amount::numeric>0)
                OR ($2='trades' AND kind='trade')
                OR ($2='auction' AND kind='auction'))
            AND ($3::date IS NULL OR created_at >= $3::date)
            AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            ORDER BY created_at DESC LIMIT 100""",telegram_id,category,date_from,date_to)
        case_rows=await db.fetch("""SELECT 'case_open' AS category,-paid_gold::numeric AS amount,
            'Открытие кейса: '||case_id||COALESCE(' · '||(result_json->'item'->>'name'),'') AS description,created_at
            FROM case_openings WHERE telegram_id=$1 AND ($2='all' OR $2='spending')
            AND ($3::date IS NULL OR created_at >= $3::date)
            AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            ORDER BY created_at DESC LIMIT 100""",telegram_id,category,date_from,date_to)
    items=[{"category":r["category"],"amount":int(r["amount"]),"description":r["description"],"created_at":r["created_at"].isoformat()} for r in list(tx)+list(case_rows)]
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
                          AND regexp_replace(price_gold,'[^0-9]','','g') ~ '^[1-9][0-9]*$'
                          AND next_price_change_at<=NOW()
                        ORDER BY next_price_change_at
                        FOR UPDATE SKIP LOCKED LIMIT 200""",
                        ["weapon_skin","knife_skin","glove_skin","charm","sticker"])
                    for item in due:
                        old_price = max(1, int(re.sub(r"[^0-9]", "", str(item["price_gold"]))))
                        base_price = max(1, int(re.sub(r"[^0-9]", "", str(item["base_price_gold"] or "0")) or old_price))
                        minimum = max(1, int(re.sub(r"[^0-9]", "", str(item["price_min_gold"] or "0")) or max(1, base_price // 2)))
                        maximum = max(minimum, int(re.sub(r"[^0-9]", "", str(item["price_max_gold"] or "0")) or base_price * 5 // 2))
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
            await db.execute("INSERT INTO global_chat_messages(telegram_id,message) VALUES($1,$2)",tid,message)
            return {"sent":True}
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

                THEN (e.details->>'target_id')::bigint ELSE NULL END
            WHERE e.event='skin_upgrade_success'
        )
        SELECT d.telegram_id FROM all_drops d
        JOIN players p ON p.telegram_id=d.telegram_id AND p.is_deleted=FALSE
        GROUP BY d.telegram_id ORDER BY MAX(d.value) DESC,d.telegram_id ASC LIMIT 1""")
    result=[]
    if richest_id is not None and int(richest_id)==int(telegram_id):
        result.append("Самый богатый")
    if luckiest_id is not None and int(luckiest_id)==int(telegram_id):
        result.append("Самый везучий")
    return result


async def case_profile_statistics(db, telegram_id: int):
    definitions = await load_case_definitions(db)
    case_ids = list(definitions.keys())
    if not case_ids:
        return {"cases_opened":0,"gold_spent":"0","items_received":0,"best_drop":None,"favorite_case":None}
    totals = await db.fetchrow("""SELECT COUNT(*) AS cases_opened,
            COALESCE(SUM(paid_gold),0) AS gold_spent,
            COUNT(item_id) AS items_received
        FROM case_openings
        WHERE telegram_id=$1 AND case_id=ANY($2::text[])""", telegram_id, case_ids)
    best = await db.fetchrow("""SELECT case_id,
            result_json->'item'->>'name' AS item_name,
            CASE WHEN COALESCE(result_json->'item'->>'price_gold','') ~ '^[0-9]+$'
                 THEN (result_json->'item'->>'price_gold')::numeric ELSE 0 END AS price_gold
        FROM case_openings
        WHERE telegram_id=$1 AND case_id=ANY($2::text[]) AND item_id IS NOT NULL
        ORDER BY price_gold DESC,id DESC LIMIT 1""", telegram_id, case_ids)
    favorite = await db.fetchrow("""SELECT case_id,COUNT(*) AS opens
        FROM case_openings
        WHERE telegram_id=$1 AND case_id=ANY($2::text[])
        GROUP BY case_id ORDER BY COUNT(*) DESC,case_id ASC LIMIT 1""", telegram_id, case_ids)
    best_drop = None
    if best:
        best_drop = {"name":best["item_name"] or "Предмет","price_gold":str(int(best["price_gold"])),
            "case_id":best["case_id"],"case_name":(definitions.get(str(best["case_id"])) or {}).get("name",str(best["case_id"]))}
    favorite_case = None
    if favorite:
        favorite_case = {"case_id":favorite["case_id"],
            "name":(definitions.get(str(favorite["case_id"])) or {}).get("name",str(favorite["case_id"])),
            "opens":int(favorite["opens"])}
    return {"cases_opened":int(totals["cases_opened"]),
        "gold_spent":str(int(totals["gold_spent"])),
        "items_received":int(totals["items_received"]),
        "best_drop":best_drop,"favorite_case":favorite_case}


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
        case_stats = await case_profile_statistics(db, telegram_id)
        task_titles = await db.fetch("SELECT title FROM player_task_titles WHERE telegram_id=$1 ORDER BY created_at,title",telegram_id)
        equipped_titles = await db.fetch("SELECT title FROM player_equipped_titles WHERE telegram_id=$1 ORDER BY position,created_at",telegram_id)
    unlocked_titles = list(dict.fromkeys(str(r["title"]) for r in task_titles if r["title"]))
    if telegram_id == int(OWNER_TELEGRAM_ID) and "Разработчик" not in unlocked_titles:
        unlocked_titles.insert(0, "Разработчик")
    if player["is_vip"] and "VIP" not in unlocked_titles:
        unlocked_titles.append("VIP")
    title_list = [str(r["title"]) for r in equipped_titles if str(r["title"]) in unlocked_titles][:3]
    return {"player":{"id":player["player_id"],"username":player["username"],"first_name":player["first_name"],"gold":str(gold_to_int(player["gold"])),"xp":player["xp"],"level":player["level"],"vip":player["is_vip"],"avatar":player["avatar"],"frame":player["profile_frame"],"nickname_color":player["nickname_color"],"nickname_font":player["profile_nickname_font"],"nickname_effect":player["profile_nickname_effect"],"decoration_value":player["decoration_value"] or "","decoration_image_url":player["decoration_image_url"] or "","prefix":player["prefix_value"] or "","prefix_description":player["prefix_description"] or "","task_titles":title_list,"unlocked_titles":unlocked_titles,"created_at":player["created_at"].isoformat()},"stats":case_stats}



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
        case_stats = await case_profile_statistics(db, target_telegram_id)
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
        "stats":case_stats}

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
        stats = await db.fetchrow("""SELECT
            (SELECT COUNT(*) FROM case_openings WHERE telegram_id=$1) AS cases_all,
            (SELECT COUNT(*) FROM case_openings WHERE telegram_id=$1 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) AS cases_daily,
            (SELECT COUNT(*) FROM case_openings WHERE telegram_id=$1 AND created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC')) AS cases_weekly,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event IN ('skin_upgrade_success','skin_upgrade_failed')) AS upgrades_all,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event IN ('skin_upgrade_success','skin_upgrade_failed') AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) AS upgrades_daily,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event IN ('skin_upgrade_success','skin_upgrade_failed') AND created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC')) AS upgrades_weekly,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event='skin_upgrade_success') AS upgrade_success_all,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event='skin_upgrade_success' AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) AS upgrade_success_daily,
            (SELECT COUNT(*) FROM account_events WHERE telegram_id=$1 AND event='skin_upgrade_success' AND created_at >= date_trunc('week',NOW() AT TIME ZONE 'UTC')) AS upgrade_success_weekly""",telegram_id)
        player = await db.fetchrow("""SELECT xp,level,
                (NOW() AT TIME ZONE 'UTC')::date AS today,
                date_trunc('week',NOW() AT TIME ZONE 'UTC')::date AS week_start
            FROM players WHERE telegram_id=$1""",telegram_id)
        claims=await db.fetch("SELECT reward_key,claim_date FROM progress_claims WHERE telegram_id=$1",telegram_id)
    if not player: raise HTTPException(404,"Профиль не найден")
    metric_values={
        ("permanent","cases"):int(stats["cases_all"]),
        ("daily","cases"):int(stats["cases_daily"]),
        ("weekly","cases"):int(stats["cases_weekly"]),
        ("permanent","upgrades"):int(stats["upgrades_all"]),
        ("daily","upgrades"):int(stats["upgrades_daily"]),
        ("weekly","upgrades"):int(stats["upgrades_weekly"]),
        ("permanent","upgrade_success"):int(stats["upgrade_success_all"]),
        ("daily","upgrade_success"):int(stats["upgrade_success_daily"]),
        ("weekly","upgrade_success"):int(stats["upgrade_success_weekly"]),
        ("permanent","level"):int(player["level"]),
    }
    definitions={
        "d_case_1":("daily","Первый кейс","Открой один кейс сегодня","cases",1,50,0,""),
        "d_case_3":("daily","Три открытия","Открой три кейса сегодня","cases",3,120,0,""),
        "d_upgrade_1":("daily","Первая попытка","Сделай одну попытку апгрейда сегодня","upgrades",1,100,0,""),
        "w_case_10":("weekly","Коллекционер недели","Открой 10 кейсов за неделю","cases",10,600,0,""),
        "w_upgrade_5":("weekly","Неделя улучшений","Сделай 5 попыток апгрейда за неделю","upgrades",5,700,0,""),
        "w_upgrade_success_3":("weekly","Точный расчёт","Успешно улучши 3 предмета за неделю","upgrade_success",3,1000,0,""),
        "p_case_100":("permanent","Сотня открытий","Открой 100 кейсов","cases",100,0,200,""),
        "p_upgrade_25":("permanent","Путь улучшений","Сделай 25 попыток апгрейда","upgrades",25,0,250,""),
        "p_upgrade_success_10":("permanent","Мастер апгрейда","Успешно улучши 10 предметов","upgrade_success",10,1500,300,"Титул «Мастер апгрейда»"),
        "p_level_5":("permanent","Первые ступени","Достигни 5 уровня","level",5,0,100,""),
        "p_level_25":("permanent","Ветеран TOKYONIX","Достигни 25 уровня","level",25,3000,500,"Титул «Ветеран TOKYONIX»"),
    }
    groups={"daily_tasks":[],"weekly_tasks":[],"permanent_tasks":[]}
    scope_dates={"daily":str(player["today"]),"weekly":str(player["week_start"]),"permanent":"2000-01-01"}
    claimed={(str(r["reward_key"]),str(r["claim_date"])) for r in claims}
    for key,(scope,title,description,metric,target,reward_gold,reward_xp,special_reward) in definitions.items():
        value=metric_values[(scope,metric)]
        date_key=scope_dates[scope]
        groups[scope+"_tasks"].append({"id":key,"title":title,"description":description,
            "progress":min(value,target),"target":target,"reward_gold":reward_gold,"reward_xp":reward_xp,
            "special_reward":special_reward,"completed":value>=target,"claimed":(key,date_key) in claimed})
    return {**groups,"date":str(player["today"]),"week_start":str(player["week_start"])}


@app.post("/api/progress/claim")
async def claim_progress_reward(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503,"Bot is not configured")
    body,telegram_id=await authenticated_user(request)
    reward_key=str(body.get("id",""))
    definitions={
        "d_case_1":("daily","cases",1,50,0,""),
        "d_case_3":("daily","cases",3,120,0,""),
        "d_upgrade_1":("daily","upgrades",1,100,0,""),
        "w_case_10":("weekly","cases",10,600,0,""),
        "w_upgrade_5":("weekly","upgrades",5,700,0,""),
        "w_upgrade_success_3":("weekly","upgrade_success",3,1000,0,""),
        "p_case_100":("permanent","cases",100,0,200,""),
        "p_upgrade_25":("permanent","upgrades",25,0,250,""),
        "p_upgrade_success_10":("permanent","upgrade_success",10,1500,300,"Титул «Мастер апгрейда»"),
        "p_level_5":("permanent","level",5,0,100,""),
        "p_level_25":("permanent","level",25,3000,500,"Титул «Ветеран TOKYONIX»"),
    }
    if reward_key not in definitions: raise HTTPException(400,"Неизвестная награда")
    scope,metric,target,reward_gold,reward_xp,special_reward=definitions[reward_key]
    async with pool.acquire() as db:
        async with db.transaction():
            player=await db.fetchrow("SELECT gold,xp,level FROM players WHERE telegram_id=$1 FOR UPDATE",telegram_id)
            if not player: raise HTTPException(404,"Профиль не найден")
            today=await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
            week_start=await db.fetchval("SELECT date_trunc('week',NOW() AT TIME ZONE 'UTC')::date")
            claim_date=today if scope=="daily" else week_start if scope=="weekly" else await db.fetchval("SELECT DATE '2000-01-01'")
            already=await db.fetchval("SELECT EXISTS(SELECT 1 FROM progress_claims WHERE telegram_id=$1 AND reward_key=$2 AND claim_date=$3)",telegram_id,reward_key,claim_date)
            if already: raise HTTPException(409,"Эта награда уже получена")
            if metric=="level":
                value=int(player["level"])
            else:
                table="case_openings" if metric=="cases" else "account_events"
                if metric=="cases":
                    event_filter=""
                elif metric=="upgrades":
                    event_filter=" AND event IN ('skin_upgrade_success','skin_upgrade_failed')"
                else:
                    event_filter=" AND event='skin_upgrade_success'"
                if scope=="permanent":
                    query="SELECT COUNT(*) FROM "+table+" WHERE telegram_id=$1"+event_filter
                    value=int(await db.fetchval(query,telegram_id))
                else:
                    period_end=claim_date+timedelta(days=1 if scope=="daily" else 7)
                    query="SELECT COUNT(*) FROM "+table+" WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < $3::date"+event_filter
                    value=int(await db.fetchval(query,telegram_id,claim_date,period_end))
            if value<target: raise HTTPException(400,"Задание ещё не выполнено")
            progress=await apply_xp_progress(db,telegram_id,player,gold_to_int(player["gold"]),reward_xp)
            balance=progress["balance"]+reward_gold
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2","G"+str(balance),telegram_id)
            await db.execute("INSERT INTO progress_claims (telegram_id,reward_key,claim_date,amount,reward_xp,special_reward) VALUES ($1,$2,$3,$4,$5,$6)",
                telegram_id,reward_key,claim_date,str(reward_gold),reward_xp,special_reward)
            if special_reward:
                await db.execute("INSERT INTO player_task_titles(telegram_id,reward_key,title) VALUES($1,$2,$3) ON CONFLICT(telegram_id,reward_key) DO NOTHING",
                    telegram_id,reward_key,special_reward)
            if reward_gold:
                await db.execute("""INSERT INTO transactions (telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES ($1,'reward',$2,$3,$4,$5)""",telegram_id,str(reward_gold),"G"+str(balance),"Награда за задание: "+reward_key,
                    "progress:"+str(telegram_id)+":"+reward_key+":"+str(claim_date))
    return {"claimed":True,"amount":reward_gold,"xp":reward_xp,"level":progress["level"],
        "level_rewards":progress["level_rewards"],"special_reward":special_reward,
        "balance":str(balance),"message":"Награда за задание получена!"}




# ------------------------- OWNER ADMIN PANEL -------------------------
@app.post("/api/admin/check")
async def admin_check(request: Request):
    _, admin_id = await require_admin(request)
    return {"authorized": True, "admin_id": admin_id, "owner": str(admin_id) == OWNER_TELEGRAM_ID}


@app.post("/api/admin/logs")
async def admin_logs(request: Request):
    _, admin_id = await require_owner(request)
    async with pool.acquire() as db:
        rows = await db.fetch("""SELECT a.id,a.admin_id,a.action,a.target_id,a.details,a.created_at,
            COALESCE(NULLIF(ad.first_name,''),NULLIF(ad.username,''),'') AS admin_name,
            COALESCE(NULLIF(t.first_name,''),NULLIF(t.username,''),'') AS target_name
            FROM admin_actions a
            LEFT JOIN players ad ON ad.telegram_id=a.admin_id
            LEFT JOIN players t ON t.telegram_id=a.target_id
            ORDER BY a.id DESC LIMIT 100""")
    return {"logs":[{"id":r["id"],"admin_id":r["admin_id"],"admin_name":r["admin_name"],
        "action":r["action"],"action_label":ADMIN_ACTION_LABELS.get(r["action"],r["action"]),
        "target_id":r["target_id"],"target_name":r["target_name"],
        "details":r["details"] or {},"created_at":r["created_at"].isoformat()} for r in rows]}


@app.post("/api/admin/overview")
async def admin_overview(request: Request):
    _, admin_id = await require_owner(request)
    async with pool.acquire() as db:
        players = await db.fetchrow("""SELECT COUNT(*) AS total,
            COUNT(*) FILTER (WHERE last_seen > NOW() - INTERVAL '15 minutes') AS active,
            COALESCE(SUM(substring(gold from 2)::numeric),0) AS gold FROM players WHERE is_deleted=FALSE""")
        cases = await db.fetchrow("""SELECT COUNT(*) AS opened,COALESCE(SUM(paid_gold::numeric),0) AS spent
            FROM case_openings""")
    return {"players":int(players["total"]),"active":int(players["active"]),
        "gold":str(int(players["gold"])),"cases_opened":int(cases["opened"]),
        "gold_spent":str(int(cases["spent"]))}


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
    if target_id<=0 or action not in {"remove","clear","grant"}:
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
            if action=="grant":
                if item_id<=0:
                    raise HTTPException(400,"Не выбран предмет")
                item=await db.fetchrow("SELECT id,name,item_type FROM market_items WHERE id=$1",item_id)
                if not item:
                    raise HTTPException(404,"Предмет каталога не найден")
                if item["name"] == "Префикс · Разработчик" and target_id != int(OWNER_TELEGRAM_ID):
                    raise HTTPException(403,"Префикс разработчика нельзя выдавать другим игрокам")
                if item["name"] == "Префикс · Администратор":
                    target_is_admin = await db.fetchval("SELECT EXISTS(SELECT 1 FROM admin_users WHERE telegram_id=$1) OR EXISTS(SELECT 1 FROM players WHERE telegram_id=$1 AND is_admin=TRUE)", target_id)
                    if not target_is_admin:
                        raise HTTPException(403,"Администраторский префикс доступен только администраторам")
                inserted=await db.fetchval("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING RETURNING item_id",target_id,item_id)
                details={"action":"grant","item_id":item_id,"item_type":item["item_type"]}
                await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'inventory_manage',$2,$3::jsonb)",admin_id,target_id,json.dumps(details))
                return {"success":True,"message":"Предмет «"+str(item["name"])+"» выдан." if inserted else "Этот предмет уже есть в инвентаре."}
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
    action = str(body.get("action", "ban")).strip().lower()
    reason = str(body.get("reason", "")).strip()[:500] or "Нарушение правил чата"
    if action not in {"ban", "unban"}:
        raise HTTPException(400, "Неизвестное действие")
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
        if action == "unban":
            await db.execute("UPDATE players SET is_banned=FALSE,ban_reason='',ban_until=NULL,warning_count=0 WHERE telegram_id=$1", target_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'player_ban',$2,$3::jsonb)", admin_id, target_id, json.dumps({"action":"unban"}))
            return {"success":True,"message":"Блокировка снята, счётчик предупреждений обнулён."}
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
        values=body.get("values",{})
        if not isinstance(values,dict) or "stars_rate" not in values:
            raise HTTPException(400,"Можно изменить только курс Telegram Stars")
        try: rate=int(values["stars_rate"])
        except (TypeError,ValueError): raise HTTPException(400,"Курс должен быть целым числом GOLD")
        if rate<1 or rate>10**12: raise HTTPException(400,"Курс должен быть от 1 до 1 000 000 000 000 GOLD за Star")
        async with pool.acquire() as db:
            await db.execute("""INSERT INTO runtime_settings(key,value) VALUES('stars_rate',$1)
                ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",str(rate))
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'settings_update',$2::jsonb)",admin_id,json.dumps({"stars_rate":rate}))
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


# knife_weight is stored in basis points: 100 = 1.00%; total knife chance is always below 2%.
CASE_DEFINITIONS = {
    "starter": {"name":"Nebula","legacy_name":"Первый шаг","art_key":"nebula","price":500,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "premium": {"name":"Anubis","legacy_name":"Премиум","art_key":"anubis","price":5000,"knife_weight":120,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "elite": {"name":"Golden","legacy_name":"Элитный","art_key":"golden","price":27000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "abyss": {"name":"Abyss","art_key":"abyss","price":90000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "frost": {"name":"Frost","art_key":"frost","price":3000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "phantom": {"name":"Phantom","art_key":"phantom","price":20000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "blaze": {"name":"Blaze","art_key":"blaze","price":11000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "blood": {"name":"Blood","art_key":"blood","price":15000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "blizzard": {"name":"Blizzard","art_key":"blizzard","price":8000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "relic": {"name":"Relic","art_key":"relic","price":225000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "apex": {"name":"Apex","art_key":"apex","price":300000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "ronin": {"name":"Ronin","art_key":"ronin","price":35000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "pharaoh": {"name":"Pharaoh","art_key":"pharaoh","price":115000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "cosmic": {"name":"Cosmic","art_key":"cosmic","price":250000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "carbon": {"name":"Carbon","art_key":"carbon","price":70000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "shadow": {"name":"Shadow","art_key":"shadow","price":45000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "leviathan": {"name":"Leviathan","art_key":"leviathan","price":900000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "cyber": {"name":"Cyber","art_key":"cyber","price":180000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "reactor": {"name":"Reactor","art_key":"reactor","price":145000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
    "venom": {"name":"Venom","art_key":"venom","price":55000,"knife_weight":180,"odds":{"Rare":5204,"Epic":2946,"Legendary":1473,"Arcane":196,"Nameless":1},"enabled":True},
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


# Each case has a hard ceiling for every possible item, including its top prize.
CASE_PRIZE_CAPS = {
    "starter": 1500, "frost": 5000, "premium": 8000, "blizzard": 12000,
    "blaze": 17000, "blood": 24000, "phantom": 32000, "elite": 45000,
    "ronin": 60000, "shadow": 80000, "venom": 100000, "carbon": 130000,
    "abyss": 170000, "pharaoh": 210000, "reactor": 240000, "cyber": 280000,
    "relic": 330000, "cosmic": 380000, "apex": 433944, "leviathan": 1864773,
}
GOLD_SKULL_ITEM_ID = 2328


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


async def sync_case_item_assignments_by_price(db, definitions, force=False):
    """Build 35-item regular pools plus exclusive high-value prizes.

    Regular pools use price bands tied to each case. Exclusive top-prize IDs
    are assigned to exactly one case and are never reused in regular pools.
    Catalogue prices, rarity metadata, player inventory and balances are read-only.
    """
    priced_cases = {}
    for case_id in sorted(
        CASE_DISPLAY_ORDER,
        key=lambda key: int((definitions.get(key) or {}).get("price", 0) or 0),
        reverse=True,
    ):
        definition = definitions.get(case_id) or {}
        price = int(definition.get("price", 0) or 0)
        if price > 0:
            priced_cases[case_id] = price
    if not priced_cases:
        return

    rows = await db.fetch(
        """SELECT id,rarity,rarity_id,item_type,image_url,price_gold
           FROM market_items
           WHERE enabled=TRUE
             AND item_type=ANY($1::text[])
             AND image_url<>''""",
        list(CASE_ITEM_TYPES)
    )
    candidates_by_type = {item_type: [] for item_type in CASE_ITEM_TYPES}
    pool_signature = []
    rarity_id_map = {
        1: "Common", 2: "Uncommon", 3: "Rare", 4: "Epic",
        5: "Legendary", 6: "Arcane", 7: "Nameless"
    }
    for row in rows:
        try:
            item_price = gold_to_int(row["price_gold"])
        except (TypeError, ValueError):
            continue
        if item_price <= 0:
            continue
        rarity_name = str(row["rarity"] or "").strip()
        rarity_folded = rarity_name.casefold()
        rarity = next(
            (value for value in ("Common", "Uncommon", "Rare", "Epic", "Legendary", "Arcane", "Nameless")
             if value.casefold() == rarity_folded),
            None
        )
        if not rarity:
            try:
                rarity = rarity_id_map.get(int(row["rarity_id"] or 0))
            except (TypeError, ValueError):
                rarity = None
        if not rarity:
            continue
        item_type = str(row["item_type"])
        item_id = int(row["id"])
        candidate = {"id": item_id, "price": item_price, "rarity": rarity, "item_type": item_type}
        candidates_by_type[item_type].append(candidate)
        # Current market price changes independently. It must not reshuffle a
        # case on every market tick; only catalogue membership/type/rarity matter.
        pool_signature.append((item_id, item_type, rarity, item_price))
    pool_signature.sort()

    # Reserve one best prize per case, plus Gold Skull and the next three
    # strongest prizes for Leviathan. Every prize stays below its case ceiling.
    all_candidates = [item for items in candidates_by_type.values() for item in items]
    exclusive_prizes = {"leviathan": [GOLD_SKULL_ITEM_ID]}
    reserved_prize_ids = {GOLD_SKULL_ITEM_ID}
    leviathan_top = sorted(
        (item for item in all_candidates
         if item["id"] != GOLD_SKULL_ITEM_ID
         and item["price"] < int(definitions["leviathan"]["price"])),
        key=lambda item: (-item["price"], item["id"])
    )[:3]
    exclusive_prizes["leviathan"].extend(item["id"] for item in leviathan_top)
    reserved_prize_ids.update(item["id"] for item in leviathan_top)

    for case_id, case_price in priced_cases.items():
        if case_id == "leviathan":
            continue
        cap = int(CASE_PRIZE_CAPS.get(case_id, case_price * 2))
        allowed_types = {"weapon_skin", "knife_skin"} if case_id == "starter" else set(CASE_ITEM_TYPES)
        choices = [
            item for item in all_candidates
            if item["id"] not in reserved_prize_ids
            and item["item_type"] in allowed_types
            and case_price < item["price"] <= cap
        ]
        if not choices:
            raise RuntimeError(
                f"No exclusive prize in allowed price range for {case_id}: open={case_price}, cap={cap}"
            )
        prize = max(choices, key=lambda item: (item["price"], -item["id"]))
        exclusive_prizes[case_id] = [prize["id"]]
        reserved_prize_ids.add(prize["id"])

    signature_payload = {
        "algorithm": "case-price-caps-exclusive-ladder-v6",
        "exclusive_prizes": exclusive_prizes,
        "prize_caps": CASE_PRIZE_CAPS,
        "cases": [
            (case_id, price, [
                int((definitions[case_id].get("odds") or CASE_DEFINITIONS["starter"]["odds"]).get(rarity, 0) or 0)
                for rarity in CASE_RARITIES
            ], int(definitions[case_id].get("knife_weight", 0) or 0))
            for case_id, price in priced_cases.items()
        ],
        "pool": pool_signature
    }
    signature = json.dumps(signature_payload, separators=(",", ":"), ensure_ascii=False)
    signature_row = await db.fetchrow(
        "SELECT value FROM runtime_settings WHERE key='case_item_balanced_assignment_signature_v6'"
    )
    if not force and signature_row and str(signature_row["value"]) == signature:
        return

    # Nebula is intentionally weapon-and-knife-only to respect its 1,500 GOLD cap.
    standard_required_counts = {
        "knife_skin": {"Arcane": 8},
        "glove_skin": {"Arcane": 5},
        "sticker": {"Rare": 1, "Epic": 1},
        "charm": {"Arcane": 1},
    }
    log.info(
        "Case selector candidates (positive-price catalogue): %s",
        {kind: len(candidates_by_type[kind]) for kind in CASE_ITEM_TYPES}
    )

    global_usage = {}
    assignment_rows = []
    successful_case_ids = []
    skipped = []

    for case_id, case_price in priced_cases.items():
        rng = random.Random(f"balanced-35:{case_id}:{case_price}:{signature}")
        selected = set()
        case_assignments = []
        failure = None

        case_min_price = max(100, min(10000, int(case_price * 0.02)))
        case_max_price = int(CASE_PRIZE_CAPS.get(case_id, case_price * 2))
        required_counts = (
            {"knife_skin": {"Arcane": 8}}
            if case_id == "starter"
            else standard_required_counts
        )

        def pick(item_type, rarity, *, min_price=case_min_price, max_price=case_max_price, weight=100):
            choices = [
                item for item in candidates_by_type[item_type]
                if item["id"] not in selected
                and item["rarity"] == rarity
                and item["id"] not in reserved_prize_ids
                and item["price"] >= min_price
                and (max_price is None or item["price"] <= max_price)
            ]
            if not choices:
                return False
            # Reuse an item in fewer cases first, then prefer stronger-valued
            # examples within the same rarity. Stable tie-break keeps results
            # reproducible until the catalogue itself changes.
            # Match the skin's individual market value to this case's
            # price tier. Higher-priced cases receive stronger examples of
            # each rarity; item rarity/drop weights remain unchanged.
            target_multipliers = {
                "weapon_skin": {"Rare": 0.65, "Epic": 1.25, "Legendary": 3.0, "Arcane": 6.0, "Nameless": 18.0},
                "knife_skin": {"Arcane": 5.0, "Nameless": 18.0},
                "glove_skin": {"Arcane": 3.5},
                "sticker": {"Rare": 0.6, "Epic": 1.4, "Legendary": 2.5, "Arcane": 5.0},
                "charm": {"Nameless": 18.0, "Arcane": 4.0},
            }
            target_price = max(100, int(case_price * target_multipliers.get(item_type, {}).get(rarity, 1.0)))
            choices.sort(key=lambda item: (
                global_usage.get(item["id"], 0),
                abs(math.log(max(1, item["price"]) / target_price)),
                item["id"]
            ))
            chosen = choices[0]
            selected.add(chosen["id"])
            case_assignments.append((case_id, chosen["id"], "price_match", weight))
            return True

        # No forced 10k–20k Legendary filler. The price floor rises with the
        # case price; the exclusive prize list is kept out of this regular pool.
        remaining_weapon_counts = (
            {"Rare": 8, "Epic": 3, "Legendary": 8, "Arcane": 8}
            if case_id == "starter"
            else {"Epic": 3, "Legendary": 8, "Arcane": 8}
        )
        if not failure:
            for rarity, count in remaining_weapon_counts.items():
                for _ in range(count):
                    if not pick("weapon_skin", rarity):
                        failure = f"not enough priced weapon skins for rarity {rarity}"
                        break
                if failure:
                    break

        if not failure:
            for item_type, rarity_counts in required_counts.items():
                for rarity, count in rarity_counts.items():
                    for _ in range(count):
                        if not pick(item_type, rarity):
                            failure = f"not enough priced {item_type} items for rarity {rarity}"
                            break
                    if failure:
                        break
                if failure:
                    break

        if failure:
            skipped.append((case_id, failure))
            continue
        if len(selected) != 35:
            skipped.append((case_id, f"selected {len(selected)} unique items instead of 35"))
            continue

        successful_case_ids.append(case_id)
        assignment_rows.extend(case_assignments)
        for _, item_id, _, _ in case_assignments:
            global_usage[item_id] = global_usage.get(item_id, 0) + 1

        counts = {
            kind: sum(
                1 for _, item_id, _, _ in case_assignments
                if any(item["id"] == item_id for item in candidates_by_type[kind])
            )
            for kind in CASE_ITEM_TYPES
        }
        prices = [item["price"] for kind in CASE_ITEM_TYPES for item in candidates_by_type[kind]
                  if item["id"] in selected]
        log.info(
            "Prepared %s balanced case: 35 unique items, %s–%s GOLD; type counts=%s",
            case_id, min(prices), max(prices), counts
        )

    # Add the exclusive prize ladder only after the regular 35-item pool is
    # built. Prize IDs are reserved globally, so no other case can contain them.
    for case_id in successful_case_ids:
        for item_id in exclusive_prizes.get(case_id, []):
            assignment_rows.append((case_id, item_id, "exclusive_top_prize", 1))

    async with db.transaction():
        if successful_case_ids:
            await db.execute(
                "DELETE FROM case_item_assignments WHERE case_id=ANY($1::text[])",
                successful_case_ids
            )
            await db.executemany(
                """INSERT INTO case_item_assignments(case_id,item_id,source,assignment_weight)
                   VALUES($1,$2,$3,$4)
                   ON CONFLICT(case_id,item_id) DO UPDATE SET
                     source=EXCLUDED.source,assignment_weight=EXCLUDED.assignment_weight""",
                assignment_rows
            )
        await db.execute(
            """INSERT INTO runtime_settings(key,value)
               VALUES('case_item_balanced_assignment_signature_v6',$1)
               ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value,updated_at=NOW()""",
            signature
        )

    for case_id, reason in skipped:
        log.warning("Keeping previous assignments for %s: %s", case_id, reason)
    log.info(
        "Balanced case assignment complete: %s cases updated, %s cases retained, %s items assigned; market item prices untouched",
        len(successful_case_ids), len(skipped), len(assignment_rows)
    )


@app.post("/api/cases")
async def cases_list(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    is_next_engine = str(body.get("engine", "")) == "next"
    async with pool.acquire() as db:
        definitions = await load_case_definitions(db)
        if is_next_engine:
            await sync_case_item_assignments_by_price(db, definitions)
            definitions = {key: definitions[key] for key in CASE_DISPLAY_ORDER if key in definitions}
        else:
            definitions = {key: definitions[key] for key in ("starter", "premium", "elite") if key in definitions}
        if is_next_engine:
            rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                    m.source_price_gold,m.item_type,m.image_url,m.price_gold,
                    m.game_model,m.skin_name,a.case_id AS case_id,COALESCE(a.assignment_weight,m.drop_weight) AS drop_weight
                FROM market_items m
                JOIN case_item_assignments a ON a.item_id=m.id
                WHERE m.enabled=TRUE AND a.case_id=ANY($1::text[])
                  AND m.item_type=ANY($2::text[]) AND m.image_url<>''
                ORDER BY a.case_id,m.id""",
                list(definitions.keys()), list(CASE_ITEM_TYPES))
        else:
            rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                    m.source_price_gold,m.item_type,m.image_url,m.price_gold,
                    m.game_model,m.skin_name,COALESCE(a.case_id,m.case_id) AS case_id,COALESCE(a.assignment_weight,m.drop_weight) AS drop_weight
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
                "rarity_id":int(r["rarity_id"] or 0),"rarity_color":r["rarity_color"],
                "rarity_background":r["rarity_background"],"source_price_gold":str(gold_to_int(r["source_price_gold"])),
                "type":r["item_type"],"image_url":r["image_url"],"price_gold":str(gold_to_int(r["price_gold"])),"drop_weight":int(r["drop_weight"] or 1)})
        rarity_aliases = {
            "rare": {"rare", "uncommon", "common", "редкий", "необычный", "обычный"},
            "epic": {"epic", "эпический", "эпическая", "эпическое"},
            "legendary": {"legendary", "легендарный", "легендарная", "легендарное"},
            "arcane": {"arcane", "тайный", "тайная", "тайное"},
            "nameless": {"nameless", "безымянный", "безымянная", "безымянное"},
        }
        for case_id, contents in case_contents.items():
            definition = definitions[case_id]
            knife_items = [item for item in contents if item["type"] == "knife_skin"]
            knife_weight = max(0, int(definition.get("knife_weight", 0)))
            knife_total_weight = sum(case_item_weight(item) for item in knife_items)
            for item in knife_items:
                item["drop_chance"] = round(
                    (knife_weight / 10000) * 100 * case_item_weight(item) / knife_total_weight, 6
                ) if knife_total_weight else 0

            odds = definition.get("odds") or CASE_DEFINITIONS["starter"]["odds"]
            if not definition.get("odds"):
                knife_weight = int(CASE_DEFINITIONS["starter"]["knife_weight"])
            rarity_pools = {}
            for rarity, weight in odds.items():
                aliases = rarity_aliases.get(str(rarity).casefold(), {str(rarity).casefold()})
                pool_items = [
                    item for item in contents
                    if item["type"] != "knife_skin"
                    and str(item.get("rarity", "")).casefold() in aliases
                ]
                if pool_items:
                    rarity_pools[str(rarity)] = (int(weight), pool_items)
            available_weight = sum(weight for weight, _ in rarity_pools.values())
            non_knife_probability = sum(int(value) for value in odds.values()) / 10000
            for weight, pool_items in rarity_pools.values():
                pool_weight = sum(case_item_weight(item) for item in pool_items)
                for item in pool_items:
                    item["drop_chance"] = round(
                        non_knife_probability * (weight / available_weight) * 100
                        * case_item_weight(item) / pool_weight, 6
                    ) if available_weight and pool_weight else 0
        recent = await db.fetch("""SELECT c.case_id,c.result_json,c.created_at
            FROM case_openings c
            WHERE c.telegram_id=$1
              AND COALESCE(c.result_json->'item'->>'name','') NOT IN
                ('Золотая корона','Джекпот','Аметистовая рамка','Золотая рамка','Ледяной ник','Рубиновый ник','Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд')
            ORDER BY c.id DESC LIMIT 8""",telegram_id)
    return {"cases":[{"id":key,"name":value["name"] if is_next_engine else value.get("legacy_name", value["name"]),"art_key":value["art_key"],
        "image_url":value.get("image_url") or "/static/next-engine/cases/"+value["art_key"]+".webp","enabled":bool(value.get("enabled",False)),
        "price_gold":str(value.get("price",0)),
        "odds":value.get("odds") or CASE_DEFINITIONS["starter"]["odds"],
        "knife_chance":int(value.get("knife_weight") or CASE_DEFINITIONS["starter"]["knife_weight"])/100,
        "items_count":len(case_contents[key]),
        "ready":bool(value.get("enabled",False) and len(case_contents[key])>0),
        "contents":case_contents[key]} for key,value in definitions.items()],
        "recent":[{"case_id":r["case_id"],"result":jsonb_object(r["result_json"]),"created_at":r["created_at"].isoformat()} for r in recent]}


@app.post("/api/live-drops")
async def live_drops(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        definitions = await load_case_definitions(db)
        rows = await db.fetch("""SELECT c.id,c.case_id,c.result_json,c.created_at,
                    p.player_id,
                    COALESCE(NULLIF(p.first_name,''),NULLIF(p.username,''),'Игрок') AS player_name,
                    COALESCE(p.username,'') AS player_username,
                    COALESCE(p.avatar,'') AS player_avatar
            FROM case_openings c
            JOIN players p ON p.telegram_id=c.telegram_id
            WHERE c.item_id IS NOT NULL
              AND COALESCE(c.result_json->'item'->>'name','') NOT IN
                ('Золотая корона','Джекпот','Аметистовая рамка','Золотая рамка','Ледяной ник','Рубиновый ник','Цвет ника · Лазурь','Префикс · Новичок','Эффект ника · Лёд')
            ORDER BY c.id DESC LIMIT 12""")
    return {"drops":[{"id":int(r["id"]),"case_id":r["case_id"],
        "case_name":(definitions.get(str(r["case_id"])) or {}).get("name",str(r["case_id"])),
        "case_image_url":(definitions.get(str(r["case_id"])) or {}).get("image_url") or "/static/next-engine/cases/"+str((definitions.get(str(r["case_id"])) or {}).get("art_key") or r["case_id"])+".webp",
        "case_price_gold":str((definitions.get(str(r["case_id"])) or {}).get("price",0)),
        "item":jsonb_object(r["result_json"]).get("item",{}),
        "player_id":int(r["player_id"] or 0),"player_name":r["player_name"],
        "player_username":r["player_username"],"player_avatar":r["player_avatar"],
        "created_at":r["created_at"].isoformat()} for r in rows]}

async def choose_case_reward(db, definition, case_id, is_next_engine=True):
    is_next_engine = bool(is_next_engine)
    if is_next_engine:
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                m.source_price_gold,m.price_gold,m.item_type,m.effect_value,m.image_url,
                m.auctionable,m.tradable,m.game_model,m.skin_name,COALESCE(a.assignment_weight,m.drop_weight) AS drop_weight
            FROM market_items m
            JOIN case_item_assignments a ON a.item_id=m.id
            WHERE m.enabled=TRUE AND a.case_id=$1
              AND m.item_type=ANY($2::text[]) AND m.image_url<>''
            ORDER BY CASE WHEN m.item_type='knife_skin' THEN 1 ELSE 0 END,m.id ASC""",case_id,list(CASE_ITEM_TYPES))
    else:
        rows = await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                m.source_price_gold,m.price_gold,m.item_type,m.effect_value,m.image_url,
                m.auctionable,m.tradable,m.game_model,m.skin_name,COALESCE(a.assignment_weight,m.drop_weight) AS drop_weight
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
            "rare": {
                "rare", "редкий", "редкая", "редкое",
                "common", "обычный", "обычная", "обычное",
                "uncommon", "необычный", "необычная", "необычное",
            },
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
    return reward


@app.post("/api/cases/prepare")
async def case_prepare(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    case_id = str(body.get("case_id", ""))
    async with pool.acquire() as db:
        async with db.transaction():
            definitions = await load_case_definitions(db)
            is_next_engine = str(body.get("engine", "")) == "next"
            if is_next_engine:
                await sync_case_item_assignments_by_price(db, definitions)
            definition = definitions.get(case_id)
            if not definition or not definition.get("enabled") or int(definition.get("price", 0)) <= 0:
                raise HTTPException(400, "Этот кейс пока не настроен владельцем.")
            if int(definition.get("knife_weight", 0)) < 0 or int(definition.get("knife_weight", 0)) >= 200:
                raise HTTPException(503, "Некорректный шанс выпадения ножей.")
            if sum(int(v) for v in definition.get("odds", {}).values()) + int(definition.get("knife_weight", 0)) != 10000:
                raise HTTPException(503, "Шансы кейса ещё не настроены на 100%.")
            player = await db.fetchrow("SELECT gold,is_vip FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Профиль не найден")
            price = int(definition["price"] * (0.5 if player["is_vip"] else 1))
            if gold_to_int(player["gold"]) < price:
                raise HTTPException(400, "Недостаточно GOLD для открытия кейса")
            reward = await choose_case_reward(db, definition, case_id, is_next_engine)
            reservation_id = secrets.token_urlsafe(32)
            await db.execute("""INSERT INTO case_open_reservations(reservation_id,telegram_id,case_id,item_id,expires_at)
                VALUES($1,$2,$3,$4,NOW() + INTERVAL '30 minutes')""", reservation_id, telegram_id, case_id, reward["id"])
            item = {"id":int(reward["id"]),"name":reward["name"],"skin_name":reward["skin_name"],
                "game_model":reward["game_model"],"description":reward["description"],"rarity":reward["rarity"],
                "rarity_id":int(reward["rarity_id"] or 0),"rarity_color":reward["rarity_color"],
                "rarity_background":reward["rarity_background"],"price_gold":str(gold_to_int(reward["price_gold"])),
                "source_price_gold":str(gold_to_int(reward["source_price_gold"])),"type":reward["item_type"],
                "effect_value":reward["effect_value"],"image_url":reward["image_url"],
                "auctionable":bool(reward["auctionable"]),"tradable":bool(reward["tradable"])}
            return {"reservationId":reservation_id,"item":item}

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
            if str(body.get("engine", "")) == "next":
                await sync_case_item_assignments_by_price(db, definitions)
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
            reservation_id = str(body.get("reservationId", ""))[:120]
            if reservation_id:
                reservation = await db.fetchrow("""SELECT telegram_id,case_id,item_id,expires_at > NOW() AS valid,consumed_at
                    FROM case_open_reservations WHERE reservation_id=$1 FOR UPDATE""", reservation_id)
                if not reservation or int(reservation["telegram_id"]) != int(telegram_id) or str(reservation["case_id"]) != case_id:
                    raise HTTPException(409, "Результат открытия устарел. Закрой и снова открой кейс.")
                if not reservation["valid"] or reservation["consumed_at"] is not None:
                    raise HTTPException(409, "Время подготовки результата истекло. Открой кейс заново.")
                reward = await db.fetchrow("""SELECT m.id,m.name,m.description,m.rarity,m.rarity_id,m.rarity_color,m.rarity_background,
                    m.source_price_gold,m.price_gold,m.item_type,m.effect_value,m.image_url,m.auctionable,m.tradable,m.game_model,m.skin_name
                    FROM market_items m WHERE m.id=$1 AND m.enabled=TRUE AND m.image_url<>''""", reservation["item_id"])
                if not reward:
                    raise HTTPException(409, "Подготовленный предмет больше недоступен. Открой кейс заново.")
                await db.execute("UPDATE case_open_reservations SET consumed_at=NOW() WHERE reservation_id=$1", reservation_id)
            else:
                reward = await choose_case_reward(db, definition, case_id, str(body.get("engine", "")) == "next")
            inserted = await db.fetchval("""INSERT INTO player_inventory(telegram_id,item_id)
                VALUES($1,$2) ON CONFLICT DO NOTHING RETURNING item_id""",telegram_id,reward["id"])
            duplicate = inserted is None
            # Duplicate items do not generate a GOLD compensation.
            refund = 0
            new_balance = balance - price
            await db.execute("UPDATE players SET gold='G'||$2::text WHERE telegram_id=$1",telegram_id,str(new_balance))
            case_name = definition["name"] if str(body.get("engine", "")) == "next" else definition.get("legacy_name", definition["name"])
            await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'case_open', $2,'G'||$3::text,$4,$5)""",
                telegram_id,str(-price),"G"+str(new_balance),"Открытие кейса: "+case_name,"case:"+request_id)
            result = {"success":True,"case_id":case_id,"case_name":case_name,
                "paid":str(price),"balance":"G"+str(new_balance),"duplicate":duplicate,
                "compensation":str(refund),"item":{"id":int(reward["id"]),"name":reward["name"],
                "skin_name":reward["skin_name"],"game_model":reward["game_model"],
                "description":reward["description"],"rarity":reward["rarity"],
                "rarity_id":int(reward["rarity_id"] or 0),"rarity_color":reward["rarity_color"],
                "rarity_background":reward["rarity_background"],
                "price_gold":str(gold_to_int(reward["price_gold"])),
                "source_price_gold":str(gold_to_int(reward["source_price_gold"])),
                "type":reward["item_type"],"effect_value":reward["effect_value"],"image_url":reward["image_url"],
                "auctionable":bool(reward["auctionable"]),"tradable":bool(reward["tradable"])}}
            await db.execute("""INSERT INTO case_openings(request_id,telegram_id,case_id,paid_gold,item_id,result_json)
                VALUES($1,$2,$3,$4,$5,$6::jsonb)""",request_id,telegram_id,case_id,price,reward["id"],json.dumps(result,ensure_ascii=False))
    return result

@app.post("/api/cases/sell")
async def case_sell(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    try:
        item_id = int(body.get("item_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный предмет")
    request_id = str(body.get("request_id", ""))[:100]
    if not item_id or not request_id:
        raise HTTPException(400, "Не хватает данных о продаже")
    async with pool.acquire() as db:
        async with db.transaction():
            opening = await db.fetchrow(
                """SELECT item_id,result_json FROM case_openings
                   WHERE request_id=$1 AND telegram_id=$2 FOR UPDATE""",
                request_id, telegram_id
            )
            if not opening or int(opening["item_id"] or 0) != item_id:
                raise HTTPException(404, "Награда этого открытия не найдена")
            result_data = jsonb_object(opening["result_json"])
            if result_data.get("duplicate"):
                raise HTTPException(409, "Повторный предмет уже компенсирован")
            item = await db.fetchrow(
                """SELECT m.name,m.price_gold FROM market_items m
                   JOIN player_inventory i ON i.item_id=m.id
                   WHERE i.telegram_id=$1 AND m.id=$2 FOR UPDATE OF i,m""",
                telegram_id, item_id
            )
            if not item:
                raise HTTPException(409, "Предмет уже забран, продан или отсутствует в инвентаре")
            locked = await db.fetchval(
                """SELECT EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1 AND status='active')
                   OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending'
                     AND (offered_item_id=$1 OR requested_item_id=$1))""",
                item_id
            )
            if locked:
                raise HTTPException(409, "Предмет участвует в обмене или аукционе")
            amount = gold_to_int(item["price_gold"])
            if amount <= 0:
                raise HTTPException(400, "У предмета не настроена цена")
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Профиль не найден")
            balance = gold_to_int(player["gold"]) + amount
            await db.execute("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2", telegram_id, item_id)
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G"+str(balance), telegram_id)
            await db.execute(
                """INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                   VALUES($1,'case_sell',$2,$3,$4,$5)""",
                telegram_id, str(amount), "G"+str(balance), "Продажа предмета из кейса: "+item["name"],
                "case:sell:"+request_id
            )
    return {"success": True, "amount": str(amount), "balance": str(balance)}


@app.post("/api/upgrade")
async def skin_upgrade(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    action = str(body.get("action", "options")).lower()
    def chance_for(source, target):
        # Upgrade odds must follow the actual current GOLD prices, not rarity labels.
        # 80% at equal value, then decrease proportionally as the target gets more expensive.
        source_price = max(1, gold_to_int(source["price_gold"]))
        target_price = max(source_price + 1, gold_to_int(target["price_gold"]))
        return max(10, min(8000, int(8000 * source_price / target_price)))
    async with pool.acquire() as db:
        if action == "options":
            try:
                source_id = int(body.get("source_id", 0))
            except (TypeError, ValueError):
                raise HTTPException(400, "Некорректный исходный предмет")
            source = await db.fetchrow("""SELECT m.id,m.name,m.rarity,m.item_type,m.price_gold FROM market_items m
                JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2
                AND m.item_type IN ('weapon_skin','knife_skin')""", telegram_id, source_id)
            if not source:
                raise HTTPException(404, "Этот скин не найден в твоём инвентаре")
            targets = await db.fetch("""SELECT DISTINCT ON (
                    m.item_type,
                    lower(trim(COALESCE(NULLIF(m.game_model,''), m.name))),
                    lower(trim(COALESCE(NULLIF(m.skin_name,''), m.name)))
                ) m.id,m.name,m.rarity,m.item_type,m.image_url,m.price_gold
                FROM market_items m WHERE m.enabled=TRUE AND m.item_type IN ('weapon_skin','knife_skin')
                AND m.image_url<>'' AND m.id<>$1
                AND NOT EXISTS(SELECT 1 FROM player_inventory i WHERE i.telegram_id=$2 AND i.item_id=m.id)
                AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
                AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
                ORDER BY
                    m.item_type,
                    lower(trim(COALESCE(NULLIF(m.game_model,''), m.name))),
                    lower(trim(COALESCE(NULLIF(m.skin_name,''), m.name))),
                    m.id DESC""", source_id, telegram_id)
            # Only equal or more expensive targets are allowed. DISTINCT ON
            # collapses duplicate catalog rows for the same model/skin pair.
            source_price = gold_to_int(source["price_gold"])
            result = []
            seen_targets = set()
            for target in targets:
                target_price = gold_to_int(target["price_gold"])
                if target_price < source_price:
                    continue
                identity = (str(target["item_type"]).lower(),
                            str(target["game_model"] or "").strip().lower() if "game_model" in target else "",
                            str(target["name"]).strip().lower())
                if identity in seen_targets:
                    continue
                seen_targets.add(identity)
                chance = chance_for(source, target)
                result.append({"id": int(target["id"]), "name": target["name"], "rarity": target["rarity"],
                    "type": target["item_type"], "image_url": target["image_url"], "price_gold": str(gold_to_int(target["price_gold"])),
                    "chance_percent": round(chance / 100, 2)})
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
            source = await db.fetchrow("""SELECT m.id,m.name,m.rarity,m.item_type,m.price_gold FROM market_items m
                JOIN player_inventory i ON i.item_id=m.id WHERE i.telegram_id=$1 AND m.id=$2
                AND m.item_type IN ('weapon_skin','knife_skin') FOR UPDATE OF i""", telegram_id, source_id)
            if not source:
                raise HTTPException(404, "Исходный скин уже отсутствует в инвентаре")
            target = await db.fetchrow("""SELECT id,name,rarity,item_type,image_url,price_gold FROM market_items m
                WHERE id=$1 AND enabled=TRUE AND item_type IN ('weapon_skin','knife_skin') AND image_url<>''
                AND NOT EXISTS(SELECT 1 FROM auction_listings a WHERE a.item_id=m.id AND a.status='active')
                AND NOT EXISTS(SELECT 1 FROM trade_offers t WHERE t.status='pending' AND (t.offered_item_id=m.id OR t.requested_item_id=m.id))
                FOR UPDATE""", target_id)
            if not target:
                raise HTTPException(404, "Целевой скин больше недоступен")
            if gold_to_int(target["price_gold"]) < gold_to_int(source["price_gold"]):
                raise HTTPException(400, "Целевой скин должен быть не дешевле исходного")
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
            FROM market_items m WHERE m.enabled=TRUE AND m.case_id='' AND m.item_type IN ('weapon_skin','knife_skin','glove_skin','charm','sticker') ORDER BY m.id DESC""", telegram_id)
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
                  AND COALESCE(case_id,'')='' AND item_type IN ('weapon_skin','knife_skin','glove_skin','charm','sticker')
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
        rows=await db.fetch("""SELECT m.id,m.name,m.description,m.rarity,m.item_type,m.effect_value,m.image_url,m.price_gold,m.auctionable,m.tradable,m.game_model,m.skin_name,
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
            "type":kind,"effect_value":r["effect_value"],"image_url":r["image_url"],"price_gold":str(gold_to_int(r["price_gold"])),"auctionable":bool(r["auctionable"]),"tradable":bool(r["tradable"]),"auction_available":bool(r["auction_available"]),"trade_available":bool(r["trade_available"]),"equipped":equipped,
            "acquired_at":r["acquired_at"].isoformat()})
    return {"items":items,"active":active}


@app.post("/api/inventory/sell")
async def inventory_sell(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    try:
        item_id = int(body.get("item_id", 0))
    except (TypeError, ValueError):
        raise HTTPException(400, "Некорректный предмет")
    if item_id <= 0:
        raise HTTPException(400, "Некорректный предмет")

    reference_id = "inventory:sell:" + str(telegram_id) + ":" + str(item_id) + ":" + secrets.token_hex(8)
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow(
                "SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id
            )
            if not player:
                raise HTTPException(404, "Профиль не найден")
            item = await db.fetchrow("""SELECT m.id,m.name,m.item_type,m.effect_value,m.image_url,m.price_gold
                FROM player_inventory i JOIN market_items m ON m.id=i.item_id
                WHERE i.telegram_id=$1 AND i.item_id=$2
                FOR UPDATE OF i,m""", telegram_id, item_id)
            if not item:
                raise HTTPException(404, "Предмет уже отсутствует в инвентаре")
            if item["name"] in {"Префикс · Разработчик", "Префикс · Администратор"}:
                raise HTTPException(403, "Ролевой префикс нельзя продать")
            locked = await db.fetchval("""SELECT
                EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1 AND status='active')
                OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending'
                    AND (offered_item_id=$1 OR requested_item_id=$1))""", item_id)
            if locked:
                raise HTTPException(409, "Предмет участвует в активной сделке и пока не может быть продан")
            price = gold_to_int(item["price_gold"])
            if price <= 0:
                raise HTTPException(400, "У этого предмета не настроена цена продажи")
            balance = gold_to_int(player["gold"])
            new_balance = balance + price
            deleted = await db.fetchrow(
                "DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2 RETURNING item_id",
                telegram_id, item_id
            )
            if not deleted:
                raise HTTPException(409, "Предмет уже был продан или перемещён")
            kind = item["item_type"]
            await db.execute("DELETE FROM player_equipped_case_items WHERE telegram_id=$1 AND item_id=$2", telegram_id, item_id)
            if kind == "prefix":
                await db.execute("UPDATE players SET profile_prefix_item_id=NULL WHERE telegram_id=$1 AND profile_prefix_item_id=$2", telegram_id, item_id)
            elif kind == "decoration":
                await db.execute("UPDATE players SET profile_decoration_item_id=NULL WHERE telegram_id=$1 AND profile_decoration_item_id=$2", telegram_id, item_id)
            elif kind == "avatar":
                await db.execute("UPDATE players SET avatar='' WHERE telegram_id=$1 AND avatar=$2", telegram_id, item["image_url"] or "")
            elif kind == "frame":
                await db.execute("UPDATE players SET profile_frame='' WHERE telegram_id=$1 AND profile_frame=$2", telegram_id, item["effect_value"] or "")
            elif kind == "nickname_font":
                await db.execute("UPDATE players SET profile_nickname_font='default' WHERE telegram_id=$1 AND profile_nickname_font=$2", telegram_id, item["effect_value"] or "")
            elif kind == "nickname_color":
                await db.execute("""UPDATE players SET
                    nickname_color=CASE WHEN nickname_color=$2 THEN '' ELSE nickname_color END,
                    profile_nickname_effect=CASE WHEN profile_nickname_effect=$3 THEN '' ELSE profile_nickname_effect END
                    WHERE telegram_id=$1""", telegram_id, item["effect_value"] or "", item["effect_value"] or "")
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G" + str(new_balance), telegram_id)
            await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES($1,'market',$2,$3,$4,$5)""", telegram_id, str(price), "G" + str(new_balance),
                "Продажа: " + str(item["name"]), reference_id)

    return {"success": True, "balance": "G" + str(new_balance), "sold": str(price),
            "message": "Предмет продан за " + format(price, ",").replace(",", " ") + " GOLD"}


@app.post("/api/player-market")
async def player_market_api(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, tid = await authenticated_user(request)
    action = str(body.get("action", "list")).lower()
    async with pool.acquire() as db:
        if action == "create":
            try:
                item_id = int(body.get("item_id", 0))
                price = int(str(body.get("price_gold", "")).strip())
            except (TypeError, ValueError):
                raise HTTPException(400, "Укажи целую цену в GOLD")
            if item_id <= 0 or price < 1 or price > 1_000_000_000_000_000:
                raise HTTPException(400, "Цена должна быть от 1 до 1 000 000 000 000 000 GOLD")
            async with db.transaction():
                item = await db.fetchrow("""SELECT m.id,m.name,m.item_type,m.effect_value
                    FROM player_inventory i JOIN market_items m ON m.id=i.item_id
                    WHERE i.telegram_id=$1 AND i.item_id=$2 FOR UPDATE OF i,m""", tid, item_id)
                if not item:
                    raise HTTPException(404, "Предмет не найден в твоём инвентаре")
                if item["name"] in {"Префикс · Разработчик", "Префикс · Администратор"} or item["effect_value"] in {"[DEVELOPER]", "[ADMIN]"}:
                    raise HTTPException(403, "Служебный префикс нельзя выставить на рынок")
                locked = await db.fetchval("""SELECT
                    EXISTS(SELECT 1 FROM player_market_listings WHERE item_id=$1 AND status='active')
                    OR EXISTS(SELECT 1 FROM auction_listings WHERE item_id=$1 AND status='active')
                    OR EXISTS(SELECT 1 FROM trade_offers WHERE status='pending' AND (offered_item_id=$1 OR requested_item_id=$1))""", item_id)
                if locked:
                    raise HTTPException(409, "Предмет уже участвует в другой сделке")
                removed = await db.fetchrow("DELETE FROM player_inventory WHERE telegram_id=$1 AND item_id=$2 RETURNING item_id", tid, item_id)
                if not removed:
                    raise HTTPException(409, "Предмет уже перемещён")
                await db.execute("DELETE FROM player_equipped_case_items WHERE telegram_id=$1 AND item_id=$2", tid, item_id)
                if item["item_type"] == "prefix":
                    await db.execute("UPDATE players SET profile_prefix_item_id=NULL WHERE telegram_id=$1 AND profile_prefix_item_id=$2", tid, item_id)
                elif item["item_type"] == "decoration":
                    await db.execute("UPDATE players SET profile_decoration_item_id=NULL WHERE telegram_id=$1 AND profile_decoration_item_id=$2", tid, item_id)
                await db.execute("INSERT INTO player_market_listings(seller_id,item_id,price_gold) VALUES($1,$2,$3)", tid, str(price))
        elif action == "buy":
            try:
                listing_id = int(body.get("listing_id", 0))
            except (TypeError, ValueError):
                raise HTTPException(400, "Некорректное объявление")
            async with db.transaction():
                listing = await db.fetchrow("""SELECT l.*,m.name FROM player_market_listings l
                    JOIN market_items m ON m.id=l.item_id
                    WHERE l.id=$1 AND l.status='active' FOR UPDATE OF l""", listing_id)
                if not listing:
                    raise HTTPException(404, "Объявление уже недоступно")
                if int(listing["seller_id"]) == int(tid):
                    raise HTTPException(400, "Нельзя купить собственный предмет")
                if await db.fetchval("SELECT EXISTS(SELECT 1 FROM player_inventory WHERE telegram_id=$1 AND item_id=$2)", tid, listing["item_id"]):
                    raise HTTPException(409, "Этот предмет уже есть у тебя")
                participants = await db.fetch("SELECT telegram_id,gold FROM players WHERE telegram_id=ANY($1::bigint[]) ORDER BY telegram_id FOR UPDATE",
                    sorted([int(tid), int(listing["seller_id"])]))
                people = {int(p["telegram_id"]): p for p in participants}
                buyer, seller = people.get(int(tid)), people.get(int(listing["seller_id"]))
                if not buyer or not seller:
                    raise HTTPException(404, "Профиль покупателя или продавца не найден")
                price = gold_to_int(listing["price_gold"])
                buyer_balance = gold_to_int(buyer["gold"])
                if buyer_balance < price:
                    raise HTTPException(400, "Недостаточно GOLD")
                seller_balance = gold_to_int(seller["gold"]) + price
                await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G"+str(buyer_balance-price), tid)
                await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G"+str(seller_balance), listing["seller_id"])
                moved = await db.fetchrow("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING RETURNING item_id", tid, listing["item_id"])
                if not moved:
                    raise HTTPException(409, "Не удалось передать предмет покупателю")
                await db.execute("UPDATE player_market_listings SET status='sold',sold_at=NOW() WHERE id=$1 AND status='active'", listing_id)
                await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES($1,'market',$2,$3,$4,$5)""", tid, str(-price), "G"+str(buyer_balance-price),
                    "Покупка у игрока: "+str(listing["name"]), "player-market:buyer:"+str(listing_id))
                await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES($1,'market',$2,$3,$4,$5)""", listing["seller_id"], str(price), "G"+str(seller_balance),
                    "Продажа игроку: "+str(listing["name"]), "player-market:seller:"+str(listing_id))
            return {"success": True, "balance": "G"+str(buyer_balance-price), "message": "Предмет куплен у игрока"}
        elif action == "cancel":
            try:
                listing_id = int(body.get("listing_id", 0))
            except (TypeError, ValueError):
                raise HTTPException(400, "Некорректное объявление")
            async with db.transaction():
                listing = await db.fetchrow("SELECT * FROM player_market_listings WHERE id=$1 AND seller_id=$2 AND status='active' FOR UPDATE", listing_id, tid)
                if not listing:
                    raise HTTPException(404, "Активное объявление не найдено")
                await db.execute("INSERT INTO player_inventory(telegram_id,item_id) VALUES($1,$2) ON CONFLICT DO NOTHING", tid, listing["item_id"])
                await db.execute("UPDATE player_market_listings SET status='cancelled' WHERE id=$1", listing_id)
        elif action != "list":
            raise HTTPException(400, "Неизвестное действие")
        rows = await db.fetch("""SELECT l.id,l.item_id,l.seller_id,l.price_gold,l.created_at,
                m.name,m.rarity,m.item_type,m.image_url,p.player_id AS seller_player_id,p.first_name AS seller_name
            FROM player_market_listings l JOIN market_items m ON m.id=l.item_id
            JOIN players p ON p.telegram_id=l.seller_id
            WHERE l.status='active' ORDER BY l.created_at DESC LIMIT 100""")
        own = await db.fetch("""SELECT l.id,l.item_id,l.price_gold,l.created_at,m.name,m.rarity,m.image_url
            FROM player_market_listings l JOIN market_items m ON m.id=l.item_id
            WHERE l.status='active' AND l.seller_id=$1 ORDER BY l.created_at DESC""", tid)
    def listing_json(r, mine=False):
        return {"id":int(r["id"]),"item_id":int(r["item_id"]),"name":r["name"],"rarity":r["rarity"],
            "type":"player_listing" if mine else r["item_type"],"image_url":r["image_url"],
            "price_gold":str(gold_to_int(r["price_gold"])),"seller_id":int(tid) if mine else int(r["seller_player_id"]),
            "seller_name":"Ты" if mine else (r["seller_name"] or "Игрок"),"created_at":r["created_at"].isoformat()}
    return {"listings":[listing_json(r) for r in rows],"own_listings":[listing_json(r,True) for r in own]}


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
            FROM market_items WHERE item_type IN ('weapon_skin','knife_skin','glove_skin','charm','sticker') ORDER BY id DESC""")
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
    if not data:
        await pool.execute("UPDATE players SET avatar='' WHERE telegram_id=$1",tid)
        return {"success":True,"avatar":""}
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
    body,telegram_id=await authenticated_user(request)
    category=str(body.get("category","all"))
    date_from=str(body.get("date_from",""))[:10] or None
    date_to=str(body.get("date_to",""))[:10] or None
    async with pool.acquire() as db:
        tx=await db.fetch("""SELECT kind AS category,amount::numeric AS amount,description,created_at
            FROM transactions WHERE telegram_id=$1 AND kind NOT IN ('game','case_open')
            AND ($2='all'
                OR ($2='purchases' AND kind IN ('market','purchase')
                    AND (description ILIKE 'Покупка:%' OR description ILIKE 'Покупка у игрока:%'))
                OR ($2='spending' AND amount::numeric<0)
                OR ($2='credits' AND amount::numeric>0)
                OR ($2='trades' AND kind='trade')
                OR ($2='auction' AND kind='auction'))
            AND ($3::date IS NULL OR created_at >= $3::date)
            AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            ORDER BY created_at DESC LIMIT 100""",telegram_id,category,date_from,date_to)
        case_rows=await db.fetch("""SELECT 'case_open' AS category,-paid_gold::numeric AS amount,
            'Открытие кейса: '||case_id||COALESCE(' · '||(result_json->'item'->>'name'),'') AS description,created_at
            FROM case_openings WHERE telegram_id=$1 AND ($2='all' OR $2='spending')
            AND ($3::date IS NULL OR created_at >= $3::date)
            AND ($4::date IS NULL OR created_at < ($4::date + INTERVAL '1 day'))
            ORDER BY created_at DESC LIMIT 100""",telegram_id,category,date_from,date_to)
    items=[{"category":r["category"],"amount":int(r["amount"]),"description":r["description"],"created_at":r["created_at"].isoformat()} for r in list(tx)+list(case_rows)]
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
                          AND regexp_replace(price_gold,'[^0-9]','','g') ~ '^[1-9][0-9]*$'
                          AND next_price_change_at<=NOW()
                        ORDER BY next_price_change_at
                        FOR UPDATE SKIP LOCKED LIMIT 200""",
                        ["weapon_skin","knife_skin","glove_skin","charm","sticker"])
                    for item in due:
                        old_price = max(1, int(re.sub(r"[^0-9]", "", str(item["price_gold"]))))
                        base_price = max(1, int(re.sub(r"[^0-9]", "", str(item["base_price_gold"] or "0")) or old_price))
                        minimum = max(1, int(re.sub(r"[^0-9]", "", str(item["price_min_gold"] or "0")) or max(1, base_price // 2)))
                        maximum = max(minimum, int(re.sub(r"[^0-9]", "", str(item["price_max_gold"] or "0")) or base_price * 5 // 2))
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
            await db.execute("INSERT INTO global_chat_messages(telegram_id,message) VALUES($1,$2)",tid,message)
            return {"sent":True}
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
