"""yt-dlp wrapper: get info, pick a format that fits Telegram's limit, download.

Everything here is blocking; handlers call `fetch_video` via asyncio.to_thread.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import yt_dlp

from . import errors
from .config import Settings
from .detect import INSTAGRAM, THREADS, Link
from .errors import BotError

log = logging.getLogger(__name__)

HEIGHT_STEPS = (1080, 720, 480, 360)
UNKNOWN_SIZE_CAP = 720
_INTERMEDIATE_RE = re.compile(r"^video\.f[\w-]+\.")


@dataclass
class VideoResult:
    """Same shape for the yt-dlp path and the Threads fallback."""

    path: Path
    author: str | None = None
    width: int | None = None
    height: int | None = None
    duration: int | None = None
    thumbnail: Path | None = None


def has_native_threads() -> bool:
    return any("thread" in ie.IE_NAME.lower() for ie in yt_dlp.extractor.gen_extractors())


NATIVE_THREADS = has_native_threads()


def fetch_video(link: Link, workdir: Path, settings: Settings) -> VideoResult:
    if link.platform == THREADS and not NATIVE_THREADS:
        from . import threads

        return threads.fetch_video(link, workdir, settings)
    return _fetch_with_ytdlp(link, workdir, settings)


# --------------------------------------------------------------------------- yt-dlp


class _YdlLogger:
    """Route yt-dlp output to logging; debug chatter is dropped."""

    def debug(self, msg):
        if msg.startswith("[debug] "):
            return
        log.debug("yt-dlp: %s", msg)

    def info(self, msg):
        log.debug("yt-dlp: %s", msg)

    def warning(self, msg):
        log.warning("yt-dlp: %s", msg)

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
        "noplaylist": True,
        "logger": _YdlLogger(),
        "outtmpl": str(workdir / "video.%(ext)s"),
        "merge_output_format": "mp4",
        "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
        "max_filesize": settings.max_filesize_bytes,
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
        "cachedir": False,
        "overwrites": True,
    }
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


def _pick_entry(info: dict) -> dict:
    """Multi-video posts come back as a playlist: use the first entry with video."""
    if info.get("_type") != "playlist":
        return info
    for entry in info.get("entries") or []:
        if entry and entry.get("vcodec") != "none":
            return entry
    raise BotError(errors.NO_VIDEO, "playlist without video entries")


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
    with yt_dlp.YoutubeDL({**opts, "format": spec}) as ydl:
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


def _fetch_with_ytdlp(link: Link, workdir: Path, settings: Settings) -> VideoResult:
    limit = settings.max_filesize_bytes
    opts = _base_opts(link, workdir, settings)
    try:
        with yt_dlp.YoutubeDL({**opts, "format": format_spec(HEIGHT_STEPS[0], last_resort=True)}) as ydl:
            info = ydl.extract_info(link.url, download=False)
        info = _pick_entry(info)
        if info.get("vcodec") == "none" and not info.get("formats"):
            raise BotError(errors.NO_VIDEO, "no video formats")

        duration = info.get("duration")
        if duration and duration > settings.max_duration_sec:
            raise BotError(errors.TOO_LARGE, f"duration {duration}s")

        spec, _ = choose_format(info, opts, limit)
        with yt_dlp.YoutubeDL({**opts, "format": spec}) as ydl:
            ydl.process_ie_result(ydl.sanitize_info(copy.deepcopy(info)), download=True)
    except BotError:
        raise
    except Exception as exc:  # yt-dlp raises many types; classify by message
        raise BotError(errors.map_exception(exc), str(exc)) from exc

    path = find_output(workdir)
    if path is None:
        # yt-dlp silently skips files over max_filesize
        raise BotError(errors.TOO_LARGE, "no output file (over max_filesize?)")
    if path.stat().st_size > limit:
        raise BotError(errors.TOO_LARGE, f"file is {path.stat().st_size} bytes")
    return finalize(path, _author(info), settings)


# --------------------------------------------------------------------------- shared helpers


def find_output(workdir: Path) -> Path | None:
    files = [
        p for p in workdir.glob("video.*")
        if p.is_file()
        and not p.name.endswith((".part", ".ytdl", ".temp"))
        and not _INTERMEDIATE_RE.match(p.name)  # unmerged pieces like video.f137.mp4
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
    dur = data.get("format", {}).get("duration")
    return stream.get("width"), stream.get("height"), round(float(dur)) if dur else None


def make_thumbnail(video: Path, duration: int | None) -> Path | None:
    """JPEG <=320px from the video itself (Telegram's thumbnail rules)."""
    thumb = video.with_name("thumb.jpg")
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


def finalize(path: Path, author: str | None, settings: Settings) -> VideoResult:
    width, height, duration = probe(path)
    if duration and duration > settings.max_duration_sec:
        raise BotError(errors.TOO_LARGE, f"duration {duration}s")
    return VideoResult(
        path=path, author=author, width=width, height=height, duration=duration,
        thumbnail=make_thumbnail(path, duration),
    )
