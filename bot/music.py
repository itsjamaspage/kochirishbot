"""Song recognition (Shazam) for downloaded videos and for media users send.

Uses `shazamio` (free, no API key). Audio is always converted with ffmpeg to a
short mono WAV first: Shazam's fingerprinting cannot read video containers.
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

log = logging.getLogger(__name__)

CLIP_SECONDS = 15
RECOGNIZE_TIMEOUT = 25  # seconds per clip
TELEGRAM_DOWNLOAD_LIMIT = 20 * 1024 * 1024  # bots can only download files up to 20 MB


@dataclass(frozen=True)
class Song:
    title: str
    artist: str
    shazam_url: str | None = None
    cover_url: str | None = None

    @property
    def label(self) -> str:
        return f"{self.artist} — {self.title}" if self.artist else self.title

    @property
    def _query(self) -> str:
        return quote(f"{self.artist} {self.title}".strip())

    @property
    def youtube_url(self) -> str:
        return f"https://www.youtube.com/results?search_query={self._query}"

    @property
    def spotify_url(self) -> str:
        return f"https://open.spotify.com/search/{self._query}"


def clip_offsets(duration: float | None) -> list[float]:
    """Where to listen: the start, plus the middle for longer media (intros are often talk)."""
    if not duration or duration <= 40:
        return [0.0]
    return [0.0, max(0.0, duration / 2 - CLIP_SECONDS / 2)]


def extract_clip(path: Path, offset: float, seconds: int = CLIP_SECONDS) -> bytes | None:
    """A mono 16 kHz WAV clip of the audio track, or None if there is no audio.
    Written to a file, not a pipe: piped WAV has no length in its header, and Shazam's
    decoder then fails with "unexpected end of file"."""
    out = path.with_name(f"{path.stem}.clip{int(offset)}.wav")
    try:
        proc = subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-ss", f"{offset:.2f}", "-t", str(seconds), "-i", str(path),
             "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", str(out)],
            capture_output=True, timeout=60,
        )
        data = out.read_bytes() if proc.returncode == 0 and out.is_file() else b""
    except (OSError, subprocess.SubprocessError):
        log.warning("music: ffmpeg failed on %s", path.name)
        return None
    finally:
        out.unlink(missing_ok=True)
    # A WAV header alone is 44 bytes; under ~1 s of audio is useless.
    if len(data) < 16000 * 2:
        return None
    return data


def extract_clips(path: Path, duration: float | None) -> list[bytes]:
    return [c for c in (extract_clip(path, off) for off in clip_offsets(duration)) if c]


def parse_song(answer: dict | None) -> Song | None:
    track = (answer or {}).get("track")
    if not isinstance(track, dict) or not track.get("title"):
        return None
    key = track.get("key")
    images = track.get("images") if isinstance(track.get("images"), dict) else {}
    return Song(
        title=str(track["title"]),
        artist=str(track.get("subtitle") or ""),
        shazam_url=track.get("url") or (f"https://www.shazam.com/track/{key}" if key else None),
        cover_url=images.get("coverarthq") or images.get("coverart"),
    )


class MusicFinder:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self._shazam = None

    def _client(self):
        if self._shazam is None:
            from shazamio import Shazam

            self._shazam = Shazam()
        return self._shazam

    async def recognize_clips(self, clips: list[bytes]) -> Song | None:
        """First match over the clips. Raises only if every attempt errored."""
        if not self.enabled or not clips:
            return None
        last_error: Exception | None = None
        for clip in clips:
            try:
                answer = await asyncio.wait_for(self._client().recognize(clip), RECOGNIZE_TIMEOUT)
            except Exception as exc:  # network, Shazam rate limits, decoding
                log.warning("music: recognition failed: %s: %s", type(exc).__name__, exc)
                last_error = exc
                continue
            last_error = None
            song = parse_song(answer)
            if song:
                return song
        if last_error is not None:
            raise last_error
        return None

    async def recognize_file(self, path: Path, duration: float | None = None) -> Song | None:
        clips = await asyncio.to_thread(extract_clips, path, duration)
        return await self.recognize_clips(clips)
