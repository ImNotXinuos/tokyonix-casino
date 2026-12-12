import os
import json
import hmac
import hashlib
import logging
from urllib.parse import parse_qsl
from contextlib import asynccontextmanager

import aiosqlite
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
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

bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML)) if BOT_TOKEN else None
dp = Dispatcher()

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS players (
                telegram_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT NOT NULL DEFAULT '',
                gold INTEGER NOT NULL DEFAULT 1000,
                xp INTEGER NOT NULL DEFAULT 0,
                level INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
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

@dp.message(CommandStart())
async def start_handler(message: Message):
    if not WEBAPP_URL:
        await message.answer(
            "🎰 <b>TOKYONIX CASINO</b>\n\n"
            "Mini App пока настраивается. Владелец должен добавить WEBAPP_URL в переменные окружения."
        )
        return
    keyboard = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🎰 Открыть TOKYONIX", web_app=WebAppInfo(url=WEBAPP_URL))
    ]])
    await message.answer(
        "🎰 <b>Добро пожаловать в TOKYONIX CASINO!</b>\n\n"
        "Твоя игровая площадка уже ждёт тебя. Нажми кнопку ниже, чтобы открыть казино.",
        reply_markup=keyboard
    )

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    if bot:
        import asyncio
        asyncio.create_task(dp.start_polling(bot))
    else:
        log.warning("BOT_TOKEN is not set; bot polling is disabled.")
    yield
    if bot:
        await bot.session.close()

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
    if not BOT_TOKEN:
        raise HTTPException(503, "Bot is not configured")
    body = await request.json()
    init_data = body.get("initData", "")
    user = validate_telegram_init_data(init_data, BOT_TOKEN)
    if not user:
        raise HTTPException(401, "Telegram authentication failed")
    telegram_id = int(user["id"])
    username = user.get("username")
    first_name = user.get("first_name", "Игрок")
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO players (telegram_id, username, first_name)
            VALUES (?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
                username=excluded.username,
                first_name=excluded.first_name,
                last_seen=CURRENT_TIMESTAMP
        """, (telegram_id, username, first_name))
        await db.commit()
        async with db.execute(
            "SELECT telegram_id, username, first_name, gold, xp, level FROM players WHERE telegram_id=?",
            (telegram_id,)
        ) as cur:
            row = await cur.fetchone()
    return {
        "player": {
            "id": row[0], "username": row[1], "first_name": row[2],
            "gold": row[3], "xp": row[4], "level": row[5]
        }
    }

@app.get("/api/config")
async def config():
    return {"name": "TOKYONIX CASINO", "currency": "GOLD", "stage": "foundation"}
