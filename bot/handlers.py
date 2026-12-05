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
from aiogram.types import FSInputFile, InputMediaPhoto, InputMediaVideo, Message, ReplyParameters
from aiogram.utils.chat_action import ChatActionSender

from . import errors
from .cleanup import new_workdir, remove
from .config import Settings
from .detect import Link, find_link, resolve_link
from .extract import MediaItem, MediaResult, fetch_media
from .limits import FailureStreak, FileIdCache, RateLimiter
from .texts import pick_lang, t

log = logging.getLogger(__name__)

CAPTION_MAX = 200
ALBUM_MAX = 10  # Telegram media groups hold 2-10 items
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
    await message.reply(t(
        _lang(message), "help",
        limit=services.settings.max_filesize_mb,
        minutes=services.settings.max_duration_sec // 60,
    ))


# A "source" is either a freshly downloaded MediaItem or a cached (kind, file_id).
Source = MediaItem | tuple[str, str]


def _file_of(msg: Message) -> tuple[str, str]:
    if msg.photo:
        return "photo", msg.photo[-1].file_id
    if msg.video:
        return "video", msg.video.file_id
    # Telegram may store silent clips as animations; remember what it made.
    if msg.animation:
        return "animation", msg.animation.file_id
    if msg.document:
        return "document", msg.document.file_id
    raise errors.BotError(errors.EXTRACT_FAILED, "Telegram returned no media")


def _split(items: list, size: int = ALBUM_MAX) -> list[list]:
    """Even chunks of at most `size`, so no album is left with a single item."""
    n = -(-len(items) // size)
    base, extra = divmod(len(items), n)
    out, i = [], 0
    for k in range(n):
        step = base + (1 if k < extra else 0)
        out.append(items[i:i + step])
        i += step
    return out


def _input_media(src: Source, caption: str | None):
    if isinstance(src, MediaItem):
        if src.kind == "photo":
            return InputMediaPhoto(media=FSInputFile(src.path), caption=caption)
        return InputMediaVideo(
            media=FSInputFile(src.path, filename=f"{src.path.stem}.mp4"), caption=caption,
            width=src.width, height=src.height, duration=src.duration, supports_streaming=True,
            thumbnail=FSInputFile(src.thumbnail) if src.thumbnail else None,
        )
    kind, file_id = src
    if kind == "photo":
        return InputMediaPhoto(media=file_id, caption=caption)
    return InputMediaVideo(media=file_id, caption=caption, supports_streaming=True)


async def _send_one(bot: Bot, chat_id: int, src: Source, caption: str, reply: ReplyParameters) -> Message:
    common = dict(chat_id=chat_id, caption=caption, reply_parameters=reply, request_timeout=UPLOAD_TIMEOUT)
    if isinstance(src, MediaItem):
        if src.kind == "photo":
            return await bot.send_photo(photo=FSInputFile(src.path), **common)
        return await bot.send_video(
            video=FSInputFile(src.path, filename="video.mp4"), supports_streaming=True,
            width=src.width, height=src.height, duration=src.duration,
            thumbnail=FSInputFile(src.thumbnail) if src.thumbnail else None, **common,
        )
    kind, file_id = src
    if kind == "photo":
        return await bot.send_photo(photo=file_id, **common)
    if kind == "animation":
        return await bot.send_animation(animation=file_id, **common)
    if kind == "document":
        return await bot.send_document(document=file_id, **common)
    return await bot.send_video(video=file_id, supports_streaming=True, **common)


async def send_media(bot: Bot, message: Message, sources: list[Source], caption: str) -> list[tuple[str, str]]:
    """Send one item, or albums of up to 10, as a reply. Returns (kind, file_id) per item."""
    reply = ReplyParameters(message_id=message.message_id, allow_sending_without_reply=True)
    if len(sources) == 1:
        return [_file_of(await _send_one(bot, message.chat.id, sources[0], caption, reply))]
    sent: list[tuple[str, str]] = []
    for n, chunk in enumerate(_split(sources)):
        media = [_input_media(src, caption if n == 0 and i == 0 else None) for i, src in enumerate(chunk)]
        msgs = await bot.send_media_group(
            chat_id=message.chat.id, media=media, reply_parameters=reply, request_timeout=UPLOAD_TIMEOUT
        )
        sent.extend(_file_of(m) for m in msgs)
    return sent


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
    private = message.chat.type == ChatType.PRIVATE
    link = find_link(message.text or message.caption)
    if link is None:
        if private:
            await message.reply(t(lang, "unsupported_url"))
        return  # groups: stay silent

    user_id = message.from_user.id if message.from_user else message.chat.id
    charged = False
    if link.needs_resolve:
        # Short / share link: one or more requests to find the real post, so it
        # counts against the user's limit like a download.
        if not services.rate.allow(user_id):
            if private:
                await message.reply(t(lang, "rate_limited"))
            return
        charged = True
        resolved = await asyncio.to_thread(resolve_link, link)
        if resolved is None:
            log.info("could not resolve %s", link.url)
            if private:
                await message.reply(t(lang, "unsupported_url"))
            return  # groups: a t.co link to some article is not for us
        log.info("resolved %s -> %s", link.url, resolved.url)
        link = resolved

    key = (link.platform, link.post_id)

    cached = services.cache.get(key)
    if cached:
        caption, files = cached
        try:
            await send_media(bot, message, list(files), caption)
            log.info("cache hit %s %s user=%s", link.platform, link.post_id, user_id)
            return
        except TelegramBadRequest:
            log.warning("cached file_id rejected for %s, downloading again", key)
            services.cache.discard(key)

    if not charged and not services.rate.allow(user_id):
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
            async with ChatActionSender.upload_document(bot=bot, chat_id=message.chat.id):
                result: MediaResult = await asyncio.to_thread(fetch_media, link, workdir, services.settings)
                caption = build_caption(result.author, link)
                files = await send_media(bot, message, list(result.items), caption)
        services.cache.put(key, (caption, tuple(files)))
        services.streak.success(link.platform)
        log.info("sent %s %s: %s", link.platform, link.post_id, ",".join(k for k, _ in files))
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
