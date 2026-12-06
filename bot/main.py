"""Entry point: python -m bot.main"""

from __future__ import annotations

import asyncio
import logging
import shutil
import socket
import sys

from aiohttp import ClientSession, ClientTimeout, web
from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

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
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)  # Render health checks every 5 s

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
        if settings.webhook_url:
            await run_webhook(bot, dp, settings)
        else:
            await bot.delete_webhook(drop_pending_updates=False)
            await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()


WEBHOOK_PATH = "/telegram"
KEEPALIVE_EVERY = 10 * 60  # Render's free plan sleeps after 15 minutes without requests


async def health(request: web.Request) -> web.Response:
    return web.Response(text="ok")


def build_app(bot: Bot, dp: Dispatcher, settings: Settings) -> web.Application:
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=settings.webhook_secret).register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)
    return app


async def keep_awake(url: str) -> None:
    """Call our own public URL so the host sees traffic and doesn't put the bot to sleep.
    If it sleeps anyway (restart, deploy), Telegram's next webhook call wakes it."""
    async with ClientSession(timeout=ClientTimeout(total=30)) as session:
        while True:
            await asyncio.sleep(KEEPALIVE_EVERY)
            try:
                async with session.get(url) as resp:
                    await resp.read()
            except Exception as e:  # noqa: BLE001
                log.warning("keep-awake ping failed: %s", e)


async def run_webhook(bot: Bot, dp: Dispatcher, settings: Settings) -> None:
    runner = web.AppRunner(build_app(bot, dp, settings))
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", settings.port).start()
    await bot.set_webhook(
        settings.webhook_url + WEBHOOK_PATH,
        secret_token=settings.webhook_secret,
        allowed_updates=dp.resolve_used_update_types(),
        drop_pending_updates=False,
    )
    log.info("webhook mode: %s%s, listening on port %s", settings.webhook_url, WEBHOOK_PATH, settings.port)
    pinger = asyncio.create_task(keep_awake(settings.webhook_url + "/health"))
    try:
        await asyncio.Event().wait()  # run until the process is stopped
    finally:
        pinger.cancel()
        await runner.cleanup()  # webhook stays set, so Telegram can wake a sleeping instance


if __name__ == "__main__":
    asyncio.run(main())
