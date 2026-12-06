"""/start, /help, /song, link messages and song recognition."""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import suppress
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto, InputMediaVideo, Message,
    ReplyParameters,
)
from aiogram.utils.chat_action import ChatActionSender

from . import errors
from .cleanup import new_workdir, remove
from .config import Settings
from .detect import Link, find_link, resolve_link
from .extract import MediaItem, MediaResult, fetch_media
from .limits import FailureStreak, FileIdCache, RateLimiter
from .music import TELEGRAM_DOWNLOAD_LIMIT, MusicFinder, Song, extract_clips
from .songdl import download_song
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
    music: MusicFinder = field(default_factory=MusicFinder)
    tasks: set = field(default_factory=set)  # background song searches (kept referenced)
    songs: FileIdCache = field(default_factory=lambda: FileIdCache(300))  # query -> audio file_id
    song_jobs: set = field(default_factory=set)  # (chat, message) whose MP3 is being fetched

    @classmethod
    def from_settings(cls, settings: Settings) -> Services:
        return cls(
            settings=settings,
            semaphore=asyncio.Semaphore(max(1, settings.max_concurrent_downloads)),
            rate=RateLimiter(settings.rate_limit_per_min, 60.0),
            music=MusicFinder(enabled=settings.find_music),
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


def song_keyboard(song: Song) -> InlineKeyboardMarkup:
    rows = []
    if song.shazam_url:
        label = song.label if len(song.label) <= 60 else song.label[:59] + "…"
        rows.append([InlineKeyboardButton(text=f"🎵 {label}", url=song.shazam_url)])
    rows.append([
        InlineKeyboardButton(text="YouTube", url=song.youtube_url),
        InlineKeyboardButton(text="Spotify", url=song.spotify_url),
    ])
    rows.append([InlineKeyboardButton(text="⬇️ MP3", callback_data=MP3_CALLBACK)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


MP3_CALLBACK = "mp3"


def song_from_keyboard(markup: InlineKeyboardMarkup | None) -> tuple[str, str, str] | None:
    """(search query, title, performer) read back from our own song buttons.
    The keyboard carries everything, so the MP3 button works without server-side state,
    even after a restart."""
    if not markup:
        return None
    query = title = performer = None
    for row in markup.inline_keyboard:
        for b in row:
            if b.url and b.url.startswith("https://www.youtube.com/results?"):
                query = (parse_qs(urlsplit(b.url).query).get("search_query") or [None])[0]
            elif b.url and b.text.startswith("🎵 "):
                label = b.text[2:].strip()
                performer, sep, title = label.partition(" — ")
                if not sep:
                    performer, title = "", label
    if not query or not query.strip():
        return None
    return query.strip(), (title or query).strip().rstrip("…"), (performer or "").strip()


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


async def _send_one(bot: Bot, chat_id: int, src: Source, caption: str, reply: ReplyParameters,
                    reply_markup: InlineKeyboardMarkup | None = None) -> Message:
    common = dict(chat_id=chat_id, caption=caption, reply_parameters=reply, request_timeout=UPLOAD_TIMEOUT,
                  reply_markup=reply_markup)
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


async def send_media(bot: Bot, message: Message, sources: list[Source], caption: str,
                     song: Song | None = None) -> list[Message]:
    """Send one item, or albums of up to 10, as a reply. Returns the sent messages."""
    reply = ReplyParameters(message_id=message.message_id, allow_sending_without_reply=True)
    if len(sources) == 1:
        markup = song_keyboard(song) if song else None
        return [await _send_one(bot, message.chat.id, sources[0], caption, reply, markup)]
    sent: list[Message] = []
    for n, chunk in enumerate(_split(sources)):
        media = [_input_media(src, caption if n == 0 and i == 0 else None) for i, src in enumerate(chunk)]
        sent.extend(await bot.send_media_group(
            chat_id=message.chat.id, media=media, reply_parameters=reply, request_timeout=UPLOAD_TIMEOUT
        ))
    if song:  # albums cannot carry buttons: one short message under them
        await _send_song_note(bot, sent[0], song)
    return sent


async def _send_song_note(bot: Bot, under: Message, song: Song) -> None:
    with suppress(TelegramAPIError):
        await bot.send_message(
            chat_id=under.chat.id, text=f"🎵 {song.label}", reply_markup=song_keyboard(song),
            reply_parameters=ReplyParameters(message_id=under.message_id, allow_sending_without_reply=True),
        )


async def _attach_song(bot: Bot, services: Services, key: tuple[str, str], sent: list[Message],
                       clips: list[bytes]) -> None:
    """Background: recognise the music of a downloaded video and show it under the post."""
    try:
        song = await services.music.recognize_clips(clips)
    except Exception:
        return  # already logged; the download itself succeeded
    if song is None:
        return
    log.info("song for %s %s: %s", key[0], key[1], song.label)
    cached = services.cache.get(key)
    if cached:
        services.cache.put(key, (cached[0], cached[1], song))
    if len(sent) == 1:
        with suppress(TelegramAPIError):
            await bot.edit_message_reply_markup(
                chat_id=sent[0].chat.id, message_id=sent[0].message_id, reply_markup=song_keyboard(song)
            )
    else:
        await _send_song_note(bot, sent[0], song)


def _audio_name(title: str, performer: str) -> str:
    name = f"{performer} - {title}" if performer else title
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", name).strip()[:60] or "song"


@router.callback_query(F.data == MP3_CALLBACK)
async def on_mp3(callback: CallbackQuery, bot: Bot, services: Services) -> None:
    lang = pick_lang(callback.from_user.language_code if callback.from_user else None)
    msg = callback.message
    parsed = song_from_keyboard(getattr(msg, "reply_markup", None)) if msg else None
    if parsed is None:
        await callback.answer(t(lang, "music_dl_failed"), show_alert=True)
        return
    query, title, performer = parsed
    job = (msg.chat.id, msg.message_id)
    if job in services.song_jobs:
        await callback.answer(t(lang, "music_dl_wait"))
        return
    reply = ReplyParameters(message_id=msg.message_id, allow_sending_without_reply=True)
    cached = services.songs.get(("song", query.lower()))
    if cached:
        await callback.answer()
        with suppress(TelegramAPIError):
            await bot.send_audio(msg.chat.id, cached, title=title, performer=performer or None,
                                 reply_parameters=reply)
            return
        services.songs.discard(("song", query.lower()))
    if not services.rate.allow(callback.from_user.id):
        await callback.answer(t(lang, "rate_limited"), show_alert=True)
        return
    await callback.answer(t(lang, "music_dl_wait"))
    services.song_jobs.add(job)
    workdir = new_workdir(services.settings.tmp_dir)
    try:
        async with ChatActionSender.upload_voice(bot=bot, chat_id=msg.chat.id):
            async with services.semaphore:
                song = await asyncio.to_thread(download_song, query, workdir, services.settings)
            if song is None:
                await bot.send_message(msg.chat.id, t(lang, "music_dl_not_found"), reply_parameters=reply)
                return
            sent = await bot.send_audio(
                msg.chat.id, FSInputFile(song.path, filename=_audio_name(title, performer) + song.path.suffix),
                title=title, performer=performer or None, duration=song.duration,
                reply_parameters=reply, request_timeout=UPLOAD_TIMEOUT,
            )
            if sent.audio:
                services.songs.put(("song", query.lower()), sent.audio.file_id)
            log.info("sent song %r", query)
    except Exception:
        log.exception("mp3 for %r failed", query)
        with suppress(TelegramAPIError):
            await bot.send_message(msg.chat.id, t(lang, "music_dl_failed"), reply_parameters=reply)
    finally:
        services.song_jobs.discard(job)
        remove(workdir)


def _spawn(services: Services, coro) -> None:
    task = asyncio.create_task(coro)
    services.tasks.add(task)
    task.add_done_callback(services.tasks.discard)


async def _notify_admin(bot: Bot, services: Services, platform: str) -> None:
    admin = services.settings.admin_id
    if not admin:
        return
    text = (
        f"⚠️ {platform}: {services.streak.threshold} failed downloads in a row.\n"
        'yt-dlp probably needs an update: pip install -U "yt-dlp[default,curl-cffi,deno]"'
    )
    with suppress(TelegramAPIError):
        await bot.send_message(admin, text)


def media_of(message: Message | None) -> tuple[str, int | None, float | None] | None:
    """(file_id, size, duration) of audio/video in a message, else None."""
    if message is None:
        return None
    for obj in (message.voice, message.audio, message.video, message.video_note):
        if obj is not None:
            return obj.file_id, obj.file_size, getattr(obj, "duration", None)
    doc = message.document
    if doc and (doc.mime_type or "").startswith(("audio/", "video/")):
        return doc.file_id, doc.file_size, None
    return None


async def find_song(reply_to: Message, media: tuple[str, int | None, float | None], bot: Bot,
                    services: Services) -> None:
    lang = _lang(reply_to)
    if not services.music.enabled:
        await reply_to.reply(t(lang, "music_failed"))
        return
    user_id = reply_to.from_user.id if reply_to.from_user else reply_to.chat.id
    if not services.rate.allow(user_id):
        await reply_to.reply(t(lang, "rate_limited"))
        return
    file_id, size, duration = media
    if size and size > TELEGRAM_DOWNLOAD_LIMIT:
        await reply_to.reply(t(lang, "music_too_big"))
        return
    status = await reply_to.reply(t(lang, "music_searching"))
    workdir = None
    try:
        workdir = new_workdir(services.settings.tmp_dir)
        path = workdir / "media"
        await bot.download(file_id, destination=path, timeout=120)
        song = await services.music.recognize_file(path, duration)
        if song:
            log.info("song from media user=%s: %s", user_id, song.label)
            await status.edit_text(t(lang, "music_found", song=song.label), reply_markup=song_keyboard(song))
        else:
            await status.edit_text(t(lang, "music_not_found"))
    except TelegramBadRequest as exc:
        too_big = "too big" in str(exc).lower()
        log.warning("song search: Telegram refused the file: %s", exc)
        with suppress(TelegramAPIError):
            await status.edit_text(t(lang, "music_too_big" if too_big else "music_failed"))
    except Exception:
        log.exception("song search failed")
        with suppress(TelegramAPIError):
            await status.edit_text(t(lang, "music_failed"))
    finally:
        remove(workdir)


@router.message(Command("song", "shazam"))
async def cmd_song(message: Message, bot: Bot, services: Services) -> None:
    """Reply /song to a voice message, audio or video (works in groups too)."""
    target = message.reply_to_message
    media = media_of(target) or media_of(message)
    if media is None:
        await message.reply(t(_lang(message), "music_usage"))
        return
    await find_song(message, media, bot, services)


@router.message(F.voice | F.audio | F.video | F.video_note | F.document)
async def on_media(message: Message, bot: Bot, services: Services) -> None:
    if find_link(message.caption):  # a video with a post link in its caption: the link wins
        await on_message(message, bot, services)
        return
    if message.chat.type != ChatType.PRIVATE:
        return  # groups: only on /song
    media = media_of(message)
    if media is not None:
        await find_song(message, media, bot, services)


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
        caption, files, song = cached
        try:
            await send_media(bot, message, list(files), caption, song)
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
                sent = await send_media(bot, message, list(result.items), caption)
                files = [_file_of(m) for m in sent]
        services.cache.put(key, (caption, tuple(files), None))
        services.streak.success(link.platform)
        video = next((i for i in result.items if i.kind == "video"), None)
        if video is not None and services.music.enabled:
            # Clips are cut now, before the temp folder goes; Shazam runs in the background.
            clips = await asyncio.to_thread(extract_clips, video.path, video.duration)
            if clips:
                _spawn(services, _attach_song(bot, services, key, sent, clips))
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
