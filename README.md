# Telegram video converter (up to 20 seconds)

This version accepts videos up to 20 seconds, removes audio, preserves the full
duration and original aspect ratio, and returns an MP4 video in the chat.

**Important:** Telegram's official video-sticker format (VP9/WebM) has a maximum
duration of 3 seconds and a maximum size of 256 KB. A 12–20 second result cannot
be a genuine Telegram sticker under the official format rules. This project
therefore returns a regular video message, not a sticker.

## Requirements
- Python 3.10+
- FFmpeg and ffprobe available on PATH
- Bot token from @BotFather

## Run
1. Install FFmpeg.
2. `pip install -r requirements.txt`
3. Set `BOT_TOKEN`:
   - Linux/macOS: `export BOT_TOKEN="YOUR_TOKEN"`
   - Windows PowerShell: `$env:BOT_TOKEN="YOUR_TOKEN"`
4. Start: `python bot.py`

The bot uses long polling. Keep the computer/server running.
The standard hosted Telegram Bot API currently limits bot downloads to 20 MB.
