"""/start, /help and link messages."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass, field

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import FSInputFile, Message, ReplyParameters
from aiogram.utils.chat_action import ChatActionSender

from . import errors
from .cleanup import new_workdir, remove
from .config import Settings
from .detect import Link, find_link
from .extract import VideoResult, fetch_video
from .limits import FailureStreak, FileIdCache, RateLimiter
from .texts import pick_lang, t

log = logging.getLogger(__name__)

CAPTION_MAX = 200
UPLOAD_TIMEOUT = 300  # seconds; a 49 MB upload on a home line can be slow


@dataclass
class Services:
    settings: Settings
    semaphore: asyncio.Semaphore
    rate: RateLimiter
    cache: FileIdCache = field(default_factory=lambda: FileIdCache(500))
    streak: FailureStreak = field(default_factory=lambda: FailureStreak(5))

    @classmethod
    def from_settings(cls, settings: Settings) -> Services:
        return cls(
            settings=settings,
            semaphore=asyncio.Semaphore(max(1, settings.max_concurrent_downloads)),
            rate=RateLimiter(settings.rate_limit_per_min, 60.0),
        )


router = Router(name="main")


def _lang(message: Message) -> str:
    return pick_lang(message.from_user.language_code if message.from_user else None)


def build_caption(author: str | None, link: Link) -> str:
    tail = f" · {link.platform_name}\n{link.url}"
    if author:
        room = CAPTION_MAX - len(tail)
        if len(author) > room:
            author = author[: max(room - 1, 0)] + "…"
        caption = author + tail
    else:
        caption = tail.removeprefix(" · ")
    return caption[:CAPTION_MAX]


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    await message.reply(t(_lang(message), "start"))


@router.message(Command("help"))
async def cmd_help(message: Message, services: Services) -> None:
    await message.reply(t(_lang(message), "help", limit=services.settings.max_filesize_mb))


async def _send_cached(bot: Bot, message: Message, kind: str, file_id: str, caption: str) -> None:
    reply = ReplyParameters(message_id=message.message_id, allow_sending_without_reply=True)
    if kind == "animation":
        await bot.send_animation(message.chat.id, file_id, caption=caption, reply_parameters=reply)
    elif kind == "document":
        await bot.send_document(message.chat.id, file_id, caption=caption, reply_parameters=reply)
    else:
        await bot.send_video(
            message.chat.id, file_id, caption=caption, supports_streaming=True, reply_parameters=reply
        )


async def _send_result(bot: Bot, message: Message, result: VideoResult, caption: str) -> tuple[str, str]:
    sent = await bot.send_video(
        chat_id=message.chat.id,
        video=FSInputFile(result.path, filename="video.mp4"),
        caption=caption,
        supports_streaming=True,
        width=result.width,
        height=result.height,
        duration=result.duration,
        thumbnail=FSInputFile(result.thumbnail) if result.thumbnail else None,
        reply_parameters=ReplyParameters(message_id=message.message_id, allow_sending_without_reply=True),
        request_timeout=UPLOAD_TIMEOUT,
    )
    # Telegram may store silent clips as animations; remember what it made.
    if sent.video:
        return "video", sent.video.file_id
    if sent.animation:
        return "animation", sent.animation.file_id
    if sent.document:
        return "document", sent.document.file_id
    raise errors.BotError(errors.EXTRACT_FAILED, "Telegram returned no media")


async def _notify_admin(bot: Bot, services: Services, platform: str) -> None:
    admin = services.settings.admin_id
    if not admin:
        return
    text = (
        f"⚠️ {platform}: {services.streak.threshold} failed downloads in a row.\n"
        'yt-dlp probably needs an update: pip install -U "yt-dlp[default,curl-cffi]"'
    )
    with suppress(TelegramAPIError):
        await bot.send_message(admin, text)


@router.message(F.text | F.caption)
async def on_message(message: Message, bot: Bot, services: Services) -> None:
    lang = _lang(message)
    link = find_link(message.text or message.caption)
    if link is None:
        if message.chat.type == ChatType.PRIVATE:
            await message.reply(t(lang, "unsupported_url"))
        return  # groups: stay silent

    user_id = message.from_user.id if message.from_user else message.chat.id
    key = (link.platform, link.post_id)

    cached = services.cache.get(key)
    if cached:
        kind, file_id, caption = cached
        try:
            await _send_cached(bot, message, kind, file_id, caption)
            log.info("cache hit %s %s user=%s", link.platform, link.post_id, user_id)
            return
        except TelegramBadRequest:
            log.warning("cached file_id rejected for %s, downloading again", key)
            services.cache.discard(key)

    if not services.rate.allow(user_id):
        await message.reply(t(lang, "rate_limited"))
        return

    log.info("request %s %s user=%s", link.platform, link.url, user_id)
    status = await message.reply(t(lang, "downloading"))
    workdir = None
    try:
        queued = services.semaphore.locked()
        if queued:
            with suppress(TelegramBadRequest):
                await status.edit_text(t(lang, "queued"))
        async with services.semaphore:
            if queued:
                with suppress(TelegramBadRequest):
                    await status.edit_text(t(lang, "downloading"))
            workdir = new_workdir(services.settings.tmp_dir)
            async with ChatActionSender.upload_video(bot=bot, chat_id=message.chat.id):
                result = await asyncio.to_thread(fetch_video, link, workdir, services.settings)
                caption = build_caption(result.author, link)
                kind, file_id = await _send_result(bot, message, result, caption)
        services.cache.put(key, (kind, file_id, caption))
        services.streak.success(link.platform)
        log.info("sent %s %s (%s)", link.platform, link.post_id, kind)
        with suppress(TelegramBadRequest):
            await status.delete()
    except Exception as exc:
        code = errors.map_exception(exc)
        log.error("failed %s %s -> %s", link.platform, link.url, code, exc_info=exc)
        with suppress(TelegramAPIError):
            await status.edit_text(t(lang, code))
        if code == errors.EXTRACT_FAILED and services.streak.failure(link.platform):
            await _notify_admin(bot, services, link.platform_name)
    finally:
        remove(workdir)
