import os
import json
import hmac
import hashlib
import logging
import secrets
import asyncio
import sqlite3
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from contextlib import asynccontextmanager

import asyncpg
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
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


def postgres_dsn_and_ssl(raw_url):
    if not raw_url:
        raise RuntimeError("DATABASE_URL is not configured. Add the Neon PostgreSQL connection string in Render Environment.")
    parsed = urlsplit(raw_url.replace("postgres://", "postgresql://", 1))
    params = dict(parse_qsl(parsed.query, keep_blank_values=True))
    sslmode = params.pop("sslmode", "require")
    params.pop("channel_binding", None)
    clean_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(params), parsed.fragment))
    return clean_url, ("require" if sslmode in ("require", "verify-ca", "verify-full") else None)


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
        await db.execute("UPDATE players SET gold='G' || gold WHERE gold ~ '^[0-9]+
    await migrate_legacy_sqlite()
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


async def authenticated_user(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Некорректный запрос")
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    if not user:
        raise HTTPException(401, "Не удалось подтвердить Telegram-профиль")
    telegram_id = int(user["id"])
    if pool and (not ADMIN_TELEGRAM_ID or str(telegram_id) != ADMIN_TELEGRAM_ID):
        banned = await pool.fetchval("SELECT COALESCE((SELECT is_banned FROM players WHERE telegram_id=$1), FALSE)", telegram_id)
        if banned:
            raise HTTPException(403, "Доступ к аккаунту ограничен администрацией")
    return body, telegram_id


async def require_admin(request: Request):
    if not ADMIN_TELEGRAM_ID or not ADMIN_TELEGRAM_ID.isdigit():
        raise HTTPException(503, "Администратор не настроен: добавьте ADMIN_TELEGRAM_ID в Render Environment")
    body, telegram_id = await authenticated_user(request)
    if str(telegram_id) != ADMIN_TELEGRAM_ID:
        raise HTTPException(403, "Недостаточно прав")
    return body, telegram_id


async def runtime_setting(key: str, default: str):
    if not pool:
        return default
    value = await pool.fetchval("SELECT value FROM runtime_settings WHERE key=$1", key)
    return default if value is None else str(value)


@dp.message(CommandStart())
async def start_handler(message: Message):
    if not WEBAPP_URL:
        await message.answer("🎰 <b>TOKYONIX CASINO</b>\n\nMini App пока настраивается. Владелец должен добавить WEBAPP_URL в переменные окружения.")
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🎰 Открыть TOKYONIX", web_app=WebAppInfo(url=WEBAPP_URL))]])
    await message.answer("🎰 <b>Добро пожаловать в TOKYONIX CASINO!</b>\n\nТвоя игровая площадка уже ждёт тебя. Нажми кнопку ниже, чтобы открыть казино.", reply_markup=keyboard)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    task = asyncio.create_task(dp.start_polling(bot)) if bot else None
    if not bot:
        log.warning("BOT_TOKEN is not set; bot polling is disabled.")
    try:
        yield
    finally:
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


app = FastAPI(title="TOKYONIX CASINO", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/", response_class=HTMLResponse)
async def home():
    with open("static/index.html", "r", encoding="utf-8") as f:
        return f.read()


@app.get("/health")
async def health():
    return {"status": "ok", "app": "TOKYONIX CASINO", "database": "postgresql" if pool else "disconnected"}


@app.post("/api/login")
async def login(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    async with pool.acquire() as db:
        await db.execute("""INSERT INTO players (telegram_id, username, first_name)
            VALUES ($1,$2,$3) ON CONFLICT (telegram_id) DO UPDATE
            SET username=EXCLUDED.username, first_name=EXCLUDED.first_name, last_seen=NOW()""",
            telegram_id, user.get("username"), user.get("first_name") or "Игрок")
        row = await db.fetchrow("SELECT telegram_id, username, first_name, gold, xp, level FROM players WHERE telegram_id=$1", telegram_id)
    return {"player": {"id": row["telegram_id"], "username": row["username"], "first_name": row["first_name"], "gold": str(gold_to_int(row["gold"])), "xp": row["xp"], "level": row["level"]}, "is_admin": bool(ADMIN_TELEGRAM_ID and str(telegram_id) == ADMIN_TELEGRAM_ID)}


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
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            current_balance = gold_to_int(player["gold"])
            if current_balance < bet:
                raise HTTPException(400, "Недостаточно GOLD для этой ставки")
            symbols = secrets.SystemRandom().choices(SYMBOLS, weights=WEIGHTS, k=3)
            multiplier = MULTIPLIERS[symbols[0]] if symbols[0] == symbols[1] == symbols[2] else 0
            payout = bet * multiplier
            net = payout - bet
            balance = current_balance + net
            await db.execute("UPDATE players SET gold=$1, xp=xp+1, level=((xp+1)/100)+1 WHERE telegram_id=$2", "G" + str(balance), telegram_id)
            await db.execute("""INSERT INTO slot_games
                (request_id, telegram_id, bet, symbols, multiplier, payout, net, balance_after)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8)""",
                request_id, telegram_id, str(bet), json.dumps(symbols, ensure_ascii=False),
                str(multiplier), str(payout), str(net), "G" + str(balance))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'game',$2,$3,$4,$5) ON CONFLICT (reference_id) DO NOTHING""",
                telegram_id,str(net),"G"+str(balance),"Слоты · ставка "+str(bet),"slot:"+request_id)
    return {"bet": bet, "symbols": symbols, "multiplier": multiplier, "payout": payout, "net": net, "balance": str(balance), "duplicate": False}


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
    game_setting_key = {"roulette":"game_roulette_enabled","blackjack":"game_blackjack_enabled","dice":"game_dice_enabled","coin":"game_coin_enabled"}.get(game, "")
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
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            current_balance = gold_to_int(player["gold"])
            if current_balance < bet:
                raise HTTPException(400, "Недостаточно GOLD для этой ставки")
            result, multiplier = resolve_game(game, choice)
            payout = int(bet * multiplier)
            net = payout - bet
            balance = current_balance + net
            await db.execute("UPDATE players SET gold=$1, xp=xp+1, level=((xp+1)/100)+1 WHERE telegram_id=$2", "G" + str(balance), telegram_id)
            await db.execute("""INSERT INTO casino_games
                (request_id, telegram_id, game, bet, choice, result_json, payout, net, balance_after)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
                request_id, telegram_id, game, str(bet), choice, json.dumps(result, ensure_ascii=False),
                str(payout), str(net), "G" + str(balance))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'game',$2,$3,$4,$5) ON CONFLICT (reference_id) DO NOTHING""",
                telegram_id,str(net),"G"+str(balance),game+" · ставка "+str(bet),"game:"+request_id)
    return {"game": game, "bet": bet, "choice": choice, "result": result, "payout": payout, "net": net, "balance": str(balance), "duplicate": False}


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
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            today = await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
            existing = await db.fetchrow("SELECT amount FROM daily_claims WHERE telegram_id=$1 AND claim_date=$2", telegram_id, today)
            if existing:
                return {"claimed": False, "amount": gold_to_int(existing["amount"]), "balance": str(gold_to_int(player["gold"])), "message": "Ежедневная награда уже получена сегодня"}
            amount = int(await runtime_setting("daily_reward", str(DAILY_REWARD)))
            balance = gold_to_int(player["gold"]) + amount
            await db.execute("UPDATE players SET gold=$1, xp=xp+5, level=((xp+5)/100)+1 WHERE telegram_id=$2", "G"+str(balance), telegram_id)
            await db.execute("INSERT INTO daily_claims (telegram_id,claim_date,amount) VALUES ($1,$2,$3)", telegram_id, today, str(amount))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'daily',$2,$3,'Ежедневная награда',$4)""",
                telegram_id,str(amount),"G"+str(balance),"daily:"+str(telegram_id)+":"+str(today))
    return {"claimed": True, "amount": amount, "balance": str(balance), "message": "Ежедневная награда начислена"}

@app.post("/api/profile/stats")
async def profile_stats(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        player = await db.fetchrow("SELECT telegram_id,username,first_name,gold,xp,level,created_at FROM players WHERE telegram_id=$1", telegram_id)
        if not player:
            raise HTTPException(404, "Профиль не найден")
        slot = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(net::numeric),0) AS net FROM slot_games WHERE telegram_id=$1", telegram_id)
        other = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(net::numeric),0) AS net FROM casino_games WHERE telegram_id=$1", telegram_id)
        wins = await db.fetchval("SELECT COUNT(*) FROM (SELECT net FROM slot_games WHERE telegram_id=$1 UNION ALL SELECT net FROM casino_games WHERE telegram_id=$1) g WHERE net::numeric > 0", telegram_id)
    return {"player":{"id":player["telegram_id"],"username":player["username"],"first_name":player["first_name"],"gold":str(gold_to_int(player["gold"])),"xp":player["xp"],"level":player["level"],"created_at":player["created_at"].isoformat()},"stats":{"games":int(slot["games"])+int(other["games"]),"wins":int(wins),"wagered":str(int(slot["wagered"])+int(other["wagered"])),"net":str(int(slot["net"])+int(other["net"]))}}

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
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        rows = await db.fetch("SELECT telegram_id,username,first_name,gold,level FROM players ORDER BY substring(gold from 2)::numeric DESC LIMIT 20")
        place = await db.fetchval("SELECT COUNT(*)+1 FROM players WHERE substring(gold from 2)::numeric > (SELECT substring(gold from 2)::numeric FROM players WHERE telegram_id=$1)", telegram_id)
    return {"players":[{"id":r["telegram_id"],"username":r["username"],"first_name":r["first_name"],"gold":str(gold_to_int(r["gold"])),"level":r["level"]} for r in rows],"place":int(place)}



@app.post("/api/progress")
async def progress_status(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        player = await db.fetchrow("SELECT gold, xp, level FROM players WHERE telegram_id=$1", telegram_id)
        if not player:
            raise HTTPException(404, "Профиль не найден")
        slot = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COUNT(*) FILTER (WHERE net::numeric > 0) AS wins FROM slot_games WHERE telegram_id=$1", telegram_id)
        games = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COUNT(*) FILTER (WHERE net::numeric > 0) AS wins FROM casino_games WHERE telegram_id=$1", telegram_id)
        total_games = int(slot["games"]) + int(games["games"])
        total_wins = int(slot["wins"]) + int(games["wins"])
        total_wagered = int(slot["wagered"]) + int(games["wagered"])
        today = await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
        daily_played = await db.fetchval("""SELECT
            (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < ($2::date + INTERVAL '1 day')) +
            (SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < ($2::date + INTERVAL '1 day'))""", telegram_id, today)
        daily_wins = await db.fetchval("""SELECT
            (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND net::numeric > 0 AND created_at >= $2::date AND created_at < ($2::date + INTERVAL '1 day')) +
            (SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND net::numeric > 0 AND created_at >= $2::date AND created_at < ($2::date + INTERVAL '1 day'))""", telegram_id, today)
        daily_wagered = await db.fetchval("""SELECT
            (SELECT COALESCE(SUM(bet::numeric),0) FROM slot_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < ($2::date + INTERVAL '1 day')) +
            (SELECT COALESCE(SUM(bet::numeric),0) FROM casino_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < ($2::date + INTERVAL '1 day'))""", telegram_id, today)
        daily_reward_claimed = await db.fetchval("SELECT EXISTS(SELECT 1 FROM daily_claims WHERE telegram_id=$1 AND claim_date=$2)", telegram_id, today)
        achievement_claims = await db.fetch("SELECT reward_key FROM progress_claims WHERE telegram_id=$1 AND claim_date=DATE '2000-01-01'", telegram_id)
        task_claims = await db.fetch("SELECT reward_key FROM progress_claims WHERE telegram_id=$1 AND claim_date=$2", telegram_id, today)
    claimed_achievements = {r["reward_key"] for r in achievement_claims}
    claimed_tasks = {r["reward_key"] for r in task_claims}
    achievement_defs = [
        ("first_game", "Первый шаг", "Сыграй первую игру", total_games, 1, 100),
        ("games_10", "Игрок", "Сыграй 10 игр", total_games, 10, 300),
        ("wins_5", "Везунчик", "Одержи 5 побед", total_wins, 5, 500),
        ("wagered_10000", "Большая игра", "Поставь суммарно 10 000 GOLD", total_wagered, 10000, 700),
        ("level_5", "Опытный игрок", "Достигни 5 уровня", int(player["level"]), 5, 1000),
    ]
    achievements = [{"id":k,"title":t,"description":d,"progress":min(v,target),"target":target,"reward":reward,"completed":v>=target,"claimed":k in claimed_achievements} for k,t,d,v,target,reward in achievement_defs]
    task_defs = [
        ("play_3", "Сыграй 3 раза", "Сделай три ставки в любых играх", int(daily_played), 3, 150),
        ("win_1", "Одержи победу", "Получи хотя бы один выигрыш", int(daily_wins), 1, 200),
        ("wager_1000", "Активный игрок", "Поставь 1 000 GOLD за день", int(daily_wagered), 1000, 250),
        ("daily_reward", "Забери подарок", "Получи ежедневную награду", 1 if daily_reward_claimed else 0, 1, 100),
    ]
    tasks = [{"id":k,"title":t,"description":d,"progress":min(v,target),"target":target,"reward":reward,"completed":v>=target,"claimed":k in claimed_tasks} for k,t,d,v,target,reward in task_defs]
    return {"achievements":achievements,"tasks":tasks,"date":str(today)}


@app.post("/api/progress/claim")
async def claim_progress_reward(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    reward_key = str(body.get("id", ""))
    achievement_rewards = {"first_game":100,"games_10":300,"wins_5":500,"wagered_10000":700,"level_5":1000}
    task_rewards = {"play_3":150,"win_1":200,"wager_1000":250,"daily_reward":100}
    is_achievement = reward_key in achievement_rewards
    if not is_achievement and reward_key not in task_rewards:
        raise HTTPException(400, "Неизвестная награда")
    reward = achievement_rewards.get(reward_key, task_rewards.get(reward_key))
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow("SELECT gold, level FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Профиль не найден")
            today = await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
            claim_date = await db.fetchval("SELECT DATE '2000-01-01'") if is_achievement else today
            already = await db.fetchval("SELECT EXISTS(SELECT 1 FROM progress_claims WHERE telegram_id=$1 AND reward_key=$2 AND claim_date=$3)", telegram_id, reward_key, claim_date)
            if already:
                raise HTTPException(409, "Эта награда уже получена")
            if is_achievement:
                checks = {
                    "first_game": "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1) >= 1",
                    "games_10": "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1) >= 10",
                    "wins_5": "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND net::numeric>0)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND net::numeric>0) >= 5",
                    "wagered_10000": "SELECT (SELECT COALESCE(SUM(bet::numeric),0) FROM slot_games WHERE telegram_id=$1)+(SELECT COALESCE(SUM(bet::numeric),0) FROM casino_games WHERE telegram_id=$1) >= 10000",
                    "level_5": "SELECT level >= 5 FROM players WHERE telegram_id=$1"
                }
            else:
                checks = {
                    "play_3": "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) >= 3",
                    "win_1": "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND net::numeric>0 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND net::numeric>0 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) >= 1",
                    "wager_1000": "SELECT (SELECT COALESCE(SUM(bet::numeric),0) FROM slot_games WHERE telegram_id=$1 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date)+(SELECT COALESCE(SUM(bet::numeric),0) FROM casino_games WHERE telegram_id=$1 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) >= 1000",
                    "daily_reward": "SELECT EXISTS(SELECT 1 FROM daily_claims WHERE telegram_id=$1 AND claim_date=(NOW() AT TIME ZONE 'UTC')::date)"
                }
            completed = await db.fetchval(checks[reward_key], telegram_id)
            if not completed:
                raise HTTPException(400, "Задание ещё не выполнено")
            balance = gold_to_int(player["gold"]) + reward
            await db.execute("INSERT INTO progress_claims (telegram_id,reward_key,claim_date,amount) VALUES ($1,$2,$3,$4)", telegram_id, reward_key, claim_date, str(reward))
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G"+str(balance), telegram_id)
            await db.execute("""INSERT INTO transactions (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'reward',$2,$3,$4,$5)""", telegram_id, str(reward), "G"+str(balance),
                "Награда: "+reward_key, "progress:"+str(telegram_id)+":"+reward_key+":"+str(claim_date))
    return {"claimed":True,"amount":reward,"balance":str(balance),"message":"Награда начислена!"}


# ------------------------- OWNER ADMIN PANEL -------------------------
@app.post("/api/admin/check")
async def admin_check(request: Request):
    _, admin_id = await require_admin(request)
    return {"authorized": True, "admin_id": admin_id}


@app.post("/api/admin/overview")
async def admin_overview(request: Request):
    _, admin_id = await require_admin(request)
    async with pool.acquire() as db:
        players = await db.fetchrow("""SELECT COUNT(*) AS total,
            COUNT(*) FILTER (WHERE last_seen > NOW() - INTERVAL '15 minutes') AS active,
            COALESCE(SUM(substring(gold from 2)::numeric),0) AS gold FROM players""")
        slot = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(payout::numeric),0) AS payouts FROM slot_games")
        casino = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(payout::numeric),0) AS payouts FROM casino_games")
        recent = await db.fetch("SELECT action,target_id,details,created_at FROM admin_actions ORDER BY id DESC LIMIT 8")
    return {"players": int(players["total"]), "active": int(players["active"]),
        "gold": str(int(players["gold"])), "games": int(slot["games"])+int(casino["games"]),
        "wagered": str(int(slot["wagered"])+int(casino["wagered"])),
        "payouts": str(int(slot["payouts"])+int(casino["payouts"])),
        "recent": [{"action":r["action"],"target_id":r["target_id"],"details":r["details"],"created_at":r["created_at"].isoformat()} for r in recent]}


@app.post("/api/admin/players")
async def admin_players(request: Request):
    body, admin_id = await require_admin(request)
    query = str(body.get("query","")).strip()[:100]
    async with pool.acquire() as db:
        if query:
            rows = await db.fetch("""SELECT telegram_id,username,first_name,gold,xp,level,is_banned,created_at,last_seen
                FROM players WHERE telegram_id::text ILIKE $1 OR COALESCE(username,'') ILIKE $1 OR first_name ILIKE $1
                ORDER BY last_seen DESC LIMIT 50""", "%"+query+"%")
        else:
            rows = await db.fetch("""SELECT telegram_id,username,first_name,gold,xp,level,is_banned,created_at,last_seen
                FROM players ORDER BY last_seen DESC LIMIT 50""")
    return {"players":[{"id":r["telegram_id"],"username":r["username"],"first_name":r["first_name"],
        "gold":str(gold_to_int(r["gold"])),"xp":r["xp"],"level":r["level"],"banned":r["is_banned"],
        "created_at":r["created_at"].isoformat(),"last_seen":r["last_seen"].isoformat()} for r in rows]}


@app.post("/api/admin/player/update")
async def admin_update_player(request: Request):
    body, admin_id = await require_admin(request)
    try: target_id = int(body.get("target_id",0))
    except (TypeError,ValueError): raise HTTPException(400,"Некорректный Telegram ID")
    if target_id <= 0 or str(target_id) == ADMIN_TELEGRAM_ID:
        raise HTTPException(400,"Нельзя изменить этот профиль")
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow("SELECT gold,xp,level,is_banned FROM players WHERE telegram_id=$1 FOR UPDATE",target_id)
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
            if xp < 0 or level < 1 or level > 1000000: raise HTTPException(400,"Некорректные XP или уровень")
            banned = bool(body.get("banned",player["is_banned"]))
            await db.execute("UPDATE players SET gold=$1,xp=$2,level=$3,is_banned=$4 WHERE telegram_id=$5",
                "G"+str(new_gold),xp,level,banned,target_id)
            diff=new_gold-gold_to_int(player["gold"])
            if diff:
                await db.execute("""INSERT INTO transactions(telegram_id,kind,amount,balance_after,description,reference_id)
                    VALUES($1,'admin',$2,$3,$4,$5)""",target_id,str(diff),"G"+str(new_gold),
                    "Изменение баланса администратором","admin:"+str(admin_id)+":"+str(target_id)+":"+secrets.token_hex(8))
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,$2,$3,$4::jsonb)",
                admin_id,"player_update",target_id,json.dumps({"gold":str(new_gold),"xp":xp,"level":level,"banned":banned}))
    return {"success":True}


@app.post("/api/admin/settings")
async def admin_settings(request: Request):
    body, admin_id = await require_admin(request)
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


@app.post("/api/admin/games")
async def admin_games(request: Request):
    body, admin_id = await require_admin(request)
    keys={"slots":"game_slots_enabled","roulette":"game_roulette_enabled","blackjack":"game_blackjack_enabled","dice":"game_dice_enabled","coin":"game_coin_enabled"}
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


@app.post("/api/admin/market")
async def admin_market(request: Request):
    body, admin_id = await require_admin(request)
    action=str(body.get("action","list"))
    async with pool.acquire() as db:
        if action=="delete":
            item_id=int(body.get("id",0))
            await db.execute("DELETE FROM market_items WHERE id=$1",item_id)
            await db.execute("INSERT INTO admin_actions(admin_id,action,target_id,details) VALUES($1,'market_delete',$2,'{}'::jsonb)",admin_id,item_id)
        elif action=="save":
            item_id=int(body.get("id",0) or 0)
            name=str(body.get("name","")).strip()[:100]
            description=str(body.get("description","")).strip()[:500]
            rarity=str(body.get("rarity","Обычный")).strip()[:40]
            try: gold=int(body.get("price_gold",0)); stars=int(body.get("price_stars",0))
            except (TypeError,ValueError): raise HTTPException(400,"Цена должна быть числом")
            enabled=bool(body.get("enabled",True))
            if not name or gold<0 or stars<0: raise HTTPException(400,"Проверь название и цены")
            if item_id:
                await db.execute("""UPDATE market_items SET name=$1,description=$2,price_gold=$3,price_stars=$4,rarity=$5,enabled=$6,updated_at=NOW() WHERE id=$7""",name,description,str(gold),stars,rarity,enabled,item_id)
            else:
                await db.execute("""INSERT INTO market_items(name,description,price_gold,price_stars,rarity,enabled) VALUES($1,$2,$3,$4,$5,$6)""",name,description,str(gold),stars,rarity,enabled)
            await db.execute("INSERT INTO admin_actions(admin_id,action,details) VALUES($1,'market_save',$2::jsonb)",admin_id,json.dumps({"id":item_id,"name":name}))
        rows=await db.fetch("SELECT id,name,description,price_gold,price_stars,rarity,enabled FROM market_items ORDER BY id DESC")
    return {"items":[{"id":r["id"],"name":r["name"],"description":r["description"],"price_gold":str(gold_to_int(r["price_gold"])),"price_stars":r["price_stars"],"rarity":r["rarity"],"enabled":r["enabled"]} for r in rows]}


@app.post("/api/admin/audit")
async def admin_audit(request: Request):
    _, admin_id = await require_admin(request)
    async with pool.acquire() as db:
        rows=await db.fetch("SELECT action,target_id,details,created_at FROM admin_actions ORDER BY id DESC LIMIT 100")
    return {"actions":[{"action":r["action"],"target_id":r["target_id"],"details":r["details"],"created_at":r["created_at"].isoformat()} for r in rows]}

@app.get("/api/config")
async def config():
    return {"name": "TOKYONIX CASINO", "currency": "GOLD", "stage": "multi-game", "games": ["slots", "roulette", "blackjack", "dice", "coin"]}
")
        await db.execute("ALTER TABLE players ADD COLUMN IF NOT EXISTS is_banned BOOLEAN NOT NULL DEFAULT FALSE")
        await db.execute("""CREATE TABLE IF NOT EXISTS runtime_settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS admin_actions (
            id BIGSERIAL PRIMARY KEY, admin_id BIGINT NOT NULL, action TEXT NOT NULL,
            target_id BIGINT, details JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        await db.execute("""CREATE TABLE IF NOT EXISTS market_items (
            id BIGSERIAL PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
            price_gold TEXT NOT NULL DEFAULT '0', price_stars INTEGER NOT NULL DEFAULT 0,
            rarity TEXT NOT NULL DEFAULT 'Обычный', enabled BOOLEAN NOT NULL DEFAULT TRUE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        for key, value in {
            "daily_reward": "1000", "min_bet": "10", "max_bet": "1000000000",
            "stars_rate": "10000", "game_slots_enabled": "true",
            "game_roulette_enabled": "true", "game_blackjack_enabled": "true",
            "game_dice_enabled": "true", "game_coin_enabled": "true"
        }.items():
            await db.execute("INSERT INTO runtime_settings(key,value) VALUES($1,$2) ON CONFLICT(key) DO NOTHING", key, value)
    await migrate_legacy_sqlite()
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


async def authenticated_user(request: Request):
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Некорректный запрос")
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    if not user:
        raise HTTPException(401, "Не удалось подтвердить Telegram-профиль")
    return body, int(user["id"])


@dp.message(CommandStart())
async def start_handler(message: Message):
    if not WEBAPP_URL:
        await message.answer("🎰 <b>TOKYONIX CASINO</b>\n\nMini App пока настраивается. Владелец должен добавить WEBAPP_URL в переменные окружения.")
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🎰 Открыть TOKYONIX", web_app=WebAppInfo(url=WEBAPP_URL))]])
    await message.answer("🎰 <b>Добро пожаловать в TOKYONIX CASINO!</b>\n\nТвоя игровая площадка уже ждёт тебя. Нажми кнопку ниже, чтобы открыть казино.", reply_markup=keyboard)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    task = asyncio.create_task(dp.start_polling(bot)) if bot else None
    if not bot:
        log.warning("BOT_TOKEN is not set; bot polling is disabled.")
    try:
        yield
    finally:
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


app = FastAPI(title="TOKYONIX CASINO", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/", response_class=HTMLResponse)
async def home():
    with open("static/index.html", "r", encoding="utf-8") as f:
        return f.read()


@app.get("/health")
async def health():
    return {"status": "ok", "app": "TOKYONIX CASINO", "database": "postgresql" if pool else "disconnected"}


@app.post("/api/login")
async def login(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    async with pool.acquire() as db:
        await db.execute("""INSERT INTO players (telegram_id, username, first_name)
            VALUES ($1,$2,$3) ON CONFLICT (telegram_id) DO UPDATE
            SET username=EXCLUDED.username, first_name=EXCLUDED.first_name, last_seen=NOW()""",
            telegram_id, user.get("username"), user.get("first_name") or "Игрок")
        row = await db.fetchrow("SELECT telegram_id, username, first_name, gold, xp, level FROM players WHERE telegram_id=$1", telegram_id)
    return {"player": {"id": row["telegram_id"], "username": row["username"], "first_name": row["first_name"], "gold": str(gold_to_int(row["gold"])), "xp": row["xp"], "level": row["level"]}}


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
    if bet < MIN_BET or bet > MAX_BET:
        raise HTTPException(400, f"Ставка должна быть от {MIN_BET} до {MAX_BET:,} GOLD".replace(",", " "))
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
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            current_balance = gold_to_int(player["gold"])
            if current_balance < bet:
                raise HTTPException(400, "Недостаточно GOLD для этой ставки")
            symbols = secrets.SystemRandom().choices(SYMBOLS, weights=WEIGHTS, k=3)
            multiplier = MULTIPLIERS[symbols[0]] if symbols[0] == symbols[1] == symbols[2] else 0
            payout = bet * multiplier
            net = payout - bet
            balance = current_balance + net
            await db.execute("UPDATE players SET gold=$1, xp=xp+1, level=((xp+1)/100)+1 WHERE telegram_id=$2", "G" + str(balance), telegram_id)
            await db.execute("""INSERT INTO slot_games
                (request_id, telegram_id, bet, symbols, multiplier, payout, net, balance_after)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8)""",
                request_id, telegram_id, str(bet), json.dumps(symbols, ensure_ascii=False),
                str(multiplier), str(payout), str(net), "G" + str(balance))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'game',$2,$3,$4,$5) ON CONFLICT (reference_id) DO NOTHING""",
                telegram_id,str(net),"G"+str(balance),"Слоты · ставка "+str(bet),"slot:"+request_id)
    return {"bet": bet, "symbols": symbols, "multiplier": multiplier, "payout": payout, "net": net, "balance": str(balance), "duplicate": False}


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
    if bet < MIN_BET or bet > MAX_BET:
        raise HTTPException(400, f"Ставка должна быть от {MIN_BET} до {MAX_BET:,} GOLD".replace(",", " "))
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
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            current_balance = gold_to_int(player["gold"])
            if current_balance < bet:
                raise HTTPException(400, "Недостаточно GOLD для этой ставки")
            result, multiplier = resolve_game(game, choice)
            payout = int(bet * multiplier)
            net = payout - bet
            balance = current_balance + net
            await db.execute("UPDATE players SET gold=$1, xp=xp+1, level=((xp+1)/100)+1 WHERE telegram_id=$2", "G" + str(balance), telegram_id)
            await db.execute("""INSERT INTO casino_games
                (request_id, telegram_id, game, bet, choice, result_json, payout, net, balance_after)
                VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)""",
                request_id, telegram_id, game, str(bet), choice, json.dumps(result, ensure_ascii=False),
                str(payout), str(net), "G" + str(balance))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'game',$2,$3,$4,$5) ON CONFLICT (reference_id) DO NOTHING""",
                telegram_id,str(net),"G"+str(balance),game+" · ставка "+str(bet),"game:"+request_id)
    return {"game": game, "bet": bet, "choice": choice, "result": result, "payout": payout, "net": net, "balance": str(balance), "duplicate": False}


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
            player = await db.fetchrow("SELECT gold FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(401, "Сначала открой профиль заново")
            today = await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
            existing = await db.fetchrow("SELECT amount FROM daily_claims WHERE telegram_id=$1 AND claim_date=$2", telegram_id, today)
            if existing:
                return {"claimed": False, "amount": gold_to_int(existing["amount"]), "balance": str(gold_to_int(player["gold"])), "message": "Ежедневная награда уже получена сегодня"}
            amount = DAILY_REWARD
            balance = gold_to_int(player["gold"]) + amount
            await db.execute("UPDATE players SET gold=$1, xp=xp+5, level=((xp+5)/100)+1 WHERE telegram_id=$2", "G"+str(balance), telegram_id)
            await db.execute("INSERT INTO daily_claims (telegram_id,claim_date,amount) VALUES ($1,$2,$3)", telegram_id, today, str(amount))
            await db.execute("""INSERT INTO transactions
                (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'daily',$2,$3,'Ежедневная награда',$4)""",
                telegram_id,str(amount),"G"+str(balance),"daily:"+str(telegram_id)+":"+str(today))
    return {"claimed": True, "amount": amount, "balance": str(balance), "message": "Ежедневная награда начислена"}

@app.post("/api/profile/stats")
async def profile_stats(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        player = await db.fetchrow("SELECT telegram_id,username,first_name,gold,xp,level,created_at FROM players WHERE telegram_id=$1", telegram_id)
        if not player:
            raise HTTPException(404, "Профиль не найден")
        slot = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(net::numeric),0) AS net FROM slot_games WHERE telegram_id=$1", telegram_id)
        other = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COALESCE(SUM(net::numeric),0) AS net FROM casino_games WHERE telegram_id=$1", telegram_id)
        wins = await db.fetchval("SELECT COUNT(*) FROM (SELECT net FROM slot_games WHERE telegram_id=$1 UNION ALL SELECT net FROM casino_games WHERE telegram_id=$1) g WHERE net::numeric > 0", telegram_id)
    return {"player":{"id":player["telegram_id"],"username":player["username"],"first_name":player["first_name"],"gold":str(gold_to_int(player["gold"])),"xp":player["xp"],"level":player["level"],"created_at":player["created_at"].isoformat()},"stats":{"games":int(slot["games"])+int(other["games"]),"wins":int(wins),"wagered":str(int(slot["wagered"])+int(other["wagered"])),"net":str(int(slot["net"])+int(other["net"]))}}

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
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        rows = await db.fetch("SELECT telegram_id,username,first_name,gold,level FROM players ORDER BY substring(gold from 2)::numeric DESC LIMIT 20")
        place = await db.fetchval("SELECT COUNT(*)+1 FROM players WHERE substring(gold from 2)::numeric > (SELECT substring(gold from 2)::numeric FROM players WHERE telegram_id=$1)", telegram_id)
    return {"players":[{"id":r["telegram_id"],"username":r["username"],"first_name":r["first_name"],"gold":str(gold_to_int(r["gold"])),"level":r["level"]} for r in rows],"place":int(place)}



@app.post("/api/progress")
async def progress_status(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with pool.acquire() as db:
        player = await db.fetchrow("SELECT gold, xp, level FROM players WHERE telegram_id=$1", telegram_id)
        if not player:
            raise HTTPException(404, "Профиль не найден")
        slot = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COUNT(*) FILTER (WHERE net::numeric > 0) AS wins FROM slot_games WHERE telegram_id=$1", telegram_id)
        games = await db.fetchrow("SELECT COUNT(*) AS games, COALESCE(SUM(bet::numeric),0) AS wagered, COUNT(*) FILTER (WHERE net::numeric > 0) AS wins FROM casino_games WHERE telegram_id=$1", telegram_id)
        total_games = int(slot["games"]) + int(games["games"])
        total_wins = int(slot["wins"]) + int(games["wins"])
        total_wagered = int(slot["wagered"]) + int(games["wagered"])
        today = await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
        daily_played = await db.fetchval("""SELECT
            (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < ($2::date + INTERVAL '1 day')) +
            (SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < ($2::date + INTERVAL '1 day'))""", telegram_id, today)
        daily_wins = await db.fetchval("""SELECT
            (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND net::numeric > 0 AND created_at >= $2::date AND created_at < ($2::date + INTERVAL '1 day')) +
            (SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND net::numeric > 0 AND created_at >= $2::date AND created_at < ($2::date + INTERVAL '1 day'))""", telegram_id, today)
        daily_wagered = await db.fetchval("""SELECT
            (SELECT COALESCE(SUM(bet::numeric),0) FROM slot_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < ($2::date + INTERVAL '1 day')) +
            (SELECT COALESCE(SUM(bet::numeric),0) FROM casino_games WHERE telegram_id=$1 AND created_at >= $2::date AND created_at < ($2::date + INTERVAL '1 day'))""", telegram_id, today)
        daily_reward_claimed = await db.fetchval("SELECT EXISTS(SELECT 1 FROM daily_claims WHERE telegram_id=$1 AND claim_date=$2)", telegram_id, today)
        achievement_claims = await db.fetch("SELECT reward_key FROM progress_claims WHERE telegram_id=$1 AND claim_date=DATE '2000-01-01'", telegram_id)
        task_claims = await db.fetch("SELECT reward_key FROM progress_claims WHERE telegram_id=$1 AND claim_date=$2", telegram_id, today)
    claimed_achievements = {r["reward_key"] for r in achievement_claims}
    claimed_tasks = {r["reward_key"] for r in task_claims}
    achievement_defs = [
        ("first_game", "Первый шаг", "Сыграй первую игру", total_games, 1, 100),
        ("games_10", "Игрок", "Сыграй 10 игр", total_games, 10, 300),
        ("wins_5", "Везунчик", "Одержи 5 побед", total_wins, 5, 500),
        ("wagered_10000", "Большая игра", "Поставь суммарно 10 000 GOLD", total_wagered, 10000, 700),
        ("level_5", "Опытный игрок", "Достигни 5 уровня", int(player["level"]), 5, 1000),
    ]
    achievements = [{"id":k,"title":t,"description":d,"progress":min(v,target),"target":target,"reward":reward,"completed":v>=target,"claimed":k in claimed_achievements} for k,t,d,v,target,reward in achievement_defs]
    task_defs = [
        ("play_3", "Сыграй 3 раза", "Сделай три ставки в любых играх", int(daily_played), 3, 150),
        ("win_1", "Одержи победу", "Получи хотя бы один выигрыш", int(daily_wins), 1, 200),
        ("wager_1000", "Активный игрок", "Поставь 1 000 GOLD за день", int(daily_wagered), 1000, 250),
        ("daily_reward", "Забери подарок", "Получи ежедневную награду", 1 if daily_reward_claimed else 0, 1, 100),
    ]
    tasks = [{"id":k,"title":t,"description":d,"progress":min(v,target),"target":target,"reward":reward,"completed":v>=target,"claimed":k in claimed_tasks} for k,t,d,v,target,reward in task_defs]
    return {"achievements":achievements,"tasks":tasks,"date":str(today)}


@app.post("/api/progress/claim")
async def claim_progress_reward(request: Request):
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    reward_key = str(body.get("id", ""))
    achievement_rewards = {"first_game":100,"games_10":300,"wins_5":500,"wagered_10000":700,"level_5":1000}
    task_rewards = {"play_3":150,"win_1":200,"wager_1000":250,"daily_reward":100}
    is_achievement = reward_key in achievement_rewards
    if not is_achievement and reward_key not in task_rewards:
        raise HTTPException(400, "Неизвестная награда")
    reward = achievement_rewards.get(reward_key, task_rewards.get(reward_key))
    async with pool.acquire() as db:
        async with db.transaction():
            player = await db.fetchrow("SELECT gold, level FROM players WHERE telegram_id=$1 FOR UPDATE", telegram_id)
            if not player:
                raise HTTPException(404, "Профиль не найден")
            today = await db.fetchval("SELECT (NOW() AT TIME ZONE 'UTC')::date")
            claim_date = await db.fetchval("SELECT DATE '2000-01-01'") if is_achievement else today
            already = await db.fetchval("SELECT EXISTS(SELECT 1 FROM progress_claims WHERE telegram_id=$1 AND reward_key=$2 AND claim_date=$3)", telegram_id, reward_key, claim_date)
            if already:
                raise HTTPException(409, "Эта награда уже получена")
            if is_achievement:
                checks = {
                    "first_game": "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1) >= 1",
                    "games_10": "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1) >= 10",
                    "wins_5": "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND net::numeric>0)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND net::numeric>0) >= 5",
                    "wagered_10000": "SELECT (SELECT COALESCE(SUM(bet::numeric),0) FROM slot_games WHERE telegram_id=$1)+(SELECT COALESCE(SUM(bet::numeric),0) FROM casino_games WHERE telegram_id=$1) >= 10000",
                    "level_5": "SELECT level >= 5 FROM players WHERE telegram_id=$1"
                }
            else:
                checks = {
                    "play_3": "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) >= 3",
                    "win_1": "SELECT (SELECT COUNT(*) FROM slot_games WHERE telegram_id=$1 AND net::numeric>0 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date)+(SELECT COUNT(*) FROM casino_games WHERE telegram_id=$1 AND net::numeric>0 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) >= 1",
                    "wager_1000": "SELECT (SELECT COALESCE(SUM(bet::numeric),0) FROM slot_games WHERE telegram_id=$1 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date)+(SELECT COALESCE(SUM(bet::numeric),0) FROM casino_games WHERE telegram_id=$1 AND created_at >= (NOW() AT TIME ZONE 'UTC')::date) >= 1000",
                    "daily_reward": "SELECT EXISTS(SELECT 1 FROM daily_claims WHERE telegram_id=$1 AND claim_date=(NOW() AT TIME ZONE 'UTC')::date)"
                }
            completed = await db.fetchval(checks[reward_key], telegram_id)
            if not completed:
                raise HTTPException(400, "Задание ещё не выполнено")
            balance = gold_to_int(player["gold"]) + reward
            await db.execute("INSERT INTO progress_claims (telegram_id,reward_key,claim_date,amount) VALUES ($1,$2,$3,$4)", telegram_id, reward_key, claim_date, str(reward))
            await db.execute("UPDATE players SET gold=$1 WHERE telegram_id=$2", "G"+str(balance), telegram_id)
            await db.execute("""INSERT INTO transactions (telegram_id,kind,amount,balance_after,description,reference_id)
                VALUES ($1,'reward',$2,$3,$4,$5)""", telegram_id, str(reward), "G"+str(balance),
                "Награда: "+reward_key, "progress:"+str(telegram_id)+":"+reward_key+":"+str(claim_date))
    return {"claimed":True,"amount":reward,"balance":str(balance),"message":"Награда начислена!"}

@app.get("/api/config")
async def config():
    return {"name": "TOKYONIX CASINO", "currency": "GOLD", "stage": "multi-game", "games": ["slots", "roulette", "blackjack", "dice", "coin"]}
