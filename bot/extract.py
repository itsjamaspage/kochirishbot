"""yt-dlp wrapper: get post info, pick formats that fit Telegram's limits, download
every video and photo of the post (carousels included).

Everything here is blocking; handlers call `fetch_media` via asyncio.to_thread.
"""

from __future__ import annotations

import copy
import functools
import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

import yt_dlp

from . import errors
from .config import Settings
from .detect import INSTAGRAM, THREADS, X, YOUTUBE, Link
from .errors import BotError

log = logging.getLogger(__name__)

HEIGHT_STEPS = (1080, 720, 480, 360)
UNKNOWN_SIZE_CAP = 720
MAX_MEDIA_ITEMS = 20  # Instagram carousels hold up to 20; sent as up to two albums
PHOTO_MAX_BYTES = 10 * 1024 * 1024  # Telegram sendPhoto limit
PHOTO_MAX_SIDE = 2560
_INTERMEDIATE_RE = re.compile(r"^item\d+\.f[\w-]+\.")
_CHUNK = 256 * 1024

# Media files are only ever fetched from the platforms' own CDNs.
MEDIA_HOSTS = ("cdninstagram.com", "fbcdn.net", "twimg.com")

# Only the platform's own extractors: a tweet that merely links elsewhere must
# never make yt-dlp fetch that other site.
_ALLOWED_EXTRACTORS = {
    X: [r"twitter(:.*)?"],
    INSTAGRAM: [r"instagram"],
    THREADS: [r"threads(:.*)?"],
    YOUTUBE: [r"youtube"],  # single videos only: no :tab / playlist extractors
}


@dataclass
class MediaItem:
    kind: str  # "video" or "photo"
    path: Path
    width: int | None = None
    height: int | None = None
    duration: int | None = None
    thumbnail: Path | None = None


@dataclass
class MediaResult:
    """Same shape for the yt-dlp path and the Threads fallback."""

    items: list[MediaItem] = field(default_factory=list)
    author: str | None = None


@functools.lru_cache(maxsize=1)
def js_runtimes() -> dict:
    """JavaScript runtime for YouTube (yt-dlp needs one to read most formats).

    Deno from the `deno` pip package is found even where pip's scripts folder is
    not on PATH (e.g. Microsoft Store Python, user installs). Node is a fallback.
    """
    runtimes: dict = {}
    deno_path = None
    try:
        from deno import find_deno_bin

        deno_path = find_deno_bin()
    except (ImportError, FileNotFoundError):
        deno_path = shutil.which("deno")
    if deno_path:
        runtimes["deno"] = {"path": deno_path}
    node_path = shutil.which("node")
    if node_path:
        runtimes["node"] = {"path": node_path}
    return runtimes


def has_native_threads() -> bool:
    return any("thread" in ie.IE_NAME.lower() for ie in yt_dlp.extractor.gen_extractors())


NATIVE_THREADS = has_native_threads()


def fetch_media(link: Link, workdir: Path, settings: Settings) -> MediaResult:
    try:
        if link.platform == THREADS and not NATIVE_THREADS:
            from . import threads

            result = threads.fetch_media(link, workdir, settings)
        elif link.platform == X:
            result = _fetch_x(link, workdir, settings)
        else:
            result = _fetch_ytdlp(link, workdir, settings)
    except BotError:
        raise
    except Exception as exc:  # yt-dlp raises many types; classify by message
        code = errors.map_exception(exc)
        # The link was already validated, so "unsupported" here means the post
        # only points somewhere else: there is nothing to download.
        raise BotError(errors.NO_MEDIA if code == errors.UNSUPPORTED_URL else code, str(exc)) from exc
    if not result.items:
        raise BotError(errors.NO_MEDIA, "post has no video or photo")
    return result


# --------------------------------------------------------------------------- yt-dlp


class _YdlLogger:
    """Route yt-dlp output to logging; debug chatter is dropped."""

    def debug(self, msg):
        if not msg.startswith("[debug] "):
            log.debug("yt-dlp: %s", msg)

    def info(self, msg):
        log.debug("yt-dlp: %s", msg)

    def warning(self, msg):
        log.debug("yt-dlp warning: %s", msg)

    def error(self, msg):
        log.error("yt-dlp: %s", msg)


def format_spec(cap: int, last_resort: bool = False) -> str:
    """Best MP4 (H.264 + AAC preferred) at or below `cap`, merged to MP4."""
    spec = (
        f"bv*[ext=mp4][vcodec^=avc][height<=?{cap}]+ba[ext=m4a]"
        f"/bv*[ext=mp4][height<=?{cap}]+ba[ext=m4a]"
        f"/b[ext=mp4][height<=?{cap}]"
        f"/bv*[height<=?{cap}]+ba/b[height<=?{cap}]"
    )
    return spec + "/b" if last_resort else spec


def _base_opts(link: Link, workdir: Path, settings: Settings) -> dict:
    opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": False,  # carousels / multi-media tweets: we want every item
        "playlistend": MAX_MEDIA_ITEMS,
        "ignore_no_formats_error": True,  # photo-only posts come back with no formats
        "allowed_extractors": _ALLOWED_EXTRACTORS.get(link.platform, ["default"]),
        "logger": _YdlLogger(),
        "outtmpl": str(workdir / "item0.%(ext)s"),
        "merge_output_format": "mp4",
        "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
        "max_filesize": settings.max_filesize_bytes,
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
        "cachedir": False,
        "overwrites": True,
    }
    if link.platform == YOUTUBE:
        opts["js_runtimes"] = js_runtimes()
    if link.platform == INSTAGRAM:
        from yt_dlp.networking.impersonate import ImpersonateTarget

        opts["impersonate"] = ImpersonateTarget.from_str("chrome")
    cookie_src = settings.cookie_file(link.platform)
    if cookie_src:
        # yt-dlp writes cookies back on exit; give it a private copy so the
        # owner's file is never modified and concurrent requests don't race.
        cookie_copy = workdir / "cookies.txt"
        shutil.copyfile(cookie_src, cookie_copy)
        opts["cookiefile"] = str(cookie_copy)
    return opts


def _entries(info: dict) -> list[dict]:
    if info.get("_type") == "playlist":
        return [e for e in (info.get("entries") or []) if e][:MAX_MEDIA_ITEMS]
    return [info]


def _is_video(entry: dict) -> bool:
    return any(f.get("vcodec") != "none" for f in entry.get("formats") or [] if f.get("url"))


def best_image_url(entry: dict) -> str | None:
    thumbs = [t for t in entry.get("thumbnails") or [] if t.get("url")]
    if thumbs:
        # Largest wins; on ties the later one (yt-dlp lists best last).
        best = max(enumerate(thumbs), key=lambda it: ((it[1].get("width") or 0) * (it[1].get("height") or 0), it[0]))
        return best[1]["url"]
    return entry.get("thumbnail")


def estimate_size(selected: dict, duration: float | None) -> int | None:
    """Known or estimated size of the selected format(s) in bytes, or None."""
    parts = selected.get("requested_formats") or [selected]
    total = 0
    for f in parts:
        size = f.get("filesize") or f.get("filesize_approx")
        if not size and f.get("tbr") and duration:
            size = f["tbr"] * 1000 / 8 * duration
        if not size:
            return None
        total += size
    return int(total)


def _selected_ids(selected: dict) -> str:
    return "+".join(f.get("format_id", "?") for f in (selected.get("requested_formats") or [selected]))


def _select(info: dict, opts: dict, spec: str) -> dict | None:
    with yt_dlp.YoutubeDL({**opts, "format": spec, "ignore_no_formats_error": False}) as ydl:
        try:
            return ydl.process_ie_result(ydl.sanitize_info(copy.deepcopy(info)), download=False)
        except (yt_dlp.utils.DownloadError, yt_dlp.utils.ExtractorError) as exc:
            if "requested format is not available" in str(exc).lower():
                return None
            raise


def choose_format(info: dict, opts: dict, limit: int) -> tuple[str, bool]:
    """Return (format spec, size_known). Raises too_large if nothing fits.

    1. Best MP4 under the limit; 2. step down 1080 -> 720 -> 480 -> 360;
    3. unknown size -> 720p-or-lower, real size checked after download.
    """
    duration = info.get("duration")
    seen: set[str] = set()
    for i, cap in enumerate(HEIGHT_STEPS):
        spec = format_spec(cap, last_resort=(i == 0))
        selected = _select(info, opts, spec)
        if selected is None:
            continue
        ids = _selected_ids(selected)
        if ids in seen:
            continue
        seen.add(ids)
        size = estimate_size(selected, duration)
        log.info("format cap=%s ids=%s size=%s", cap, ids, size)
        if size is None:
            return format_spec(min(cap, UNKNOWN_SIZE_CAP)), False
        if size < limit:
            return spec, True
    raise BotError(errors.TOO_LARGE, "no format under the size limit")


def _author(info: dict) -> str | None:
    for key in ("channel", "uploader_id", "uploader"):
        value = info.get(key)
        if value and isinstance(value, str) and not value.isdigit():
            return value if " " in value or value.startswith("@") else f"@{value}"
    return None


def _download_video(entry: dict, opts: dict, workdir: Path, idx: int, settings: Settings) -> MediaItem:
    duration = entry.get("duration")
    if duration and duration > settings.max_duration_sec:
        raise BotError(errors.TOO_LARGE, f"duration {duration}s")
    stem = f"item{idx}"
    item_opts = {**opts, "outtmpl": str(workdir / f"{stem}.%(ext)s")}
    spec, _ = choose_format(entry, item_opts, settings.max_filesize_bytes)
    with yt_dlp.YoutubeDL({**item_opts, "format": spec, "ignore_no_formats_error": False}) as ydl:
        ydl.process_ie_result(ydl.sanitize_info(copy.deepcopy(entry)), download=True)
    path = find_output(workdir, stem)
    if path is None:
        # yt-dlp silently skips files over max_filesize
        raise BotError(errors.TOO_LARGE, "no output file (over max_filesize?)")
    if path.stat().st_size > settings.max_filesize_bytes:
        raise BotError(errors.TOO_LARGE, f"file is {path.stat().st_size} bytes")
    return video_item(path, settings)


def _items_from_entries(entries: list[dict], opts: dict, workdir: Path, settings: Settings, start: int = 0):
    items = []
    for offset, entry in enumerate(entries):
        idx = start + offset
        if _is_video(entry):
            items.append(_download_video(entry, opts, workdir, idx, settings))
        elif url := best_image_url(entry):
            items.append(download_photo(url, workdir, idx, settings))
    return items


def _fetch_ytdlp(link: Link, workdir: Path, settings: Settings) -> MediaResult:
    opts = _base_opts(link, workdir, settings)
    with yt_dlp.YoutubeDL({**opts, "format": format_spec(HEIGHT_STEPS[0], last_resort=True)}) as ydl:
        info = ydl.extract_info(link.url, download=False)
    if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming", "post_live"):
        raise BotError(errors.UNSUPPORTED_URL, f"live stream ({info.get('live_status')})")
    entries = _entries(info)
    items = _items_from_entries(entries, opts, workdir, settings)
    return MediaResult(items=items, author=_author(info) or (entries and _author(entries[0])) or None)


# --------------------------------------------------------------------------- X


def x_media(status: dict) -> list[dict]:
    """All media of the tweet (and a quoted tweet), in display order."""
    out = []
    for s in (status, status.get("quoted_status") or {}):
        for m in (s.get("extended_entities") or {}).get("media") or []:
            if isinstance(m, dict):
                out.append(m)
    return out


def x_photo_url(media: dict) -> str | None:
    url = media.get("media_url_https") or media.get("media_url")
    if not url:
        return None
    return url.split("?")[0] + "?name=orig"


def _x_status(ydl: yt_dlp.YoutubeDL, link: Link) -> dict | None:
    """Raw tweet JSON via yt-dlp's own Twitter API code (guest token, cookies, fallbacks).

    yt-dlp skips photos, so we read them from here. The result is handed back
    to the extractor so the tweet is fetched only once. Returns None if yt-dlp's
    internals changed; the caller then falls back to videos only.
    """
    try:
        ie = ydl.get_info_extractor("Twitter")
        ie.initialize()
        extract_status = ie._extract_status
    except (AttributeError, KeyError, TypeError):
        log.warning("yt-dlp Twitter internals changed; photos from X are unavailable")
        return None
    status = extract_status(link.post_id)
    ie._extract_status = lambda _twid: status
    return status


def _fetch_x(link: Link, workdir: Path, settings: Settings) -> MediaResult:
    opts = _base_opts(link, workdir, settings)
    with yt_dlp.YoutubeDL({**opts, "format": format_spec(HEIGHT_STEPS[0], last_resort=True)}) as ydl:
        status = _x_status(ydl, link)
        media = x_media(status) if status else []
        has_photos = any(m.get("type") == "photo" for m in media)
        needs_ytdlp = not status or not media or any(m.get("type") != "photo" for m in media)
        info = ydl.extract_info(link.url, download=False) if needs_ytdlp else None

    author = None
    if status:
        screen_name = (status.get("user") or {}).get("screen_name")
        author = f"@{screen_name}" if screen_name else None
    videos = _entries(info) if info else []
    if info:
        author = author or _author(info)

    if not has_photos:
        return MediaResult(_items_from_entries(videos, opts, workdir, settings), author)

    # Keep the tweet's order: photos where they are, yt-dlp's videos in between.
    items: list[MediaItem] = []
    video_iter = iter(v for v in videos if _is_video(v))
    for m in media[:MAX_MEDIA_ITEMS]:
        idx = len(items)
        if m.get("type") == "photo":
            if url := x_photo_url(m):
                items.append(download_photo(url, workdir, idx, settings))
        elif (entry := next(video_iter, None)) is not None:
            items.append(_download_video(entry, opts, workdir, idx, settings))
    return MediaResult(items, author)


# --------------------------------------------------------------------------- files


def media_host_ok(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in MEDIA_HOSTS)


def download_file(url: str, dest: Path, limit: int) -> None:
    """Stream a CDN file to disk, aborting as soon as the size limit is passed."""
    from curl_cffi import requests

    if not media_host_ok(url):
        raise BotError(errors.EXTRACT_FAILED, f"unexpected media host {urlsplit(url).hostname}")
    resp = requests.get(url, impersonate="chrome", stream=True, timeout=60)
    try:
        if resp.status_code == 429:
            raise BotError(errors.RATE_LIMITED, "media 429")
        if resp.status_code != 200:
            raise BotError(errors.EXTRACT_FAILED, f"media HTTP {resp.status_code}")
        length = resp.headers.get("content-length")
        if length and length.isdigit() and int(length) > limit:
            raise BotError(errors.TOO_LARGE, f"content-length {length}")
        written = 0
        with open(dest, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=_CHUNK):
                if not chunk:
                    continue
                written += len(chunk)
                if written > limit:
                    raise BotError(errors.TOO_LARGE, "stream passed the size limit")
                fh.write(chunk)
    finally:
        resp.close()


def find_output(workdir: Path, stem: str) -> Path | None:
    files = [
        p for p in workdir.glob(f"{stem}.*")
        if p.is_file()
        and not p.name.endswith((".part", ".ytdl", ".temp"))
        and not _INTERMEDIATE_RE.match(p.name)  # unmerged pieces like item0.f137.mp4
    ]
    files.sort(key=lambda p: (p.suffix != ".mp4", -p.stat().st_size))
    return files[0] if files else None


def probe(path: Path) -> tuple[int | None, int | None, int | None]:
    """(width, height, duration) via ffprobe; Nones if unknown."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height:format=duration", "-of", "json", str(path)],
            capture_output=True, text=True, timeout=30, check=True,
        ).stdout
        data = json.loads(out)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        log.warning("ffprobe failed for %s", path.name)
        return None, None, None
    stream = (data.get("streams") or [{}])[0]
    try:
        duration = round(float(data.get("format", {}).get("duration")))
    except (TypeError, ValueError):
        duration = None
    return stream.get("width"), stream.get("height"), duration


def make_thumbnail(video: Path, duration: int | None) -> Path | None:
    """JPEG <=320px from the video itself (Telegram's thumbnail rules)."""
    thumb = video.with_name(f"{video.stem}_thumb.jpg")
    seek = "1" if (duration or 0) >= 2 else "0"
    try:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", seek, "-i", str(video), "-frames:v", "1",
             "-vf", "scale=320:320:force_original_aspect_ratio=decrease", "-q:v", "5", str(thumb)],
            capture_output=True, timeout=30, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        log.warning("thumbnail failed for %s", video.name)
        return None
    if thumb.is_file() and 0 < thumb.stat().st_size <= 200 * 1024:
        return thumb
    return None


def video_item(path: Path, settings: Settings) -> MediaItem:
    width, height, duration = probe(path)
    if duration and duration > settings.max_duration_sec:
        raise BotError(errors.TOO_LARGE, f"duration {duration}s")
    return MediaItem(
        kind="video", path=path, width=width, height=height, duration=duration,
        thumbnail=make_thumbnail(path, duration),
    )


def _image_kind(path: Path) -> str | None:
    with open(path, "rb") as fh:
        head = fh.read(12)
    if head[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    return None


def photo_item(path: Path) -> MediaItem:
    """Make the image acceptable to sendPhoto: JPEG/PNG, <=10 MB, sane size."""
    width, height, _ = probe(path)
    too_big = path.stat().st_size > PHOTO_MAX_BYTES or bool(width and height and width + height > 10000)
    kind = _image_kind(path)
    if kind and not too_big:
        named = path.with_suffix(".jpg" if kind == "jpeg" else ".png")
        path.rename(named)
        path = named
    else:
        out = path.with_name(f"{path.stem}_tg.jpg")
        scale = (f"scale={PHOTO_MAX_SIDE}:{PHOTO_MAX_SIDE}:force_original_aspect_ratio=decrease"
                 if too_big else "null")
        try:
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-frames:v", "1",
                 "-vf", scale, "-q:v", "2", str(out)],
                capture_output=True, timeout=60, check=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise BotError(errors.EXTRACT_FAILED, f"image conversion failed: {exc}") from exc
        path.unlink(missing_ok=True)
        path = out
        width, height, _ = probe(path)
    if path.stat().st_size > PHOTO_MAX_BYTES:
        raise BotError(errors.TOO_LARGE, "photo over 10 MB")
    return MediaItem(kind="photo", path=path, width=width, height=height)


def download_photo(url: str, workdir: Path, idx: int, settings: Settings) -> MediaItem:
    dest = workdir / f"item{idx}.img"
    download_file(url, dest, settings.max_filesize_bytes)
    return photo_item(dest)
