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


@app.get("/api/config")
async def config():
    return {"name": "TOKYONIX CASINO", "currency": "GOLD", "stage": "multi-game", "games": ["slots", "roulette", "blackjack", "dice", "coin"]}
