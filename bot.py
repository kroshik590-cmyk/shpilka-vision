
import asyncio
import logging
import os
import re
import sqlite3
import tempfile
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

logging.basicConfig(level=logging.INFO)

router = Router()

DB_PATH = "shpilka.db"
MAX_VIDEO_SIZE = 20 * 1024 * 1024

sessions = {}


def init_db():
    with sqlite3.connect(DB_PATH) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS animations (
                number INTEGER PRIMARY KEY,
                file_id TEXT NOT NULL,
                channel_id TEXT NOT NULL
            )
        """)


def normalize_number(caption):
    if not caption:
        return None

    cleaned = re.sub(r"[^0-9]", "", caption.strip())

    if cleaned in [str(n) for n in range(10)]:
        return int(cleaned)

    return None


def save_animation(number, file_id, channel_id):
    with sqlite3.connect(DB_PATH) as db:
        db.execute(
            """
            INSERT OR REPLACE INTO animations
            (number, file_id, channel_id)
            VALUES (?, ?, ?)
            """,
            (number, file_id, str(channel_id))
        )


def get_animation(number):
    with sqlite3.connect(DB_PATH) as db:
        result = db.execute(
            "SELECT file_id FROM animations WHERE number = ?",
            (number,)
        ).fetchone()

    return result[0] if result else None


def make_keyboard(user_id):
    selected = sessions[user_id]["selected"]
    buttons = []

    for start in range(0, 10, 2):
        row = []

        for number in (start, start + 1):
            mark = "✅" if number in selected else "▫️"

            row.append(
                InlineKeyboardButton(
                    text=f"{mark} Анимация {number}",
                    callback_data=f"toggle:{number}",
                )
            )

        buttons.append(row)

    buttons.append([
        InlineKeyboardButton(
            text="Очистить выбор",
            callback_data="clear",
        )
    ])

    buttons.append([
        InlineKeyboardButton(
            text="🎬 Создать видео",
            callback_data="create",
        )
    ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


@router.channel_post(F.video)
async def channel_animation(message: Message):
    number = normalize_number(message.caption)

    if number is None:
        logging.warning("Публикация без номера 0–9")
        return

    save_animation(
        number,
        message.video.file_id,
        message.chat.id
    )

    logging.info("Сохранена анимация №%s", number)


@router.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "🎬 Добро пожаловать в Shpilka Vision!\n\n"
        "Отправь видео размером до 20 МБ.\n"
        "Выбери одну или несколько анимаций от 0 до 9.\n"
        "Нажми «Создать видео»."
    )


@router.message(F.video)
async def receive_video(message: Message, bot: Bot):
    video = message.video

    if video.file_size and video.file_size > MAX_VIDEO_SIZE:
        await message.answer("Максимальный размер видео — 20 МБ.")
        return

    user_id = message.from_user.id

    old = sessions.get(user_id)
    if old and old.get("path"):
        Path(old["path"]).unlink(missing_ok=True)

    temp = tempfile.NamedTemporaryFile(
        suffix=".mp4",
        delete=False
    )
    video_path = temp.name
    temp.close()

    try:
        await bot.download(
            video.file_id,
            destination=video_path
        )
    except Exception:
        Path(video_path).unlink(missing_ok=True)
        await message.answer("Не удалось загрузить видео. Попробуй ещё раз.")
        return

    sessions[user_id] = {
        "path": video_path,
        "selected": set(),
    }

    await message.answer(
        "Видео получено! ✅\n\n"
        "Выбери одну или несколько анимаций:",
        reply_markup=make_keyboard(user_id),
    )


@router.callback_query(F.data.startswith("toggle:"))
async def toggle_animation(callback: CallbackQuery):
    user_id = callback.from_user.id

    if user_id not in sessions:
        await callback.answer("Сначала отправь видео.", show_alert=True)
        return

    number = int(callback.data.split(":")[1])
    selected = sessions[user_id]["selected"]

    if number in selected:
        selected.remove(number)
    else:
        selected.add(number)

    await callback.message.edit_reply_markup(
        reply_markup=make_keyboard(user_id)
    )

    await callback.answer()


@router.callback_query(F.data == "clear")
async def clear_selection(callback: CallbackQuery):
    user_id = callback.from_user.id

    if user_id not in sessions:
        await callback.answer("Сначала отправь видео.")
        return

    sessions[user_id]["selected"].clear()

    await callback.message.edit_reply_markup(
        reply_markup=make_keyboard(user_id)
    )

    await callback.answer("Выбор очищен")


@router.callback_query(F.data == "create")
async def create_video(callback: CallbackQuery):
    user_id = callback.from_user.id

    if user_id not in sessions:
        await callback.answer("Сначала отправь видео.", show_alert=True)
        return

    selected = sorted(sessions[user_id]["selected"])

    if not selected:
        await callback.answer(
            "Выбери хотя бы одну анимацию.",
            show_alert=True
        )
        return

    missing = [
        number for number in selected
        if not get_animation(number)
    ]

    if missing:
        await callback.answer(
            "В канале ещё нет анимаций: "
            + ", ".join(map(str, missing)),
            show_alert=True
        )
        return

    await callback.answer()

    await callback.message.answer(
        "Анимации найдены: "
        + ", ".join(map(str, selected))
        + "\n\nСледующий этап — подключение видеосборки."
    )


async def main():
    init_db()

    token = os.getenv("BOT_TOKEN")
    if not token:
        raise RuntimeError("Не задан BOT_TOKEN")

    bot = Bot(token=token)
    dp = Dispatcher()
    dp.include_router(router)

    logging.info("Shpilka Vision запущен")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
