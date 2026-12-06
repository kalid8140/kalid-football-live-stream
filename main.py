import os
import asyncio
import logging
import sqlite3
import subprocess
import uuid
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command, StateFilter
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("kalid-live")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = 7737488023
ADMIN_IDS = {7146226115, 6098475843}
ALLOWED_IDS = {OWNER_ID} | ADMIN_IDS
DB_PATH = os.getenv("DB_PATH", "/tmp/kalid_live.db")
MEDIA_DIR = Path(os.getenv("MEDIA_DIR", "/tmp/kalid_media"))
MEDIA_DIR.mkdir(parents=True, exist_ok=True)

CHANNELS = {
    "@KalidFootball": "Kalid Football",
    "@KalidSportsNews": "Kalid Sports News",
    "@oduu_sport01": "Oduu Sport",
    "@ETC_ARSENAL": "ETC Arsenal",
    "@arsenal_america": "Arsenal America",
}

def db():
    con = sqlite3.connect(DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS channel_rtmp (
        channel TEXT PRIMARY KEY, server TEXT NOT NULL, stream_key TEXT NOT NULL
    )""")
    con.execute("""CREATE TABLE IF NOT EXISTS channel_source (
        channel TEXT PRIMARY KEY, source TEXT NOT NULL, kind TEXT NOT NULL
    )""")
    con.commit()
    return con

def is_admin(uid: int) -> bool:
    return uid in ALLOWED_IDS

def keyboard():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📺 Select Channel"), KeyboardButton(text="🔐 Set RTMP")],
            [KeyboardButton(text="📹 Upload Video"), KeyboardButton(text="🔗 Add M3U8 Link")],
            [KeyboardButton(text="▶️ Start Live"), KeyboardButton(text="⏹ Stop Live")],
            [KeyboardButton(text="📊 Live Status")],
        ],
        resize_keyboard=True
    )

class Setup(StatesGroup):
    choose_rtmp_channel = State()
    rtmp_server = State()
    rtmp_key = State()
    choose_source_channel = State()
    source_url = State()
    upload_channel = State()

selected_channel = {}
stream_processes = {}

def save_rtmp(channel, server, key):
    with db() as con:
        con.execute("INSERT OR REPLACE INTO channel_rtmp(channel,server,stream_key) VALUES(?,?,?)",
                    (channel, server, key))

def get_rtmp(channel):
    with db() as con:
        row = con.execute("SELECT server,stream_key FROM channel_rtmp WHERE channel=?", (channel,)).fetchone()
    return row

def save_source(channel, source, kind):
    with db() as con:
        con.execute("INSERT OR REPLACE INTO channel_source(channel,source,kind) VALUES(?,?,?)",
                    (channel, source, kind))

def get_source(channel):
    with db() as con:
        return con.execute("SELECT source,kind FROM channel_source WHERE channel=?", (channel,)).fetchone()

def channel_buttons():
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=c)] for c in CHANNELS],
        resize_keyboard=True
    )

bot = Bot(BOT_TOKEN) if BOT_TOKEN else None
dp = Dispatcher(storage=MemoryStorage())

@dp.message(CommandStart())
async def start(message: Message):
    if not is_admin(message.from_user.id):
        return await message.answer("⛔ Bot kana owner fi admin qofaaf.")
    await message.answer(
        "⚽ Kalid Football Live Stream Bot\n\n"
        "Channel filadhu, RTMP credentials galchi, achiis video ykn M3U8 source qopheessi.\n"
        "RTMP Stream Key iccitii dha; nama biraatti hin kennin.",
        reply_markup=keyboard()
    )

@dp.message(Command("id"))
async def my_id(message: Message):
    await message.answer(f"Telegram ID kee: {message.from_user.id}")

@dp.message(F.text == "📺 Select Channel")
async def select_channel(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    await message.answer("Channel filadhu:", reply_markup=channel_buttons())

@dp.message(StateFilter(None), F.text.in_(CHANNELS.keys()))
async def channel_selected(message: Message):
    if not is_admin(message.from_user.id): return
    selected_channel[message.from_user.id] = message.text
    await message.answer(f"✅ Channel filatame: {message.text}", reply_markup=keyboard())

@dp.message(F.text == "🔐 Set RTMP")
async def set_rtmp_start(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    await message.answer("Channel RTMP itti galchitu filadhu:", reply_markup=channel_buttons())
    await state.set_state(Setup.choose_rtmp_channel)

@dp.message(Setup.choose_rtmp_channel, F.text.in_(CHANNELS.keys()))
async def rtmp_channel(message: Message, state: FSMContext):
    await state.update_data(channel=message.text)
    await message.answer("Telegram irraa argatte Server URL asitti galchi.\nFakkeenya: rtmp://... (URL kee dhugaa galchi)")
    await state.set_state(Setup.rtmp_server)

@dp.message(Setup.rtmp_server)
async def rtmp_server(message: Message, state: FSMContext):
    server = (message.text or "").strip()
    if not server.startswith("rtmp://") and not server.startswith("rtmps://"):
        return await message.answer("❌ Server URL sirrii galchi. rtmp:// ykn rtmps:// jalqabi.")
    await state.update_data(server=server)
    await message.answer("Amma Stream Key galchi. Iccitii dha; namatti hin himin.")
    await state.set_state(Setup.rtmp_key)

@dp.message(Setup.rtmp_key)
async def rtmp_key(message: Message, state: FSMContext):
    data = await state.get_data()
    key = (message.text or "").strip()
    if not key:
        return await message.answer("Stream Key duwwaa ta'uu hin danda'u.")
    save_rtmp(data["channel"], data["server"], key)
    await state.clear()
    await message.answer(f"✅ RTMP odeeffannoon {data['channel']} irratti kuufame.", reply_markup=keyboard())

@dp.message(F.text == "🔗 Add M3U8 Link")
async def add_link(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    await message.answer("Channel filadhu:", reply_markup=channel_buttons())
    await state.set_state(Setup.choose_source_channel)

@dp.message(Setup.choose_source_channel, F.text.in_(CHANNELS.keys()))
async def source_channel(message: Message, state: FSMContext):
    await state.update_data(channel=message.text)
    await message.answer("M3U8 link (https://...) galchi. Linkii tamsaasaa hayyama qabdu qofa fayyadami.")
    await state.set_state(Setup.source_url)

@dp.message(Setup.source_url)
async def source_url(message: Message, state: FSMContext):
    url = (message.text or "").strip()
    if not url.startswith(("https://", "http://")):
        return await message.answer("❌ Link HTTP/HTTPS sirrii galchi.")
    data = await state.get_data()
    save_source(data["channel"], url, "url")
    await state.clear()
    await message.answer(f"✅ Source {data['channel']} irratti kuufame.", reply_markup=keyboard())

@dp.message(F.text == "📹 Upload Video")
async def upload_video_start(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    await message.answer("Video itti tamsaasuuf channel filadhu:", reply_markup=channel_buttons())
    await state.set_state(Setup.upload_channel)

@dp.message(Setup.upload_channel, F.text.in_(CHANNELS.keys()))
async def upload_channel(message: Message, state: FSMContext):
    await state.update_data(channel=message.text)
    await message.answer("Amma video Telegram irratti asitti ergi (MP4 filatama).")
    await state.set_state(Setup.upload_channel)

@dp.message(Setup.upload_channel, F.video)
async def upload_video(message: Message, state: FSMContext):
    data = await state.get_data()
    channel = data.get("channel")
    if not channel:
        return await message.answer("Dura channel filadhu.")
    file = await bot.get_file(message.video.file_id)
    path = MEDIA_DIR / f"{uuid.uuid4().hex}.mp4"
    await bot.download_file(file.file_path, destination=path)
    save_source(channel, str(path), "file")
    await state.clear()
    await message.answer(f"✅ Video {channel} irratti qophaa'e.", reply_markup=keyboard())

async def stop_channel(channel):
    proc = stream_processes.get(channel)
    if proc and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
    stream_processes.pop(channel, None)

@dp.message(F.text == "▶️ Start Live")
async def start_live(message: Message):
    if not is_admin(message.from_user.id): return
    channel = selected_channel.get(message.from_user.id)
    if not channel:
        return await message.answer("Dura 📺 Select Channel filadhu.")
    creds = get_rtmp(channel)
    source = get_source(channel)
    if not creds:
        return await message.answer(f"❌ {channel} RTMP hin qophoofne. 🔐 Set RTMP fayyadami.")
    if not source:
        return await message.answer(f"❌ {channel} source hin jiru. Video upload ykn M3U8 link galchi.")
    if channel in stream_processes and stream_processes[channel].poll() is None:
        return await message.answer("⚠️ Live duraanuu hojjechaa jira.")
    server, key = creds
    src, kind = source
    output = server.rstrip("/") + "/" + key.lstrip("/")
    if kind == "file":
        cmd = ["ffmpeg", "-re", "-stream_loop", "-1", "-i", src,
               "-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency",
               "-c:a", "aac", "-b:a", "128k", "-f", "flv", output]
    else:
        cmd = ["ffmpeg", "-re", "-i", src, "-c:v", "libx264", "-preset", "veryfast",
               "-c:a", "aac", "-b:a", "128k", "-f", "flv", output]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        await asyncio.sleep(2)
        if proc.poll() is not None:
            return await message.answer("❌ FFmpeg jalqabuu hin dandeenye. URL/source fi RTMP details ilaali.")
        stream_processes[channel] = proc
        await message.answer(f"🔴 Live jalqabe: {channel}", reply_markup=keyboard())
    except Exception as e:
        log.exception("FFmpeg start failed")
        await message.answer("❌ Live jalqabuu hin dandeenye. Admin/developer ilaalu qaba.")

@dp.message(F.text == "⏹ Stop Live")
async def stop_live(message: Message):
    if not is_admin(message.from_user.id): return
    channel = selected_channel.get(message.from_user.id)
    if not channel:
        return await message.answer("Dura channel filadhu.")
    await stop_channel(channel)
    await message.answer(f"⏹ Live dhaabbate: {channel}", reply_markup=keyboard())

@dp.message(F.text == "📊 Live Status")
async def status(message: Message):
    if not is_admin(message.from_user.id): return
    lines = []
    for ch in CHANNELS:
        p = stream_processes.get(ch)
        running = bool(p and p.poll() is None)
        lines.append(f"{'🔴 LIVE' if running else '⚫ STOPPED'} — {ch}")
    await message.answer("\n".join(lines), reply_markup=keyboard())

@dp.message()
async def fallback(message: Message):
    if not is_admin(message.from_user.id):
        return await message.answer("⛔ Access denied.")
    await message.answer("Menu keessaa button filadhu.", reply_markup=keyboard())

@asynccontextmanager
async def lifespan(app: FastAPI):
    if not BOT_TOKEN:
        log.error("BOT_TOKEN env var is missing")
    else:
        task = asyncio.create_task(dp.start_polling(bot))
        app.state.polling_task = task
    yield
    if bot:
        for ch in list(stream_processes):
            await stop_channel(ch)
        await dp.stop_polling()
        await bot.session.close()

app = FastAPI(title="Kalid Football Live Stream Bot", lifespan=lifespan)

@app.get("/")
async def health():
    return {"status": "ok", "service": "Kalid Football Live Stream Bot"}
