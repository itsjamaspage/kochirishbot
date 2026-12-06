"""Entry point: python -m bot.main"""

from __future__ import annotations

import asyncio
import logging
import shutil
import socket
import sys

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand

from .cleanup import wipe_tmp
from .config import Settings
from .extract import NATIVE_THREADS, js_runtimes
from .handlers import Services, router
from .texts import t

log = logging.getLogger("bot")


async def set_commands(bot: Bot) -> None:
    for lang, code in (("en", None), ("ru", "ru"), ("uz", "uz")):
        await bot.set_my_commands(
            [
                BotCommand(command="start", description=t(lang, "cmd_start")),
                BotCommand(command="help", description=t(lang, "cmd_help")),
                BotCommand(command="song", description=t(lang, "cmd_song")),
            ],
            language_code=code,
        )


INSTANCE_PORT = 47613  # localhost only; just a "this bot is already running" marker


def single_instance_lock() -> socket.socket | None:
    """Two copies polling one token make Telegram reject both. Hold a local port
    while running; the OS frees it when the process ends, even after a crash."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", INSTANCE_PORT))
        sock.listen(1)
    except OSError:
        sock.close()
        return None
    return sock


def check_ffmpeg() -> bool:
    missing = [tool for tool in ("ffmpeg", "ffprobe") if shutil.which(tool) is None]
    if not missing:
        return True
    log.error(
        "%s not found on PATH. Videos need it to join picture and sound.\n"
        "  Windows: winget install ffmpeg, then CLOSE this window and open a new one.\n"
        "  Linux:   sudo apt install ffmpeg      macOS: brew install ffmpeg",
        " and ".join(missing),
    )
    return False


async def main() -> None:
    logging.basicConfig(
        stream=sys.stdout,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)

    lock = single_instance_lock()
    if lock is None:
        log.error("The bot is already running on this computer (maybe in another window). Not starting twice.")
        sys.exit(3)
    if not check_ffmpeg():
        sys.exit(1)
    if not js_runtimes():
        log.warning(
            "No JavaScript runtime found: many YouTube videos will fail. "
            'Run: pip install -U "yt-dlp[default,curl-cffi,deno]"'
        )

    settings = Settings()
    wipe_tmp(settings.tmp_dir)
    settings.cookies_dir.mkdir(parents=True, exist_ok=True)

    log.info(
        "limits: %s MB, %s s, %s req/min/user, %s concurrent; threads=%s; youtube js=%s; cookies: %s",
        settings.max_filesize_mb,
        settings.max_duration_sec,
        settings.rate_limit_per_min,
        settings.max_concurrent_downloads,
        "yt-dlp" if NATIVE_THREADS else "fallback",
        ",".join(js_runtimes()) or "none",
        [p for p in ("instagram", "x", "threads", "youtube") if settings.cookie_file(p)] or "none",
    )

    bot = Bot(settings.bot_token.get_secret_value())
    dp = Dispatcher(services=Services.from_settings(settings))
    dp.include_router(router)

    try:
        me = await bot.get_me()
        log.info("running as @%s", me.username)
        await set_commands(bot)
        await bot.delete_webhook(drop_pending_updates=False)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
