import os
import json
import hmac
import hashlib
import logging
import secrets
from urllib.parse import parse_qsl
from contextlib import asynccontextmanager

import aiosqlite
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
DB_PATH = os.getenv("DB_PATH", "tokyonix.db")
MIN_BET = 10
MAX_BET = 1_000_000_000

bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML)) if BOT_TOKEN else None
dp = Dispatcher()

def gold_to_int(value):
    """Read both legacy SQLite integers and prefixed text balances exactly."""
    text_value = str(value)
    if text_value.startswith("G"):
        text_value = text_value[1:]
    return int(text_value)

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""CREATE TABLE IF NOT EXISTS players (
            telegram_id INTEGER PRIMARY KEY, username TEXT, first_name TEXT NOT NULL DEFAULT '',
            gold INTEGER NOT NULL DEFAULT 1000, xp INTEGER NOT NULL DEFAULT 0,
            level INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS slot_games (
            id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL UNIQUE,
            telegram_id INTEGER NOT NULL, bet INTEGER NOT NULL, symbols TEXT NOT NULL,
            multiplier INTEGER NOT NULL, payout INTEGER NOT NULL, net INTEGER NOT NULL,
            balance_after INTEGER NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        await db.execute("""CREATE TABLE IF NOT EXISTS casino_games (
            id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL UNIQUE,
            telegram_id INTEGER NOT NULL, game TEXT NOT NULL, bet INTEGER NOT NULL,
            choice TEXT NOT NULL, result_json TEXT NOT NULL, payout INTEGER NOT NULL,
            net INTEGER NOT NULL, balance_after TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        await db.commit()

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
    task = None
    if bot:
        import asyncio
        task = asyncio.create_task(dp.start_polling(bot))
    else:
        log.warning("BOT_TOKEN is not set; bot polling is disabled.")
    try:
        yield
    finally:
        if task:
            task.cancel()
            try: await task
            except Exception: pass
        if bot: await bot.session.close()

app = FastAPI(title="TOKYONIX CASINO", lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")

@app.get("/", response_class=HTMLResponse)
async def home():
    with open("static/index.html", "r", encoding="utf-8") as f:
        return f.read()

@app.get("/health")
async def health():
    return {"status": "ok", "app": "TOKYONIX CASINO"}

@app.post("/api/login")
async def login(request: Request):
    if not BOT_TOKEN: raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    user = validate_telegram_init_data(body.get("initData", ""), BOT_TOKEN)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT INTO players (telegram_id, username, first_name) VALUES (?, ?, ?) ON CONFLICT(telegram_id) DO UPDATE SET username=excluded.username, first_name=excluded.first_name, last_seen=CURRENT_TIMESTAMP", (telegram_id, user.get("username"), user.get("first_name") or "Игрок"))
        await db.commit()
        async with db.execute("SELECT telegram_id, username, first_name, gold, xp, level FROM players WHERE telegram_id=?", (telegram_id,)) as cur:
            row = await cur.fetchone()
    return {"player": {"id": row[0], "username": row[1], "first_name": row[2], "gold": str(gold_to_int(row[3])), "xp": row[4], "level": row[5]}}

SYMBOLS = ["🍒", "🍋", "🍇", "🔔", "💎", "7️⃣"]
MULTIPLIERS = {"🍒": 3, "🍋": 4, "🍇": 5, "🔔": 8, "💎": 15, "7️⃣": 30}
WEIGHTS = [32, 27, 20, 12, 7, 2]

@app.post("/api/slots/play")
async def play_slots(request: Request):
    if not BOT_TOKEN: raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    try: bet = int(body.get("bet", 0))
    except (TypeError, ValueError): raise HTTPException(400, "Ставка должна быть числом")
    if bet < MIN_BET or bet > MAX_BET: raise HTTPException(400, f"Ставка должна быть от {MIN_BET} до {MAX_BET:,} GOLD".replace(",", " "))
    request_id = str(body.get("requestId", ""))
    if len(request_id) < 12 or len(request_id) > 80: raise HTTPException(400, "Некорректный идентификатор игры")
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT bet, symbols, multiplier, payout, net, balance_after FROM slot_games WHERE request_id=? AND telegram_id=?", (request_id, telegram_id)) as cur:
            previous = await cur.fetchone()
        if previous:
            await db.commit()
            return {"bet": previous[0], "symbols": json.loads(previous[1]), "multiplier": previous[2], "payout": previous[3], "net": previous[4], "balance": str(gold_to_int(previous[5])), "duplicate": True}
        async with db.execute("SELECT gold FROM players WHERE telegram_id=?", (telegram_id,)) as cur:
            player = await cur.fetchone()
        if not player:
            await db.rollback(); raise HTTPException(401, "Сначала открой профиль заново")
        if gold_to_int(player[0]) < bet:
            await db.rollback(); raise HTTPException(400, "Недостаточно GOLD для этой ставки")
        symbols = secrets.SystemRandom().choices(SYMBOLS, weights=WEIGHTS, k=3)
        multiplier = MULTIPLIERS[symbols[0]] if symbols[0] == symbols[1] == symbols[2] else 0
        payout = bet * multiplier
        net = payout - bet
        balance = gold_to_int(player[0]) + net
        await db.execute("UPDATE players SET gold=?, xp=xp+1, level=CAST((xp+1)/100 AS INTEGER)+1 WHERE telegram_id=?", ("G" + str(balance), telegram_id))
        await db.execute("INSERT INTO slot_games (request_id, telegram_id, bet, symbols, multiplier, payout, net, balance_after) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (request_id, telegram_id, bet, json.dumps(symbols, ensure_ascii=False), multiplier, payout, net, "G" + str(balance)))
        await db.commit()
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
        if choice not in ("low", "high"): raise HTTPException(400, "Выбери 1–3 или 4–6")
        roll = rng.randint(1, 6)
        win = (roll <= 3) if choice == "low" else (roll >= 4)
        return {"roll": roll, "label": f"🎲 Выпало {roll}", "win": win, "multiplier": 2 if win else 0}, (2 if win else 0)
    if game == "coin":
        if choice not in ("heads", "tails"): raise HTTPException(400, "Выбери орла или решку")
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
        if player_total > 21: outcome, multiplier = "loss", 0
        elif dealer_total > 21 or player_total > dealer_total: outcome, multiplier = "win", (2.5 if natural else 2)
        elif player_total == dealer_total: outcome, multiplier = "push", 1
        else: outcome, multiplier = "loss", 0
        return {"player": [c["rank"] for c in player], "dealer": [c["rank"] for c in dealer], "player_total": player_total, "dealer_total": dealer_total, "outcome": outcome, "label": f"Твои {player_total} · дилер {dealer_total}", "multiplier": multiplier}, multiplier
    raise HTTPException(400, "Неизвестная игра")

@app.post("/api/games/play")
async def play_game(request: Request):
    if not BOT_TOKEN: raise HTTPException(503, "Bot is not configured")
    body, telegram_id = await authenticated_user(request)
    game = str(body.get("game", ""))
    choice = str(body.get("choice", ""))
    try: bet = int(body.get("bet", 0))
    except (TypeError, ValueError): raise HTTPException(400, "Ставка должна быть числом")
    if bet < MIN_BET or bet > MAX_BET: raise HTTPException(400, f"Ставка должна быть от {MIN_BET} до {MAX_BET:,} GOLD".replace(",", " "))
    request_id = str(body.get("requestId", ""))
    if len(request_id) < 12 or len(request_id) > 80: raise HTTPException(400, "Некорректный идентификатор игры")
    if game not in ("roulette", "dice", "coin", "blackjack"): raise HTTPException(400, "Неизвестная игра")
    async with aiosqlite.connect(DB_PATH, timeout=15) as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT game, bet, choice, result_json, payout, net, balance_after FROM casino_games WHERE request_id=? AND telegram_id=?", (request_id, telegram_id)) as cur:
            previous = await cur.fetchone()
        if previous:
            await db.commit()
            return {"game": previous[0], "bet": previous[1], "choice": previous[2], "result": json.loads(previous[3]), "payout": previous[4], "net": previous[5], "balance": str(gold_to_int(previous[6])), "duplicate": True}
        async with db.execute("SELECT gold FROM players WHERE telegram_id=?", (telegram_id,)) as cur:
            player = await cur.fetchone()
        if not player:
            await db.rollback(); raise HTTPException(401, "Сначала открой профиль заново")
        current_balance = gold_to_int(player[0])
        if current_balance < bet:
            await db.rollback(); raise HTTPException(400, "Недостаточно GOLD для этой ставки")
        result, multiplier = resolve_game(game, choice)
        payout = int(bet * multiplier)
        net = payout - bet
        balance = current_balance + net
        await db.execute("UPDATE players SET gold=?, xp=xp+1, level=CAST((xp+1)/100 AS INTEGER)+1 WHERE telegram_id=?", ("G" + str(balance), telegram_id))
        await db.execute("INSERT INTO casino_games (request_id, telegram_id, game, bet, choice, result_json, payout, net, balance_after) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", (request_id, telegram_id, game, bet, choice, json.dumps(result, ensure_ascii=False), payout, net, "G" + str(balance)))
        await db.commit()
    return {"game": game, "bet": bet, "choice": choice, "result": result, "payout": payout, "net": net, "balance": str(balance), "duplicate": False}

@app.post("/api/games/history")
async def games_history(request: Request):
    if not BOT_TOKEN: raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT game, bet, result_json, payout, net, created_at FROM casino_games WHERE telegram_id=? ORDER BY id DESC LIMIT 20", (telegram_id,)) as cur:
            rows = await cur.fetchall()
    return {"games": [{"game": r[0], "bet": r[1], "result": json.loads(r[2]), "payout": r[3], "net": r[4], "created_at": r[5]} for r in rows]}

@app.post("/api/slots/history")
async def slots_history(request: Request):
    if not BOT_TOKEN: raise HTTPException(503, "Bot is not configured")
    _, telegram_id = await authenticated_user(request)
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT bet, symbols, multiplier, payout, net, created_at FROM slot_games WHERE telegram_id=? ORDER BY id DESC LIMIT 10", (telegram_id,)) as cur:
            rows = await cur.fetchall()
    return {"games": [{"bet": r[0], "symbols": json.loads(r[1]), "multiplier": r[2], "payout": r[3], "net": r[4], "created_at": r[5]} for r in rows]}

@app.get("/api/config")
async def config():
    return {"name": "TOKYONIX CASINO", "currency": "GOLD", "stage": "multi-game", "games": ["slots", "roulette", "blackjack", "dice", "coin"]}
