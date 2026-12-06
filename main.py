import os
import asyncio
import logging
import sqlite3
import subprocess
import uuid
from pathlib import Path
from contextlib import asynccontextmanager, closing

from fastapi import FastAPI
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command, StateFilter
from aiogram.types import Message, ReplyKeyboardMarkup, KeyboardButton
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("kalid-live")

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = 7737488023
ADMIN_IDS = {7146226115, 6098475843}
ALLOWED_IDS = {OWNER_ID} | ADMIN_IDS
DB_PATH = os.getenv("DB_PATH", "/tmp/kalid_live.db")
MEDIA_DIR = Path(os.getenv("MEDIA_DIR", "/tmp/kalid_media"))
LOG_DIR = Path(os.getenv("LOG_DIR", "/tmp/kalid_ffmpeg_logs"))
MEDIA_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)

CHANNELS = {
    "@KalidFootball": "Kalid Football",
    "@KalidSportsNews": "Kalid Sports News",
    "@oduu_sport01": "Oduu Sport",
    "@ETC_ARSENAL": "ETC Arsenal",
    "@arsenal_america": "Arsenal America",
}

def db_connection():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.execute("PRAGMA busy_timeout=30000")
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
            [KeyboardButton(text="📊 Live Status"), KeyboardButton(text="🧾 FFmpeg Logs")],
        ], resize_keyboard=True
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
stream_log_files = {}

def save_rtmp(channel, server, key):
    with closing(db_connection()) as con:
        con.execute("INSERT OR REPLACE INTO channel_rtmp(channel,server,stream_key) VALUES(?,?,?)",
                    (channel, server, key))
        con.commit()

def get_rtmp(channel):
    with closing(db_connection()) as con:
        return con.execute("SELECT server,stream_key FROM channel_rtmp WHERE channel=?", (channel,)).fetchone()

def save_source(channel, source, kind):
    with closing(db_connection()) as con:
        con.execute("INSERT OR REPLACE INTO channel_source(channel,source,kind) VALUES(?,?,?)",
                    (channel, source, kind))
        con.commit()

def get_source(channel):
    with closing(db_connection()) as con:
        return con.execute("SELECT source,kind FROM channel_source WHERE channel=?", (channel,)).fetchone()

def channel_buttons():
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=c)] for c in CHANNELS], resize_keyboard=True)

bot = Bot(BOT_TOKEN) if BOT_TOKEN else None
dp = Dispatcher(storage=MemoryStorage())

@dp.message(CommandStart())
async def start(message: Message):
    if not is_admin(message.from_user.id):
        return await message.answer("⛔ Bot kana owner fi admin qofaaf.")
    await message.answer(
        "⚽ Kalid Football Live Stream Bot\n\n"
        "1) Channel filadhu.\n2) RTMP Server URL fi Stream Key galchi.\n"
        "3) Video upload ykn M3U8 source hayyama qabu galchi.\n4) Start Live cuqaasi.\n\n"
        "⚠️ Stream Key iccitii dha; nama biraatti hin kennin.",
        reply_markup=keyboard()
    )

@dp.message(Command("id"))
async def my_id(message: Message):
    await message.answer(f"Telegram ID kee: {message.from_user.id}")

@dp.message(F.text == "📺 Select Channel")
async def select_channel(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    await state.clear()
    await message.answer("Channel filadhu:", reply_markup=channel_buttons())

@dp.message(StateFilter(None), F.text.in_(CHANNELS.keys()))
async def channel_selected(message: Message):
    if not is_admin(message.from_user.id): return
    selected_channel[message.from_user.id] = message.text
    await message.answer(f"✅ Channel filatame: {message.text}", reply_markup=keyboard())

@dp.message(F.text == "🔐 Set RTMP")
async def set_rtmp_start(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    await state.clear()
    await message.answer("Channel RTMP itti galchitu filadhu:", reply_markup=channel_buttons())
    await state.set_state(Setup.choose_rtmp_channel)

@dp.message(Setup.choose_rtmp_channel, F.text.in_(CHANNELS.keys()))
async def rtmp_channel(message: Message, state: FSMContext):
    await state.update_data(channel=message.text)
    await message.answer("Telegram irraa argatte Server URL galchi (rtmp:// ykn rtmps://).")
    await state.set_state(Setup.rtmp_server)

@dp.message(Setup.rtmp_server)
async def rtmp_server(message: Message, state: FSMContext):
    server = (message.text or "").strip()
    if not server.startswith(("rtmp://", "rtmps://")):
        return await message.answer("❌ Server URL sirrii galchi; rtmp:// ykn rtmps:// jalqabi.")
    await state.update_data(server=server)
    await message.answer("Amma Stream Key galchi. Iccitii dha; nama biraatti hin kennin.")
    await state.set_state(Setup.rtmp_key)

@dp.message(Setup.rtmp_key)
async def rtmp_key(message: Message, state: FSMContext):
    data = await state.get_data()
    key = (message.text or "").strip()
    if not key: return await message.answer("Stream Key duwwaa ta'uu hin danda'u.")
    save_rtmp(data["channel"], data["server"], key)
    await state.clear()
    try: await message.delete()
    except Exception: pass
    await message.answer(f"✅ RTMP odeeffannoon {data['channel']} irratti kuufame.", reply_markup=keyboard())

@dp.message(F.text == "🔗 Add M3U8 Link")
async def add_link(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    await state.clear()
    await message.answer("Channel filadhu:", reply_markup=channel_buttons())
    await state.set_state(Setup.choose_source_channel)

@dp.message(Setup.choose_source_channel, F.text.in_(CHANNELS.keys()))
async def source_channel(message: Message, state: FSMContext):
    await state.update_data(channel=message.text)
    await message.answer("M3U8 playback URL (http:// ykn https://) galchi. Link hayyama tamsaasaa qabdu qofa fayyadami.")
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
    await state.clear()
    await message.answer("Video itti tamsaasuu barbaadduuf channel filadhu:", reply_markup=channel_buttons())
    await state.set_state(Setup.upload_channel)

@dp.message(Setup.upload_channel, F.text.in_(CHANNELS.keys()))
async def upload_channel(message: Message, state: FSMContext):
    await state.update_data(channel=message.text)
    await message.answer("Amma video MP4 kee asitti video ykn document ta'ee ergi.")

@dp.message(Setup.upload_channel, F.video | F.document)
async def upload_video(message: Message, state: FSMContext):
    if not bot: return await message.answer("❌ Bot token hin qophoofne.")
    data = await state.get_data()
    channel = data.get("channel")
    if not channel: return await message.answer("Dura channel filadhu.")
    media = message.video or message.document
    if message.document and not ((message.document.mime_type or "").startswith("video/") or
                                 (message.document.file_name or "").lower().endswith((".mp4", ".mov", ".mkv"))):
        return await message.answer("❌ Faayila video qofa ergi (MP4 filatama).")
    try:
        tg_file = await bot.get_file(media.file_id)
        suffix = Path(media.file_name or "upload.mp4").suffix if message.document else ".mp4"
        destination = MEDIA_DIR / f"{uuid.uuid4().hex}{suffix or '.mp4'}"
        await bot.download_file(tg_file.file_path, destination=destination)
        save_source(channel, str(destination), "file")
        await state.clear()
        await message.answer(f"✅ Video {channel} irratti qophaa'e.\nAmma 📺 Select Channel → channel kana filadhu → ▶️ Start Live.",
                             reply_markup=keyboard())
    except Exception:
        log.exception("Video download failed")
        await message.answer("❌ Video buufachuun hin milkoofne. Faayila MP4 xiqqaa yaali; Telegram Bot API irratti daangaan file download jiraachuu danda'a.")

async def stop_channel(channel):
    proc = stream_processes.get(channel)
    if proc and proc.poll() is None:
        proc.terminate()
        try: proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    stream_processes.pop(channel, None)
    handle = stream_log_files.pop(channel, None)
    if handle:
        try: handle.close()
        except Exception: pass

def last_log_lines(channel, count=14):
    path = LOG_DIR / f"{channel.lstrip('@')}.log"
    if not path.exists(): return "FFmpeg log hin jiru."
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        return "\n".join(lines[-count:])[-3500:] or "Log duwwaa dha."
    except Exception as exc:
        return f"Log dubbisuu hin dandeenye: {exc}"

@dp.message(F.text == "▶️ Start Live")
async def start_live(message: Message):
    if not is_admin(message.from_user.id): return
    channel = selected_channel.get(message.from_user.id)
    if not channel: return await message.answer("Dura 📺 Select Channel cuqaasiitii channel filadhu.")
    creds, source = get_rtmp(channel), get_source(channel)
    if not creds: return await message.answer(f"❌ {channel} RTMP hin qophoofne. 🔐 Set RTMP fayyadami.")
    if not source: return await message.answer(f"❌ {channel} source hin jiru. Video upload ykn M3U8 link galchi.")
    old = stream_processes.get(channel)
    if old and old.poll() is None:
        return await message.answer("⚠️ FFmpeg process duraanuu hojjechaa jira. 🧾 FFmpeg Logs ilaali.")

    server, key = creds
    src, kind = source
    output = server.rstrip("/") + "/" + key.lstrip("/")
    common = ["-map", "0:v:0?", "-map", "0:a:0?", "-c:v", "libx264",
              "-preset", "veryfast", "-pix_fmt", "yuv420p", "-tune", "zerolatency",
              "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-f", "flv", output]
    if kind == "file":
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "info", "-re",
               "-stream_loop", "-1", "-i", src] + common
    else:
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "info", "-re", "-i", src] + common

    log_path = LOG_DIR / f"{channel.lstrip('@')}.log"
    try:
        handle = open(log_path, "w", encoding="utf-8")
        handle.write("Starting FFmpeg...\n")
        handle.flush()
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT)
        stream_processes[channel] = proc
        stream_log_files[channel] = handle
        await asyncio.sleep(5)
        if proc.poll() is not None:
            details = last_log_lines(channel)
            stream_processes.pop(channel, None)
            stream_log_files.pop(channel, None)
            handle.close()
            return await message.answer(f"❌ FFmpeg battalameera. Exit code: {proc.returncode}\n\nLog dhumaa:\n<pre>{details}</pre>",
                                        parse_mode="HTML")
        await message.answer(f"🟡 FFmpeg process jalqabame: {channel}\nKun stream gara Telegram ga'e jechuu miti. Channel ilaali; yoo hin mul'anne 🧾 FFmpeg Logs ergi.",
                             reply_markup=keyboard())
    except FileNotFoundError:
        await message.answer("❌ FFmpeg hin argamne. Dockerfile keessatti FFmpeg install ta'uu mirkaneessi.")
    except Exception:
        log.exception("FFmpeg start failed")
        await message.answer("❌ FFmpeg jalqabuu hin dandeenye. Render Logs ilaali.")

@dp.message(F.text == "⏹ Stop Live")
async def stop_live(message: Message):
    if not is_admin(message.from_user.id): return
    channel = selected_channel.get(message.from_user.id)
    if not channel: return await message.answer("Dura 📺 Select Channel filadhu.")
    await stop_channel(channel)
    await message.answer(f"⏹ FFmpeg dhaabbate: {channel}", reply_markup=keyboard())

@dp.message(F.text == "📊 Live Status")
async def status(message: Message):
    if not is_admin(message.from_user.id): return
    lines = []
    for channel in CHANNELS:
        proc = stream_processes.get(channel)
        running = bool(proc and proc.poll() is None)
        lines.append(f"{'🟡 PROCESS RUNNING' if running else '⚫ STOPPED'} — {channel}")
    await message.answer("\n".join(lines) + "\n\n🟡 jechuun FFmpeg hojjechaa jira; Telegram irratti mul'achuu isaa channel irraa mirkaneessi.",
                         reply_markup=keyboard())

@dp.message(F.text == "🧾 FFmpeg Logs")
async def ffmpeg_logs(message: Message):
    if not is_admin(message.from_user.id): return
    channel = selected_channel.get(message.from_user.id)
    if not channel: return await message.answer("Dura 📺 Select Channel filadhu.")
    proc = stream_processes.get(channel)
    if proc and proc.poll() is not None:
        stream_processes.pop(channel, None)
        handle = stream_log_files.pop(channel, None)
        if handle:
            try: handle.close()
            except Exception: pass
    details = last_log_lines(channel)
    await message.answer(f"🧾 FFmpeg log — {channel}\n<pre>{details}</pre>", parse_mode="HTML")

@dp.message()
async def fallback(message: Message):
    if not is_admin(message.from_user.id):
        return await message.answer("⛔ Access denied.")
    await message.answer("Menu keessaa button filadhu.", reply_markup=keyboard())

@asynccontextmanager
async def lifespan(app: FastAPI):
    if not BOT_TOKEN:
        log.error("BOT_TOKEN env var is missing; Telegram bot will not start.")
    else:
        task = asyncio.create_task(dp.start_polling(bot))
        app.state.polling_task = task
        log.info("Telegram bot polling started.")
    yield
    for channel in list(stream_processes):
        await stop_channel(channel)
    if bot:
        await dp.stop_polling()
        await bot.session.close()

app = FastAPI(title="Kalid Football Live Stream Bot", lifespan=lifespan)

@app.get("/")
async def health():
    return {"status": "ok", "service": "Kalid Football Live Stream Bot",
            "ffmpeg_processes": {c: bool(p and p.poll() is None) for c, p in stream_processes.items()}}
