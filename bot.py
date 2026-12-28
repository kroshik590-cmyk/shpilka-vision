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
    FSInputFile,
)

from video import render_video


logging.basicConfig(level=logging.INFO)

router = Router()

DB_PATH = os.getenv("DB_PATH", "shpilka.db")
MAX_VIDEO_SIZE = 20 * 1024 * 1024
MAX_OUTPUT_SIZE = 49 * 1024 * 1024

sessions = {}


# ---------------- DATABASE ----------------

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

    match = re.fullmatch(
        r"""[\s"'«»“”‘’]*([0-9])[\s"'«»“”‘’]*""",
        caption
    )

    if not match:
        return None

    return int(match.group(1))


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


# ---------------- KEYBOARD ----------------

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
                    callback_data=f"toggle:{number}"
                )
            )

        buttons.append(row)

    buttons.append([
        InlineKeyboardButton(
            text="Очистить выбор",
            callback_data="clear"
        )
    ])

    buttons.append([
        InlineKeyboardButton(
            text="🎬 Создать видео",
            callback_data="create"
        )
    ])

    return InlineKeyboardMarkup(inline_keyboard=buttons)


# ---------------- CHANNEL ANIMATIONS ----------------

@router.channel_post(F.video)
async def channel_animation(message: Message):
    number = normalize_number(message.caption)

    if number is None:
        logging.warning("Видео в канале без номера 0–9")
        return

    save_animation(
        number,
        message.video.file_id,
        message.chat.id
    )

    logging.info("Сохранена анимация №%s", number)


# ---------------- START ----------------

@router.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "🎬 Добро пожаловать в Shpilka Vision!\n\n"
        "Отправь своё видео размером до 20 МБ.\n"
        "Затем выбери одну или несколько анимаций от 0 до 9.\n\n"
        "Нажми «Создать видео», и бот соберёт ролик."
    )


# ---------------- RECEIVE VIDEO ----------------

@router.message(F.video)
async def receive_video(message: Message, bot: Bot):
    video = message.video
    user_id = message.from_user.id

    old = sessions.get(user_id)

    if old and old.get("busy"):
        await message.answer(
            "Сейчас обрабатывается предыдущее видео. "
            "Дождись окончания монтажа."
        )
        return

    if video.file_size and video.file_size > MAX_VIDEO_SIZE:
        await message.answer(
            "Максимальный размер исходного видео — 20 МБ."
        )
        return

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

        logging.exception("Ошибка скачивания исходного видео")

        await message.answer(
            "Не удалось загрузить видео. Попробуй ещё раз."
        )
        return

    if old and old.get("path"):
        Path(old["path"]).unlink(missing_ok=True)

    sessions[user_id] = {
        "path": video_path,
        "selected": [],
        "busy": False
    }

    await message.answer(
        "Видео получено! ✅\n\n"
        "Выбери одну или несколько анимаций.\n"
        "Порядок выбора будет сохранён:",
        reply_markup=make_keyboard(user_id)
    )


# ---------------- SELECT ANIMATIONS ----------------

@router.callback_query(F.data.startswith("toggle:"))
async def toggle_animation(callback: CallbackQuery):
    user_id = callback.from_user.id

    if user_id not in sessions:
        await callback.answer(
            "Сначала отправь видео.",
            show_alert=True
        )
        return

    state = sessions[user_id]

    if state["busy"]:
        await callback.answer("Видео уже обрабатывается.")
        return

    number = int(callback.data.split(":")[1])
    selected = state["selected"]

    if number in selected:
        selected.remove(number)
    else:
        selected.append(number)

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

    if sessions[user_id]["busy"]:
        await callback.answer("Видео уже обрабатывается.")
        return

    sessions[user_id]["selected"].clear()

    await callback.message.edit_reply_markup(
        reply_markup=make_keyboard(user_id)
    )

    await callback.answer("Выбор очищен")


# ---------------- CREATE VIDEO ----------------

@router.callback_query(F.data == "create")
async def create_video(callback: CallbackQuery, bot: Bot):
    user_id = callback.from_user.id

    if user_id not in sessions:
        await callback.answer(
            "Сначала отправь видео.",
            show_alert=True
        )
        return

    state = sessions[user_id]

    if state["busy"]:
        await callback.answer("Монтаж уже запущен.")
        return

    selected = list(state["selected"])

    if not selected:
        await callback.answer(
            "Выбери хотя бы одну анимацию.",
            show_alert=True
        )
        return

    animation_ids = {}

    for number in selected:
        file_id = get_animation(number)

        if not file_id:
            await callback.answer(
                f"В канале ещё нет анимации №{number}.",
                show_alert=True
            )
            return

        animation_ids[number] = file_id

    state["busy"] = True

    await callback.answer("Начинаю монтаж!")

    status = await callback.message.answer(
        "⏳ Скачиваю анимации и собираю видео...\n"
        "Это может занять некоторое время."
    )

    try:
        with tempfile.TemporaryDirectory() as workdir:
            workdir = Path(workdir)

            animation_paths = []

            for number in selected:
                animation_path = workdir / f"animation_{number}.mp4"

                await bot.download(
                    animation_ids[number],
                    destination=str(animation_path)
                )

                animation_paths.append(str(animation_path))

            output_path = workdir / "shpilka_vision.mp4"

            await asyncio.to_thread(
                render_video,
                state["path"],
                animation_paths,
                str(output_path)
            )

            if not output_path.exists():
                raise RuntimeError("Результат не найден")

            if output_path.stat().st_size > MAX_OUTPUT_SIZE:
                await status.edit_text(
                    "Готовое видео получилось слишком большим "
                    "для отправки через бота. Попробуй более "
                    "короткое исходное видео."
                )
                return

            await status.edit_text(
                "✅ Монтаж завершён! Отправляю видео..."
            )

            await callback.message.answer_video(
                FSInputFile(str(output_path)),
                caption="🎬 Готово! Shpilka Vision"
            )

            await status.delete()

    except Exception:
        logging.exception("Ошибка создания видео")

        await status.edit_text(
            "Не удалось создать видео.\n"
            "Попробуй ещё раз. Если ошибка повторится, "
            "понадобятся журналы работы бота."
        )

    finally:
        state["busy"] = False


# ---------------- MAIN ----------------

async def main():
    init_db()

    token = os.getenv("BOT_TOKEN")

    if not token:
        raise RuntimeError("Не задан BOT_TOKEN")

    bot = Bot(token=token)

    dp = Dispatcher()
    dp.include_router(router)

    logging.info("Shpilka Vision запущен")

    await dp.start_polling(
        bot,
        allowed_updates=dp.resolve_used_update_types()
    )


if __name__ == "__main__":
    asyncio.run(main())
