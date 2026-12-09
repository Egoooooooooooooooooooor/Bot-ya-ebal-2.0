import asyncio
import os
import tempfile
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message, FSInputFile
from aiogram.enums import ChatAction

TOKEN = os.getenv("BOT_TOKEN")
if not TOKEN:
    raise RuntimeError("Set BOT_TOKEN environment variable.")

bot = Bot(TOKEN)
dp = Dispatcher()

# Telegram hosted Bot API currently allows bots to download files up to 20 MB.
MAX_INPUT_BYTES = 20 * 1024 * 1024
MAX_DURATION_SECONDS = 20


async def convert_video(source: Path, output: Path) -> None:
    """Keep full duration and aspect ratio; remove audio; encode MP4/H.264."""
    cmd = [
        "ffmpeg", "-y", "-i", str(source),
        "-t", str(MAX_DURATION_SECONDS),
        "-map", "0:v:0",
        "-an",
        # Keep original aspect ratio; only downscale if either side exceeds 1920.
        "-vf",
        "scale='min(1920,iw)':'min(1920,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "23",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        "-sn",
        str(output),
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        raise RuntimeError(stderr.decode(errors="ignore")[-2000:])


@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Привет! Отправь видео длительностью до 20 секунд. "
        "Я уберу звук, сохраню всю длительность и исходное соотношение сторон "
        "и верну обработанное видео.\n\n"
        "Важно: это будет видео в сообщении, а не настоящий стикер Telegram: "
        "у официальных видеостикеров ограничение — до 3 секунд."
    )


@dp.message(F.video | F.document)
async def handle_video(message: Message):
    file_obj = message.video or message.document
    if message.document and not (message.document.mime_type or "").startswith("video/"):
        await message.answer("Пожалуйста, отправь именно видеофайл.")
        return

    if file_obj.file_size and file_obj.file_size > MAX_INPUT_BYTES:
        await message.answer(
            "Файл больше 20 МБ. Через стандартный Telegram Bot API бот не сможет его скачать. "
            "Попробуй отправить видео меньшего размера."
        )
        return

    status = await message.answer("⏳ Обрабатываю видео…")
    await bot.send_chat_action(message.chat.id, ChatAction.TYPING)

    with tempfile.TemporaryDirectory() as temp_dir:
        source = Path(temp_dir) / "input_video"
        output = Path(temp_dir) / "result.mp4"

        try:
            telegram_file = await bot.get_file(file_obj.file_id)
            await bot.download_file(telegram_file.file_path, destination=source)

            # Check actual duration; reject rather than silently truncate.
            probe = await asyncio.create_subprocess_exec(
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(source),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout, _ = await probe.communicate()
            duration = float(stdout.decode().strip() or "0")
            if duration > MAX_DURATION_SECONDS + 0.15:
                await status.edit_text("Видео длиннее 20 секунд. Отправь ролик до 20 секунд.")
                return

            await convert_video(source, output)

            await message.answer_video(
                video=FSInputFile(output),
                caption="Готово! Сохранил длительность и пропорции исходного видео. "
                        "Это видеофайл, не стикер Telegram."
            )
            await status.delete()

        except Exception as exc:
            print(f"Processing error: {exc}")
            await status.edit_text(
                "Не получилось обработать видео. Проверь, что FFmpeg и ffprobe установлены, "
                "и попробуй другой ролик."
            )


@dp.message()
async def other_messages(message: Message):
    await message.answer("Отправь видео длительностью до 20 секунд 🙂")


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
