"""Download a recognised song as an audio file: YouTube search first, SoundCloud as a fallback.

Only yt-dlp's own YouTube / SoundCloud extractors are allowed, so a search result can never
send the bot to another site.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import yt_dlp

from .config import Settings
from .extract import _YdlLogger, js_runtimes, probe

log = logging.getLogger(__name__)

SEARCH_RESULTS = 5
MIN_SECONDS = 60  # shorter results are previews, intros, shorts
MAX_SECONDS = 15 * 60
AUDIO_EXTS = ("m4a", "mp3")  # what Telegram's sendAudio plays

SOURCES = (
    # (search prefix, allowed extractors, cookie file name)
    ("ytsearch", [r"youtube(:.*)?"], "youtube"),
    ("scsearch", [r"soundcloud(:.*)?"], None),
)


@dataclass
class SongFile:
    path: Path
    duration: int | None


def pick_entry(entries: list[dict], max_seconds: int) -> dict | None:
    """First search result that looks like a whole song (not a preview, live stream or long mix)."""
    for e in entries:
        if not e or e.get("live_status") in ("is_live", "is_upcoming"):
            continue
        duration = e.get("duration")
        if duration and MIN_SECONDS <= duration <= max_seconds and (e.get("url") or e.get("webpage_url")):
            return e
    return None


def _opts(allowed: list[str], cookie: str | None, workdir: Path, settings: Settings) -> dict:
    opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "allowed_extractors": allowed,
        "logger": _YdlLogger(),
        "format": "bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio/best",
        "outtmpl": str(workdir / "song.%(ext)s"),
        "max_filesize": settings.max_filesize_bytes,
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
        "cachedir": False,
        "overwrites": True,
        "js_runtimes": js_runtimes(),
    }
    cookie_src = settings.cookie_file(cookie) if cookie else None
    if cookie_src:
        copy = workdir / "cookies.txt"
        shutil.copyfile(cookie_src, copy)
        opts["cookiefile"] = str(copy)
    return opts


def to_mp3(path: Path) -> Path | None:
    out = path.with_name("song_audio.mp3")
    try:
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(path), "-vn", "-c:a", "libmp3lame", "-b:a", "192k", str(out)],
            capture_output=True, timeout=300,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out if proc.returncode == 0 and out.is_file() else None


def _try_source(prefix: str, allowed: list[str], cookie: str | None, query: str, workdir: Path,
                settings: Settings) -> SongFile | None:
    max_seconds = min(MAX_SECONDS, settings.max_duration_sec)
    opts = _opts(allowed, cookie, workdir, settings)
    with yt_dlp.YoutubeDL({**opts, "extract_flat": "in_playlist"}) as ydl:
        found = ydl.extract_info(f"{prefix}{SEARCH_RESULTS}:{query}", download=False)
    entry = pick_entry(list((found or {}).get("entries") or []), max_seconds)
    if not entry:
        return None
    url = entry.get("webpage_url") or entry.get("url")
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    path = next((p for p in workdir.glob("song.*") if p.suffix != ".part"), None)
    if not path or not path.is_file():
        return None
    if path.suffix.lstrip(".") not in AUDIO_EXTS:
        path = to_mp3(path)
        if not path:
            return None
    _, _, duration = probe(path)
    expected = (info or {}).get("duration") or entry.get("duration")
    if expected and duration and duration < expected * 0.8:  # a 30 s preview instead of the song
        log.info("songdl: %s gave a preview (%ss of %ss), skipping", prefix, duration, expected)
        return None
    if path.stat().st_size > settings.max_filesize_bytes:
        return None
    return SongFile(path=path, duration=duration or (int(expected) if expected else None))


def download_song(query: str, workdir: Path, settings: Settings) -> SongFile | None:
    """Blocking; run in a thread. None if no source had the song."""
    for prefix, allowed, cookie in SOURCES:
        for leftover in workdir.glob("song*"):
            leftover.unlink(missing_ok=True)
        try:
            result = _try_source(prefix, allowed, cookie, query, workdir, settings)
        except Exception as e:  # noqa: BLE001 - try the next source; details only in the log
            log.warning("songdl: %s failed for %r: %s", prefix, query, e)
            continue
        if result:
            log.info("songdl: %s found %r", prefix, query)
            return result
    return None
