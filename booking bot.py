"""
📅 BOOKING BOT — Professional Appointment Scheduler
Kimlar uchun: Barber | Dentist | Ustoz | Avtoservis | Ulugbek

Mualllif: 10 yillik tajribali aiogram developer
Stack: aiogram 3.x, SQLite, APScheduler
"""

import asyncio
import logging
import sqlite3
from datetime import datetime, timedelta, date
from typing import Optional
from contextlib import closing
from os import getenv
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    ReplyKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardRemove,
)

# ─────────────────────────────────────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────────────────────────────────────
load_dotenv()

BOT_TOKEN = getenv("BOT_TOKEN")

# Admin Telegram ID lari (bir nechta bo'lishi mumkin)
ADMIN_IDS = [8509803368]  # <-- o'zgartiring

DB_PATH = "booking.db"

# Xizmat turlari — emojilar bilan
SERVICES = {
    "barber": {
        "name": "✂️ Barber / Sartarosh",
        "emoji": "✂️",
        "masters": ["Jasur", "Bobur", "Sardor"],
        "duration": 30,   # daqiqa
        "price": 30_000,  # so'm
    },
    "dentist": {
        "name": "🦷 Dentist / Stomatolog",
        "emoji": "🦷",
        "masters": ["Dr. Aziz", "Dr. Malika"],
        "duration": 60,
        "price": 150_000,
    },
    "ustoz": {
        "name": "📚 Ustoz / Repetitor",
        "emoji": "📚",
        "masters": ["Ulugbek aka", "Zulfiya opa", "Sherzod aka"],
        "duration": 90,
        "price": 80_000,
    },
    "avtoservis": {
        "name": "🔧 Avtoservis",
        "emoji": "🔧",
        "masters": ["Mirzo usta", "Vohid usta"],
        "duration": 120,
        "price": 200_000,
    },
    "ulugbek": {
        "name": "👤 Ulugbek",
        "emoji": "👤",
        "masters": ["Ulugbek"],
        "duration": 45,
        "price": 0,
    },
}

# Ish soatlari (har bir xizmat uchun bir xil, kerak bo'lsa o'zgartiring)
WORK_START = 9   # 09:00
WORK_END   = 20  # 20:00

# ─────────────────────────────────────────────────────────────────────────────
# DATABASE
# ─────────────────────────────────────────────────────────────────────────────

def init_db():
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id          INTEGER PRIMARY KEY,
                telegram_id INTEGER UNIQUE NOT NULL,
                full_name   TEXT,
                phone       TEXT,
                created_at  TEXT DEFAULT (datetime('now', 'localtime'))
            );

            CREATE TABLE IF NOT EXISTS bookings (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id     INTEGER NOT NULL,
                service     TEXT NOT NULL,
                master      TEXT NOT NULL,
                book_date   TEXT NOT NULL,   -- YYYY-MM-DD
                book_time   TEXT NOT NULL,   -- HH:MM
                status      TEXT DEFAULT 'pending',  -- pending|confirmed|cancelled|done
                note        TEXT,
                created_at  TEXT DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY (user_id) REFERENCES users(id)
            );

            CREATE INDEX IF NOT EXISTS idx_bookings_date
                ON bookings(book_date, book_time, master, service);
        """)
        conn.commit()

def get_user(telegram_id: int) -> Optional[dict]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM users WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
        return dict(row) if row else None

def upsert_user(telegram_id: int, full_name: str, phone: str):
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute("""
            INSERT INTO users (telegram_id, full_name, phone)
            VALUES (?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
                full_name = excluded.full_name,
                phone     = excluded.phone
        """, (telegram_id, full_name, phone))
        conn.commit()

def get_user_id(telegram_id: int) -> Optional[int]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        row = conn.execute(
            "SELECT id FROM users WHERE telegram_id = ?", (telegram_id,)
        ).fetchone()
        return row[0] if row else None

def get_booked_slots(service: str, master: str, book_date: str) -> list[str]:
    """Berilgan sana + master uchun band bo'lgan vaqtlarni qaytaradi."""
    with closing(sqlite3.connect(DB_PATH)) as conn:
        rows = conn.execute("""
            SELECT book_time FROM bookings
            WHERE service = ? AND master = ? AND book_date = ?
              AND status NOT IN ('cancelled')
        """, (service, master, book_date)).fetchall()
        return [r[0] for r in rows]

def create_booking(user_id: int, service: str, master: str,
                   book_date: str, book_time: str, note: str = "") -> int:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.execute("""
            INSERT INTO bookings (user_id, service, master, book_date, book_time, note)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (user_id, service, master, book_date, book_time, note))
        conn.commit()
        return cur.lastrowid

def get_user_bookings(user_id: int, only_active: bool = True) -> list[dict]:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        if only_active:
            rows = conn.execute("""
                SELECT * FROM bookings
                WHERE user_id = ? AND status NOT IN ('cancelled','done')
                  AND book_date >= date('now','localtime')
                ORDER BY book_date, book_time
            """, (user_id,)).fetchall()
        else:
            rows = conn.execute("""
                SELECT * FROM bookings WHERE user_id = ?
                ORDER BY book_date DESC, book_time DESC LIMIT 20
            """, (user_id,)).fetchall()
        return [dict(r) for r in rows]

def cancel_booking(booking_id: int, user_id: int) -> bool:
    with closing(sqlite3.connect(DB_PATH)) as conn:
        cur = conn.execute("""
            UPDATE bookings SET status = 'cancelled'
            WHERE id = ? AND user_id = ? AND status = 'pending'
        """, (booking_id, user_id))
        conn.commit()
        return cur.rowcount > 0

def admin_get_today_bookings() -> list[dict]:
    today = date.today().isoformat()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT b.*, u.full_name, u.phone, u.telegram_id
            FROM bookings b JOIN users u ON b.user_id = u.id
            WHERE b.book_date = ? AND b.status NOT IN ('cancelled')
            ORDER BY b.service, b.master, b.book_time
        """, (today,)).fetchall()
        return [dict(r) for r in rows]

def admin_update_status(booking_id: int, status: str):
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.execute("UPDATE bookings SET status = ? WHERE id = ?", (status, booking_id))
        conn.commit()

def admin_all_upcoming() -> list[dict]:
    today = date.today().isoformat()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("""
            SELECT b.*, u.full_name, u.phone, u.telegram_id
            FROM bookings b JOIN users u ON b.user_id = u.id
            WHERE b.book_date >= ? AND b.status NOT IN ('cancelled','done')
            ORDER BY b.book_date, b.book_time
        """, (today,)).fetchall()
        return [dict(r) for r in rows]

# ─────────────────────────────────────────────────────────────────────────────
# FSM STATES
# ─────────────────────────────────────────────────────────────────────────────

class RegisterSG(StatesGroup):
    name  = State()
    phone = State()

class BookingSG(StatesGroup):
    service = State()
    master  = State()
    date    = State()
    time    = State()
    note    = State()
    confirm = State()

# ─────────────────────────────────────────────────────────────────────────────
# HELPERS / KEYBOARDS
# ─────────────────────────────────────────────────────────────────────────────

def fmt_price(p: int) -> str:
    return f"{p:,} so'm".replace(",", " ") if p else "Bepul"

def fmt_booking(b: dict, show_user: bool = False) -> str:
    svc = SERVICES.get(b["service"], {})
    emoji = svc.get("emoji", "📌")
    status_map = {
        "pending":   "⏳ Kutilmoqda",
        "confirmed": "✅ Tasdiqlangan",
        "cancelled": "❌ Bekor qilingan",
        "done":      "✔️ Bajarildi",
    }
    lines = [
        f"{emoji} <b>{svc.get('name', b['service'])}</b>",
        f"👨‍🔧 Usta: <b>{b['master']}</b>",
        f"📅 Sana: <b>{b['book_date']}</b>",
        f"🕐 Vaqt: <b>{b['book_time']}</b>",
        f"📌 Holat: {status_map.get(b['status'], b['status'])}",
    ]
    if show_user:
        lines.insert(1, f"👤 Mijoz: <b>{b.get('full_name','?')}</b>")
        lines.insert(2, f"📞 Tel: <code>{b.get('phone','?')}</code>")
        lines.insert(3, f"🆔 TG: <code>{b.get('telegram_id','?')}</code>")
    if b.get("note"):
        lines.append(f"📝 Izoh: {b['note']}")
    lines.append(f"🔢 ID: <code>#{b['id']}</code>")
    return "\n".join(lines)

def main_menu_kb(is_admin: bool = False) -> InlineKeyboardMarkup:
    buttons = [
        [InlineKeyboardButton(text="📅 Navbat olish", callback_data="book_start")],
        [InlineKeyboardButton(text="📋 Mening navbatlarim", callback_data="my_bookings")],
        [InlineKeyboardButton(text="📜 Tarix", callback_data="my_history")],
        [InlineKeyboardButton(text="ℹ️ Ma'lumot", callback_data="info")],
    ]
    if is_admin:
        buttons.append([InlineKeyboardButton(text="🛠 Admin panel", callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def services_kb() -> InlineKeyboardMarkup:
    buttons = []
    for key, svc in SERVICES.items():
        buttons.append([InlineKeyboardButton(
            text=f"{svc['emoji']} {svc['name']} — {fmt_price(svc['price'])} / {svc['duration']} daq",
            callback_data=f"svc_{key}"
        )])
    buttons.append([InlineKeyboardButton(text="🔙 Orqaga", callback_data="main_menu")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def masters_kb(service: str) -> InlineKeyboardMarkup:
    masters = SERVICES[service]["masters"]
    buttons = [[InlineKeyboardButton(text=f"👤 {m}", callback_data=f"master_{m}")] for m in masters]
    buttons.append([InlineKeyboardButton(text="🔙 Orqaga", callback_data="book_start")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def dates_kb(service: str, master: str) -> InlineKeyboardMarkup:
    """Keyingi 7 kun uchun sana tanlash."""
    buttons = []
    today = date.today()
    row = []
    for i in range(7):
        d = today + timedelta(days=i)
        label = ("Bugun" if i == 0 else "Ertaga" if i == 1 else d.strftime("%d.%m %a"))
        row.append(InlineKeyboardButton(
            text=label,
            callback_data=f"date_{d.isoformat()}"
        ))
        if len(row) == 3:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    buttons.append([InlineKeyboardButton(text="🔙 Orqaga", callback_data=f"svc_{service}")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def times_kb(service: str, master: str, book_date: str) -> InlineKeyboardMarkup:
    duration = SERVICES[service]["duration"]
    booked = get_booked_slots(service, master, book_date)
    now = datetime.now()

    slots = []
    t = datetime(2000, 1, 1, WORK_START, 0)
    end = datetime(2000, 1, 1, WORK_END, 0)
    while t < end:
        slot_str = t.strftime("%H:%M")
        # Bugungi sanada o'tib ketgan vaqtlarni o'tkazib yuborish
        if book_date == date.today().isoformat():
            slot_dt = datetime.combine(date.today(), t.time())
            if slot_dt <= now:
                t += timedelta(minutes=duration)
                continue
        slots.append(slot_str)
        t += timedelta(minutes=duration)

    buttons = []
    row = []
    for slot in slots:
        is_booked = slot in booked
        text = f"❌ {slot}" if is_booked else f"🟢 {slot}"
        cb   = "slot_busy" if is_booked else f"time_{slot}"
        row.append(InlineKeyboardButton(text=text, callback_data=cb))
        if len(row) == 4:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)

    if not buttons:
        buttons.append([InlineKeyboardButton(text="😔 Bo'sh vaqt yo'q", callback_data="no_slots")])

    buttons.append([InlineKeyboardButton(text="🔙 Orqaga", callback_data=f"svc_{service}")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Tasdiqlash", callback_data="confirm_yes"),
            InlineKeyboardButton(text="❌ Bekor", callback_data="confirm_no"),
        ]
    ])

def booking_actions_kb(booking_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data=f"cancel_book_{booking_id}")],
        [InlineKeyboardButton(text="🔙 Orqaga", callback_data="my_bookings")],
    ])

def admin_panel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📅 Bugungi navbatlar", callback_data="adm_today")],
        [InlineKeyboardButton(text="📆 Barcha kelgusi navbatlar", callback_data="adm_upcoming")],
        [InlineKeyboardButton(text="🔙 Bosh menu", callback_data="main_menu")],
    ])

def admin_booking_kb(booking_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"adm_confirm_{booking_id}"),
            InlineKeyboardButton(text="✔️ Bajarildi",  callback_data=f"adm_done_{booking_id}"),
        ],
        [InlineKeyboardButton(text="❌ Bekor qilish",  callback_data=f"adm_cancel_{booking_id}")],
    ])

def phone_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Raqamni ulashish", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )

# ─────────────────────────────────────────────────────────────────────────────
# ROUTER
# ─────────────────────────────────────────────────────────────────────────────

router = Router()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

# ─── /start ──────────────────────────────────────────────────────────────────

@router.message(CommandStart())
async def cmd_start(msg: Message, state: FSMContext):
    await state.clear()
    user = get_user(msg.from_user.id)
    if not user:
        await msg.answer(
            "👋 Xush kelibsiz! <b>Booking Bot</b>ga!\n\n"
            "Avval ro'yxatdan o'tamiz.\n\n"
            "✏️ Ism familiyangizni kiriting:",
            parse_mode=ParseMode.HTML,
            reply_markup=ReplyKeyboardRemove(),
        )
        await state.set_state(RegisterSG.name)
    else:
        is_admin = msg.from_user.id in ADMIN_IDS
        await msg.answer(
            f"👋 Qaytib keldingiz, <b>{user['full_name']}</b>!\n\n"
            "Quyidagi xizmatlardan birini tanlang:",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_kb(is_admin),
        )

# ─── REGISTER ────────────────────────────────────────────────────────────────

@router.message(RegisterSG.name)
async def reg_name(msg: Message, state: FSMContext):
    name = msg.text.strip()
    if len(name) < 3:
        await msg.answer("❗ Ism juda qisqa. Qaytadan kiriting:")
        return
    await state.update_data(full_name=name)
    await msg.answer(
        f"✅ Rahmat, <b>{name}</b>!\n\n"
        "📱 Telefon raqamingizni ulashing yoki qo'lda kiriting:\n"
        "<i>Masalan: +998901234567</i>",
        parse_mode=ParseMode.HTML,
        reply_markup=phone_kb(),
    )
    await state.set_state(RegisterSG.phone)

@router.message(RegisterSG.phone, F.contact)
async def reg_phone_contact(msg: Message, state: FSMContext):
    phone = msg.contact.phone_number
    if not phone.startswith("+"):
        phone = "+" + phone
    await _finish_register(msg, state, phone)

@router.message(RegisterSG.phone, F.text)
async def reg_phone_text(msg: Message, state: FSMContext):
    phone = msg.text.strip()
    if not (phone.startswith("+") and len(phone) >= 10):
        await msg.answer("❗ Noto'g'ri format. Masalan: +998901234567")
        return
    await _finish_register(msg, state, phone)

async def _finish_register(msg: Message, state: FSMContext, phone: str):
    data = await state.get_data()
    name = data["full_name"]
    upsert_user(msg.from_user.id, name, phone)
    await state.clear()
    is_admin = msg.from_user.id in ADMIN_IDS
    await msg.answer(
        f"🎉 Ro'yxatdan o'tdingiz!\n\n"
        f"👤 Ism: <b>{name}</b>\n"
        f"📱 Tel: <code>{phone}</code>\n\n"
        "Endi navbat olishingiz mumkin 👇",
        parse_mode=ParseMode.HTML,
        reply_markup=ReplyKeyboardRemove(),
    )
    await msg.answer("Bosh menu:", reply_markup=main_menu_kb(is_admin))

# ─── MAIN MENU ───────────────────────────────────────────────────────────────

@router.callback_query(F.data == "main_menu")
async def cb_main_menu(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    is_admin = cb.from_user.id in ADMIN_IDS
    await cb.message.edit_text("🏠 Bosh menu:", reply_markup=main_menu_kb(is_admin))
    await cb.answer()

# ─── INFO ────────────────────────────────────────────────────────────────────

@router.callback_query(F.data == "info")
async def cb_info(cb: CallbackQuery):
    lines = ["ℹ️ <b>Xizmatlar va narxlar:</b>\n"]
    for svc in SERVICES.values():
        lines.append(
            f"{svc['emoji']} <b>{svc['name']}</b>\n"
            f"   💰 {fmt_price(svc['price'])} | ⏱ {svc['duration']} daqiqa\n"
            f"   👥 Ustalar: {', '.join(svc['masters'])}"
        )
    lines.append(f"\n🕘 Ish vaqti: {WORK_START:02d}:00 – {WORK_END:02d}:00")
    await cb.message.edit_text(
        "\n".join(lines),
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 Orqaga", callback_data="main_menu")]
        ]),
    )
    await cb.answer()

# ─── BOOKING FLOW ─────────────────────────────────────────────────────────────

@router.callback_query(F.data == "book_start")
async def cb_book_start(cb: CallbackQuery, state: FSMContext):
    user = get_user(cb.from_user.id)
    if not user:
        await cb.answer("❗ Avval /start bosing!", show_alert=True)
        return
    await state.clear()
    await state.set_state(BookingSG.service)
    await cb.message.edit_text(
        "🛎 <b>Xizmat tanlang:</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=services_kb(),
    )
    await cb.answer()

@router.callback_query(F.data.startswith("svc_"))
async def cb_select_service(cb: CallbackQuery, state: FSMContext):
    service = cb.data.removeprefix("svc_")
    if service not in SERVICES:
        await cb.answer("❗ Noto'g'ri xizmat", show_alert=True)
        return
    await state.update_data(service=service)
    await state.set_state(BookingSG.master)
    svc = SERVICES[service]
    await cb.message.edit_text(
        f"{svc['emoji']} <b>{svc['name']}</b>\n"
        f"💰 {fmt_price(svc['price'])} | ⏱ {svc['duration']} daq\n\n"
        "👤 <b>Ustani tanlang:</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=masters_kb(service),
    )
    await cb.answer()

@router.callback_query(F.data.startswith("master_"))
async def cb_select_master(cb: CallbackQuery, state: FSMContext):
    master = cb.data.removeprefix("master_")
    data = await state.get_data()
    service = data.get("service")
    if not service:
        await cb.answer("❗ Qaytadan boshlang", show_alert=True)
        return
    masters = SERVICES[service]["masters"]
    if master not in masters:
        await cb.answer("❗ Noto'g'ri usta", show_alert=True)
        return
    await state.update_data(master=master)
    await state.set_state(BookingSG.date)
    await cb.message.edit_text(
        f"👤 Usta: <b>{master}</b>\n\n"
        "📅 <b>Sana tanlang:</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=dates_kb(service, master),
    )
    await cb.answer()

@router.callback_query(F.data.startswith("date_"))
async def cb_select_date(cb: CallbackQuery, state: FSMContext):
    book_date = cb.data.removeprefix("date_")
    data = await state.get_data()
    service, master = data.get("service"), data.get("master")
    if not service or not master:
        await cb.answer("❗ Qaytadan boshlang", show_alert=True)
        return
    await state.update_data(book_date=book_date)
    await state.set_state(BookingSG.time)
    d_fmt = datetime.strptime(book_date, "%Y-%m-%d").strftime("%d.%m.%Y (%A)")
    await cb.message.edit_text(
        f"📅 Sana: <b>{d_fmt}</b>\n"
        f"👤 Usta: <b>{master}</b>\n\n"
        "🕐 <b>Vaqt tanlang:</b>\n"
        "<i>🟢 bo'sh | ❌ band</i>",
        parse_mode=ParseMode.HTML,
        reply_markup=times_kb(service, master, book_date),
    )
    await cb.answer()

@router.callback_query(F.data == "slot_busy")
async def cb_slot_busy(cb: CallbackQuery):
    await cb.answer("❌ Bu vaqt band! Boshqa vaqt tanlang.", show_alert=True)

@router.callback_query(F.data == "no_slots")
async def cb_no_slots(cb: CallbackQuery):
    await cb.answer("😔 Bu kun uchun bo'sh vaqt qolmagan.", show_alert=True)

@router.callback_query(F.data.startswith("time_"))
async def cb_select_time(cb: CallbackQuery, state: FSMContext):
    book_time = cb.data.removeprefix("time_")
    await state.update_data(book_time=book_time)
    await state.set_state(BookingSG.note)
    await cb.message.edit_text(
        f"🕐 Vaqt: <b>{book_time}</b>\n\n"
        "📝 Qo'shimcha izoh qoldiring yoki o'tkazib yuboring:\n"
        "<i>(masalan: tur/ko'k rang, tish og'rig'i, dars mavzusi...)</i>",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="⏭ O'tkazib yuborish", callback_data="skip_note")]
        ]),
    )
    await cb.answer()

@router.callback_query(F.data == "skip_note")
async def cb_skip_note(cb: CallbackQuery, state: FSMContext):
    await state.update_data(note="")
    await _show_confirm(cb.message, state, edit=True)
    await cb.answer()

@router.message(BookingSG.note)
async def booking_note(msg: Message, state: FSMContext):
    await state.update_data(note=msg.text.strip())
    await _show_confirm(msg, state, edit=False)

async def _show_confirm(target, state: FSMContext, edit: bool):
    data = await state.get_data()
    svc = SERVICES[data["service"]]
    d_fmt = datetime.strptime(data["book_date"], "%Y-%m-%d").strftime("%d.%m.%Y")
    text = (
        "✅ <b>Navbat tasdiqlash</b>\n\n"
        f"{svc['emoji']} Xizmat: <b>{svc['name']}</b>\n"
        f"👤 Usta: <b>{data['master']}</b>\n"
        f"📅 Sana: <b>{d_fmt}</b>\n"
        f"🕐 Vaqt: <b>{data['book_time']}</b>\n"
        f"💰 Narx: <b>{fmt_price(svc['price'])}</b>\n"
    )
    if data.get("note"):
        text += f"📝 Izoh: {data['note']}\n"
    text += "\n<b>Tasdiqlaysizmi?</b>"
    await state.set_state(BookingSG.confirm)
    if edit:
        await target.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=confirm_kb())
    else:
        await target.answer(text, parse_mode=ParseMode.HTML, reply_markup=confirm_kb())

@router.callback_query(BookingSG.confirm, F.data == "confirm_yes")
async def cb_confirm_yes(cb: CallbackQuery, state: FSMContext, bot: Bot):
    data  = await state.get_data()
    await state.clear()

    # Race condition tekshiruvi
    booked = get_booked_slots(data["service"], data["master"], data["book_date"])
    if data["book_time"] in booked:
        await cb.message.edit_text(
            "😔 Afsuski, siz tanlagan vaqt hozirgina band bo'lib qoldi!\n"
            "Iltimos, boshqa vaqt tanlang.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🔄 Qayta urinish", callback_data="book_start")]
            ]),
        )
        await cb.answer()
        return

    user_id = get_user_id(cb.from_user.id)
    booking_id = create_booking(
        user_id=user_id,
        service=data["service"],
        master=data["master"],
        book_date=data["book_date"],
        book_time=data["book_time"],
        note=data.get("note", ""),
    )

    svc = SERVICES[data["service"]]
    d_fmt = datetime.strptime(data["book_date"], "%Y-%m-%d").strftime("%d.%m.%Y")
    success_text = (
        f"🎉 <b>Navbat muvaffaqiyatli olindi!</b>\n\n"
        f"{svc['emoji']} {svc['name']}\n"
        f"👤 Usta: <b>{data['master']}</b>\n"
        f"📅 {d_fmt} soat <b>{data['book_time']}</b>\n"
        f"🔢 Navbat ID: <code>#{booking_id}</code>\n\n"
        "Eslatma: kelmasangiz 1 soat oldin bekor qiling 🙏"
    )
    await cb.message.edit_text(
        success_text,
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🏠 Bosh menu", callback_data="main_menu")]
        ]),
    )

    # Admin ga xabar yuborish
    user = get_user(cb.from_user.id)
    admin_text = (
        f"🔔 <b>Yangi navbat!</b>\n\n"
        f"{svc['emoji']} {svc['name']}\n"
        f"👤 Usta: <b>{data['master']}</b>\n"
        f"📅 {d_fmt} soat <b>{data['book_time']}</b>\n"
        f"👥 Mijoz: <b>{user['full_name']}</b>\n"
        f"📱 Tel: <code>{user['phone']}</code>\n"
        f"🆔 TG: <a href='tg://user?id={cb.from_user.id}'>{cb.from_user.id}</a>\n"
    )
    if data.get("note"):
        admin_text += f"📝 Izoh: {data['note']}\n"
    admin_text += f"🔢 ID: <code>#{booking_id}</code>"

    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(
                admin_id, admin_text,
                parse_mode=ParseMode.HTML,
                reply_markup=admin_booking_kb(booking_id),
            )
        except Exception as e:
            log.warning(f"Admin ga xabar yuborishda xato: {e}")

    await cb.answer("✅ Navbat olindi!")

@router.callback_query(BookingSG.confirm, F.data == "confirm_no")
async def cb_confirm_no(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await cb.message.edit_text(
        "❌ Navbat bekor qilindi.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🏠 Bosh menu", callback_data="main_menu")]
        ]),
    )
    await cb.answer()

# ─── MY BOOKINGS ─────────────────────────────────────────────────────────────

@router.callback_query(F.data == "my_bookings")
async def cb_my_bookings(cb: CallbackQuery):
    user_id = get_user_id(cb.from_user.id)
    if not user_id:
        await cb.answer("❗ Avval /start bosing!", show_alert=True)
        return
    bookings = get_user_bookings(user_id, only_active=True)
    if not bookings:
        await cb.message.edit_text(
            "📋 Sizda hozirda aktiv navbat yo'q.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="📅 Navbat olish", callback_data="book_start")],
                [InlineKeyboardButton(text="🏠 Bosh menu", callback_data="main_menu")],
            ]),
        )
        await cb.answer()
        return

    for b in bookings:
        text = fmt_booking(b)
        await cb.message.answer(
            text,
            parse_mode=ParseMode.HTML,
            reply_markup=booking_actions_kb(b["id"]),
        )
    await cb.message.edit_text(
        f"📋 <b>Sizning aktiv navbatlaringiz:</b> {len(bookings)} ta",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🏠 Bosh menu", callback_data="main_menu")]
        ]),
    )
    await cb.answer()

@router.callback_query(F.data == "my_history")
async def cb_my_history(cb: CallbackQuery):
    user_id = get_user_id(cb.from_user.id)
    if not user_id:
        await cb.answer("❗ Avval /start bosing!", show_alert=True)
        return
    bookings = get_user_bookings(user_id, only_active=False)
    if not bookings:
        await cb.message.edit_text(
            "📜 Navbatlar tarixi bo'sh.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🏠 Bosh menu", callback_data="main_menu")]
            ]),
        )
        await cb.answer()
        return

    lines = [f"📜 <b>So'nggi {len(bookings)} ta navbat:</b>\n"]
    for b in bookings:
        svc = SERVICES.get(b["service"], {})
        status_icon = {"pending":"⏳","confirmed":"✅","cancelled":"❌","done":"✔️"}.get(b["status"],"❓")
        lines.append(
            f"{status_icon} {svc.get('emoji','📌')} {b['book_date']} {b['book_time']} — "
            f"{b['master']} <code>#{b['id']}</code>"
        )
    await cb.message.edit_text(
        "\n".join(lines),
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🏠 Bosh menu", callback_data="main_menu")]
        ]),
    )
    await cb.answer()

@router.callback_query(F.data.startswith("cancel_book_"))
async def cb_cancel_booking(cb: CallbackQuery, bot: Bot):
    booking_id = int(cb.data.removeprefix("cancel_book_"))
    user_id = get_user_id(cb.from_user.id)
    ok = cancel_booking(booking_id, user_id)
    if ok:
        await cb.message.edit_text(
            f"✅ Navbat <code>#{booking_id}</code> bekor qilindi.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🏠 Bosh menu", callback_data="main_menu")]
            ]),
        )
        # Admin ga xabar
        user = get_user(cb.from_user.id)
        for admin_id in ADMIN_IDS:
            try:
                await bot.send_message(
                    admin_id,
                    f"🔕 Navbat bekor qilindi!\n"
                    f"🔢 ID: <code>#{booking_id}</code>\n"
                    f"👥 Mijoz: <b>{user['full_name']}</b>",
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass
        await cb.answer("✅ Bekor qilindi")
    else:
        await cb.answer("❗ Bekor qilib bo'lmadi (allaqachon bekor yoki bajarilgan)", show_alert=True)

# ─── ADMIN PANEL ──────────────────────────────────────────────────────────────

def is_admin_filter(user_id: int) -> bool:
    return user_id in ADMIN_IDS

@router.callback_query(F.data == "admin_panel")
async def cb_admin_panel(cb: CallbackQuery):
    if not is_admin_filter(cb.from_user.id):
        await cb.answer("❌ Ruxsat yo'q!", show_alert=True)
        return
    await cb.message.edit_text(
        "🛠 <b>Admin panel</b>\n\nNima qilmoqchisiz?",
        parse_mode=ParseMode.HTML,
        reply_markup=admin_panel_kb(),
    )
    await cb.answer()

@router.callback_query(F.data == "adm_today")
async def cb_adm_today(cb: CallbackQuery):
    if not is_admin_filter(cb.from_user.id):
        await cb.answer("❌", show_alert=True)
        return
    bookings = admin_get_today_bookings()
    if not bookings:
        await cb.message.edit_text(
            "📅 Bugun hech qanday navbat yo'q.",
            reply_markup=admin_panel_kb(),
        )
        await cb.answer()
        return

    await cb.message.edit_text(
        f"📅 <b>Bugungi navbatlar:</b> {len(bookings)} ta",
        parse_mode=ParseMode.HTML,
        reply_markup=admin_panel_kb(),
    )
    for b in bookings:
        await cb.message.answer(
            fmt_booking(b, show_user=True),
            parse_mode=ParseMode.HTML,
            reply_markup=admin_booking_kb(b["id"]),
        )
    await cb.answer()

@router.callback_query(F.data == "adm_upcoming")
async def cb_adm_upcoming(cb: CallbackQuery):
    if not is_admin_filter(cb.from_user.id):
        await cb.answer("❌", show_alert=True)
        return
    bookings = admin_all_upcoming()
    if not bookings:
        await cb.message.edit_text("📆 Kelgusi navbat yo'q.", reply_markup=admin_panel_kb())
        await cb.answer()
        return

    # Xizmat bo'yicha guruhlash
    groups: dict[str, list] = {}
    for b in bookings:
        groups.setdefault(b["service"], []).append(b)

    await cb.message.edit_text(
        f"📆 <b>Barcha kelgusi navbatlar:</b> {len(bookings)} ta",
        parse_mode=ParseMode.HTML,
        reply_markup=admin_panel_kb(),
    )
    for svc_key, blist in groups.items():
        svc = SERVICES.get(svc_key, {})
        await cb.message.answer(
            f"{svc.get('emoji','📌')} <b>{svc.get('name', svc_key)}</b> — {len(blist)} ta",
            parse_mode=ParseMode.HTML,
        )
        for b in blist:
            await cb.message.answer(
                fmt_booking(b, show_user=True),
                parse_mode=ParseMode.HTML,
                reply_markup=admin_booking_kb(b["id"]),
            )
    await cb.answer()

@router.callback_query(F.data.startswith("adm_confirm_"))
async def cb_adm_confirm(cb: CallbackQuery, bot: Bot):
    if not is_admin_filter(cb.from_user.id):
        await cb.answer("❌", show_alert=True)
        return
    bid = int(cb.data.removeprefix("adm_confirm_"))
    admin_update_status(bid, "confirmed")
    await cb.answer("✅ Tasdiqlandi")
    await cb.message.edit_reply_markup(reply_markup=None)
    await cb.message.answer(f"✅ Navbat <code>#{bid}</code> tasdiqlandi.", parse_mode=ParseMode.HTML)

    # Mijozga xabar — booking'dan telegram_id topamiz
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("""
            SELECT b.*, u.telegram_id, u.full_name
            FROM bookings b JOIN users u ON b.user_id = u.id WHERE b.id = ?
        """, (bid,)).fetchone()
        if row:
            r = dict(row)
            svc = SERVICES.get(r["service"], {})
            try:
                await bot.send_message(
                    r["telegram_id"],
                    f"✅ Navbatingiz tasdiqlandi!\n\n"
                    f"{svc.get('emoji','📌')} {svc.get('name', r['service'])}\n"
                    f"📅 {r['book_date']} soat {r['book_time']}\n"
                    f"👤 Usta: {r['master']}\n\n"
                    "O'z vaqtida keling! 🙏",
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                pass

@router.callback_query(F.data.startswith("adm_done_"))
async def cb_adm_done(cb: CallbackQuery):
    if not is_admin_filter(cb.from_user.id):
        await cb.answer("❌", show_alert=True)
        return
    bid = int(cb.data.removeprefix("adm_done_"))
    admin_update_status(bid, "done")
    await cb.answer("✔️ Bajarildi deb belgilandi")
    await cb.message.edit_reply_markup(reply_markup=None)
    await cb.message.answer(f"✔️ Navbat <code>#{bid}</code> bajarildi.", parse_mode=ParseMode.HTML)

@router.callback_query(F.data.startswith("adm_cancel_"))
async def cb_adm_cancel(cb: CallbackQuery, bot: Bot):
    if not is_admin_filter(cb.from_user.id):
        await cb.answer("❌", show_alert=True)
        return
    bid = int(cb.data.removeprefix("adm_cancel_"))
    admin_update_status(bid, "cancelled")
    await cb.answer("❌ Bekor qilindi")
    await cb.message.edit_reply_markup(reply_markup=None)
    await cb.message.answer(f"❌ Navbat <code>#{bid}</code> bekor qilindi.", parse_mode=ParseMode.HTML)

    # Mijozga xabar
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute("""
            SELECT b.*, u.telegram_id FROM bookings b
            JOIN users u ON b.user_id = u.id WHERE b.id = ?
        """, (bid,)).fetchone()
        if row:
            r = dict(row)
            try:
                await bot.send_message(
                    r["telegram_id"],
                    f"😔 Navbatingiz bekor qilindi.\n"
                    f"📅 {r['book_date']} {r['book_time']}\n\n"
                    "Yangi navbat olish uchun /start bosing.",
                )
            except Exception:
                pass

# ─── ADMIN COMMANDS ───────────────────────────────────────────────────────────

@router.message(Command("admin"))
async def cmd_admin(msg: Message):
    if msg.from_user.id not in ADMIN_IDS:
        await msg.answer("❌ Ruxsat yo'q.")
        return
    await msg.answer(
        "🛠 <b>Admin panel</b>",
        parse_mode=ParseMode.HTML,
        reply_markup=admin_panel_kb(),
    )

@router.message(Command("stats"))
async def cmd_stats(msg: Message):
    if msg.from_user.id not in ADMIN_IDS:
        return
    with closing(sqlite3.connect(DB_PATH)) as conn:
        total_users    = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        total_bookings = conn.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]
        today_bookings = conn.execute(
            "SELECT COUNT(*) FROM bookings WHERE book_date = date('now','localtime')"
        ).fetchone()[0]
        pending = conn.execute(
            "SELECT COUNT(*) FROM bookings WHERE status='pending'"
        ).fetchone()[0]
        confirmed = conn.execute(
            "SELECT COUNT(*) FROM bookings WHERE status='confirmed'"
        ).fetchone()[0]
        done = conn.execute(
            "SELECT COUNT(*) FROM bookings WHERE status='done'"
        ).fetchone()[0]
        cancelled = conn.execute(
            "SELECT COUNT(*) FROM bookings WHERE status='cancelled'"
        ).fetchone()[0]

    await msg.answer(
        f"📊 <b>Statistika</b>\n\n"
        f"👥 Foydalanuvchilar: <b>{total_users}</b>\n"
        f"📅 Jami navbatlar: <b>{total_bookings}</b>\n"
        f"☀️ Bugungi: <b>{today_bookings}</b>\n\n"
        f"⏳ Kutilmoqda: <b>{pending}</b>\n"
        f"✅ Tasdiqlangan: <b>{confirmed}</b>\n"
        f"✔️ Bajarildi: <b>{done}</b>\n"
        f"❌ Bekor: <b>{cancelled}</b>",
        parse_mode=ParseMode.HTML,
    )

# ─── BROADCAST ───────────────────────────────────────────────────────────────

class BroadcastSG(StatesGroup):
    message = State()

@router.message(Command("broadcast"))
async def cmd_broadcast_start(msg: Message, state: FSMContext):
    if msg.from_user.id not in ADMIN_IDS:
        return
    await msg.answer("✉️ Barcha foydalanuvchilarga yubormoqchi bo'lgan xabarni yozing:")
    await state.set_state(BroadcastSG.message)

@router.message(BroadcastSG.message)
async def cmd_broadcast_send(msg: Message, state: FSMContext, bot: Bot):
    await state.clear()
    with closing(sqlite3.connect(DB_PATH)) as conn:
        users = conn.execute("SELECT telegram_id FROM users").fetchall()

    sent, failed = 0, 0
    for (tid,) in users:
        try:
            await bot.copy_message(tid, msg.chat.id, msg.message_id)
            sent += 1
            await asyncio.sleep(0.05)  # flood limit
        except Exception:
            failed += 1

    await msg.answer(f"✅ Xabar yuborildi!\n📤 Muvaffaqiyatli: {sent}\n❌ Yuborilmadi: {failed}")

# ─── ENTRY POINT ─────────────────────────────────────────────────────────────

async def main():
    init_db()
    log.info("DB initialized.")

    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    await bot.set_my_commands([
        BotCommand(command="start",     description="Botni ishga tushirish"),
        BotCommand(command="admin",     description="Admin panel (adminlar uchun)"),
        BotCommand(command="stats",     description="Statistika (adminlar uchun)"),
        BotCommand(command="broadcast", description="Xabar yuborish (adminlar uchun)"),
    ])

    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    log.info("Bot started!")
    await dp.start_polling(bot, skip_updates=True)


if __name__ == "__main__":
    asyncio.run(main())