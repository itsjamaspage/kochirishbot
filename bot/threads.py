"""Threads fallback extractor (used only while yt-dlp has no Threads extractor).

The page layout changes often, so the parser never relies on fixed paths: it
decodes every embedded JSON blob and searches recursively for `video_versions`.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

from . import errors
from .config import Settings
from .detect import Link
from .errors import BotError

log = logging.getLogger(__name__)

_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.IGNORECASE | re.DOTALL)
_ALLOWED_MEDIA_HOSTS = ("cdninstagram.com", "fbcdn.net")
_CHUNK = 256 * 1024


@dataclass
class ThreadsPost:
    video_url: str
    username: str | None = None
    caption: str | None = None
    thumbnail_url: str | None = None
    width: int | None = None
    height: int | None = None


# --------------------------------------------------------------------------- parsing


def _json_blobs(html: str) -> Iterator[Any]:
    for attrs, body in _SCRIPT_RE.findall(html):
        attrs_l = attrs.lower()
        if "application/json" not in attrs_l and "data-sjs" not in attrs_l:
            continue
        body = body.strip()
        if not body or "video_versions" not in body:
            continue
        try:
            yield json.loads(body)
        except json.JSONDecodeError:
            continue


def _walk(node: Any) -> Iterator[dict]:
    """Every dict in the tree, depth first (iterative: pages nest very deeply)."""
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            yield cur
            stack.extend(reversed(list(cur.values())))
        elif isinstance(cur, list):
            stack.extend(reversed(cur))


def _has_video(d: dict) -> bool:
    vv = d.get("video_versions")
    return isinstance(vv, list) and any(isinstance(v, dict) and v.get("url") for v in vv)


def _first_video(node: Any) -> dict | None:
    return next((d for d in _walk(node) if _has_video(d)), None)


def _best_version(versions: list) -> dict:
    good = [v for v in versions if isinstance(v, dict) and v.get("url")]
    # Entries with dimensions: largest wins. Without: Meta lists best first.
    if any(v.get("width") for v in good):
        return max(good, key=lambda v: (v.get("width") or 0) * (v.get("height") or 0))
    return good[0]


def _text(value: Any) -> str | None:
    if isinstance(value, str):
        return value or None
    if isinstance(value, dict):
        return _text(value.get("text"))
    return None


def _thumb(media: dict) -> str | None:
    cands = (media.get("image_versions2") or {}).get("candidates") or []
    for c in cands:
        if isinstance(c, dict) and c.get("url"):
            return c["url"]
    return None


def _username(*nodes: dict) -> str | None:
    for n in nodes:
        user = n.get("user") or n.get("owner")
        if isinstance(user, dict) and isinstance(user.get("username"), str):
            return user["username"]
    return None


def parse_threads_html(html: str, post_code: str | None = None) -> ThreadsPost | None:
    """Find the post's video in the page HTML. None if the post has no video.

    If the post with `post_code` is found, only its own subtree is searched, so
    a video in a reply or a recommended post is never picked by mistake.
    """
    blobs = list(_json_blobs(html))
    post: dict | None = None
    media: dict | None = None
    found_post = False

    if post_code:
        for blob in blobs:
            for d in _walk(blob):
                if d.get("code") == post_code:
                    found_post = True
                    m = _first_video(d)
                    if m:
                        post, media = d, m
                        break
            if media:
                break

    if media is None:
        if found_post:
            return None  # the post is there but has no video
        for blob in blobs:
            m = _first_video(blob)
            if m:
                post, media = m, m
                break
    if media is None or post is None:
        return None

    best = _best_version(media["video_versions"])
    return ThreadsPost(
        video_url=best["url"],
        username=_username(post, media),
        caption=_text(post.get("caption")) or _text(media.get("caption")),
        thumbnail_url=_thumb(media) or _thumb(post),
        width=best.get("width") or media.get("original_width"),
        height=best.get("height") or media.get("original_height"),
    )


# --------------------------------------------------------------------------- network


def _media_host_ok(url: str) -> bool:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in _ALLOWED_MEDIA_HOSTS)


def download_stream(url: str, dest: Path, limit: int) -> None:
    """Stream to disk, aborting as soon as the size limit is passed."""
    from curl_cffi import requests

    if not _media_host_ok(url):
        raise BotError(errors.EXTRACT_FAILED, "unexpected media host")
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


def fetch_page(url: str) -> str:
    from curl_cffi import requests

    resp = requests.get(url, impersonate="chrome", timeout=30, allow_redirects=True)
    final = str(resp.url or "")
    if resp.status_code == 429:
        raise BotError(errors.RATE_LIMITED, "page 429")
    if "/login" in urlsplit(final).path or resp.status_code in (401, 403):
        raise BotError(errors.PRIVATE_OR_LOGIN, f"page HTTP {resp.status_code} -> {final}")
    if resp.status_code == 404:
        raise BotError(errors.NO_VIDEO, "page 404")
    if resp.status_code != 200:
        raise BotError(errors.EXTRACT_FAILED, f"page HTTP {resp.status_code}")
    return resp.text


def fetch_video(link: Link, workdir: Path, settings: Settings):
    from .extract import finalize

    try:
        html = fetch_page(link.url)
        post = parse_threads_html(html, link.post_id)
        if post is None:
            raise BotError(errors.NO_VIDEO, "no video_versions on page")
        dest = workdir / "video.mp4"
        download_stream(post.video_url, dest, settings.max_filesize_bytes)
    except BotError:
        raise
    except Exception as exc:
        raise BotError(errors.map_exception(exc), str(exc)) from exc
    author = f"@{post.username}" if post.username else None
    return finalize(dest, author, settings)
