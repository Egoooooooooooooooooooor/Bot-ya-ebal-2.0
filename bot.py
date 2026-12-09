import asyncio
import os
import struct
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

ALLOWED_USER_ID = 1619673884
MAX_INPUT_BYTES = 20 * 1024 * 1024
MAX_DURATION_SECONDS = 20
MAX_STICKER_BYTES = 256 * 1024


def read_vint(data: bytes, pos: int, keep_marker: bool = False):
    if pos >= len(data):
        raise ValueError("Unexpected end of EBML data")
    first = data[pos]
    mask = 0x80
    length = 1
    while length <= 8 and not (first & mask):
        mask >>= 1
        length += 1
    if length > 8 or pos + length > len(data):
        raise ValueError("Invalid EBML variable integer")
    value = first if keep_marker else first & (mask - 1)
    for byte in data[pos + 1:pos + length]:
        value = (value << 8) | byte
    return value, length


def patch_webm_duration(path: Path, advertised_seconds: float = 3.0) -> None:
    """Patch the EBML Segment/Info Duration field while leaving frame timestamps intact.

    This is the metadata workaround publicly described by fStikBot. Telegram does
    not officially support sticker durations above 3 seconds, so acceptance and
    playback of longer files are not guaranteed.
    """
    data = bytearray(path.read_bytes())
    segment_id = bytes.fromhex("18538067")
    info_id = bytes.fromhex("1549A966")
    duration_id = bytes.fromhex("4489")

    seg = data.find(segment_id)
    if seg < 0:
        raise ValueError("WebM Segment element not found")
    _, seg_id_len = read_vint(data, seg, keep_marker=True)
    seg_size, seg_size_len = read_vint(data, seg + seg_id_len)
    seg_data_start = seg + seg_id_len + seg_size_len
    seg_data_end = min(len(data), seg_data_start + seg_size)

    info = data.find(info_id, seg_data_start, seg_data_end)
    if info < 0:
        raise ValueError("WebM Info element not found")
    _, info_id_len = read_vint(data, info, keep_marker=True)
    info_size, info_size_len = read_vint(data, info + info_id_len)
    p = info + info_id_len + info_size_len
    info_end = min(seg_data_end, p + info_size)

    while p < info_end:
        element_id, id_len = read_vint(data, p, keep_marker=True)
        element_size, size_len = read_vint(data, p + id_len)
        value_start = p + id_len + size_len
        value_end = value_start + element_size
        if value_end > info_end:
            raise ValueError("Invalid WebM Info element")
        if element_id == int.from_bytes(duration_id, "big"):
            if element_size == 4:
                data[value_start:value_end] = struct.pack(">f", advertised_seconds)
            elif element_size == 8:
                data[value_start:value_end] = struct.pack(">d", advertised_seconds)
            else:
                raise ValueError("Unsupported WebM Duration field")
            path.write_bytes(data)
            return
        p = value_end
    raise ValueError("WebM Duration field not found")


async def run_process(*args: str) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    stdout, stderr = await proc.communicate()
    return proc.returncode, stdout, stderr


async def get_duration(source: Path) -> float:
    code, stdout, stderr = await run_process(
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(source)
    )
    if code != 0:
        raise RuntimeError(stderr.decode(errors="ignore")[-1200:])
    return float(stdout.decode().strip() or "0")


async def convert_to_sticker(source: Path, output: Path) -> None:
    # Fit the whole frame inside 512x512; the long side is 512 and the
    # original aspect ratio is preserved (no square crop, no stretching).
    filters = "scale='if(gte(iw,ih),512,-2)':'if(gte(iw,ih),-2,512)':flags=lanczos,fps=15"
    last_error = ""
    for bitrate in (75000, 55000, 40000):
        cmd = [
            "ffmpeg", "-y", "-i", str(source), "-t", str(MAX_DURATION_SECONDS),
            "-map", "0:v:0", "-an", "-sn", "-dn", "-vf", filters,
            "-c:v", "libvpx-vp9", "-deadline", "good", "-cpu-used", "5",
            "-b:v", str(bitrate), "-maxrate", str(bitrate + 15000),
            "-bufsize", str(bitrate * 2), "-pix_fmt", "yuv420p",
            "-row-mt", "1", "-threads", "2", "-f", "webm", str(output)
        ]
        code, _, stderr = await run_process(*cmd)
        if code != 0:
            last_error = stderr.decode(errors="ignore")[-1500:]
            continue
        if output.stat().st_size <= MAX_STICKER_BYTES:
            patch_webm_duration(output, 3.0)
            return
    raise RuntimeError(
        "Не удалось уложить стикер в 256 КБ. Попробуй более короткое или менее динамичное видео. "
        + last_error
    )


@dp.message(CommandStart())
async def start(message: Message):
    if message.from_user and message.from_user.id != ALLOWED_USER_ID:
        return
    await message.answer(
        "Отправь видео до 20 секунд. Я попробую сделать видеостикер WebM/VP9, "
        "сохранив исходные пропорции без квадратной обрезки. "
        "Длительность свыше 3 секунд использует экспериментальный обход метаданных "
        "и может не приниматься Telegram."
    )


@dp.message(F.video | F.document | F.animation)
async def handle_video(message: Message):
    if not message.from_user or message.from_user.id != ALLOWED_USER_ID:
        return

    file_obj = message.video or message.document or message.animation
    if message.document and not (message.document.mime_type or "").startswith("video/"):
        await message.answer("Отправь именно видеофайл.")
        return
    if file_obj.file_size and file_obj.file_size > MAX_INPUT_BYTES:
        await message.answer("Файл больше 20 МБ. Отправь видео меньшего размера.")
        return

    status = await message.answer("⏳ Делаю видеостикер…")
    await bot.send_chat_action(message.chat.id, ChatAction.TYPING)

    with tempfile.TemporaryDirectory() as temp_dir:
        source = Path(temp_dir) / "input_video"
        output = Path(temp_dir) / "sticker.webm"
        try:
            telegram_file = await bot.get_file(file_obj.file_id)
            await bot.download_file(telegram_file.file_path, destination=source)
            duration = await get_duration(source)
            if duration <= 0 or duration > MAX_DURATION_SECONDS + 0.15:
                await status.edit_text("Видео должно быть не длиннее 20 секунд.")
                return

            await convert_to_sticker(source, output)
            await message.answer_sticker(
                sticker=FSInputFile(output, filename="sticker.webm")
            )
            await status.delete()
        except Exception as exc:
            print(f"Sticker processing error: {exc}")
            await status.edit_text(
                "Не удалось отправить видеостикер. Возможно, Telegram отклонил ролик "
                "длиннее 3 секунд или файл не удалось сжать до 256 КБ. "
                "Попробуй короткое видео."
            )


@dp.message()
async def other_messages(message: Message):
    if message.from_user and message.from_user.id == ALLOWED_USER_ID:
        await message.answer("Отправь видео до 20 секунд 🙂")


async def main():
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
