"""Threads fallback extractor (used only while yt-dlp has no Threads extractor).

The page layout changes often, so the parser never relies on fixed paths: it
decodes every embedded JSON blob and searches recursively for the post (by its
`code`) and its media (`video_versions`, `image_versions2`, `carousel_media`).
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

from . import errors
from .config import Settings
from .detect import Link
from .errors import BotError

log = logging.getLogger(__name__)

_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script>", re.IGNORECASE | re.DOTALL)
_MEDIA_KEYS = ("video_versions", "image_versions2", "carousel_media")


@dataclass
class ThreadsMedia:
    kind: str  # "video" or "photo"
    url: str
    width: int | None = None
    height: int | None = None


@dataclass
class ThreadsPost:
    media: list[ThreadsMedia] = field(default_factory=list)
    username: str | None = None
    caption: str | None = None

    @property
    def video_url(self) -> str | None:  # first video, handy in tests
        return next((m.url for m in self.media if m.kind == "video"), None)


# --------------------------------------------------------------------------- parsing


def _json_blobs(html: str) -> Iterator[Any]:
    for attrs, body in _SCRIPT_RE.findall(html):
        attrs_l = attrs.lower()
        if "application/json" not in attrs_l and "data-sjs" not in attrs_l:
            continue
        body = body.strip()
        if not body or not any(k in body for k in _MEDIA_KEYS):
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


def _urls(items: Any) -> list[dict]:
    return [v for v in items or [] if isinstance(v, dict) and isinstance(v.get("url"), str) and v["url"]]


def _best(versions: list[dict]) -> dict:
    # Entries with dimensions: largest wins. Without: Meta lists best first.
    if any(v.get("width") for v in versions):
        return max(versions, key=lambda v: (v.get("width") or 0) * (v.get("height") or 0))
    return versions[0]


def _single_media(node: dict) -> ThreadsMedia | None:
    """Video if the node has one, else its full-size image, else None."""
    videos = _urls(node.get("video_versions"))
    if videos:
        best = _best(videos)
        return ThreadsMedia("video", best["url"], best.get("width") or node.get("original_width"),
                            best.get("height") or node.get("original_height"))
    images = _urls((node.get("image_versions2") or {}).get("candidates"))
    if images:
        best = _best(images)
        return ThreadsMedia("photo", best["url"], best.get("width"), best.get("height"))
    return None


def media_of(post: dict) -> list[ThreadsMedia]:
    carousel = [c for c in post.get("carousel_media") or [] if isinstance(c, dict)]
    if carousel:
        return [m for m in map(_single_media, carousel) if m]
    single = _single_media(post)
    return [single] if single else []


def _text(value: Any) -> str | None:
    if isinstance(value, str):
        return value or None
    if isinstance(value, dict):
        return _text(value.get("text"))
    return None


def _username(post: dict) -> str | None:
    user = post.get("user") or post.get("owner")
    if isinstance(user, dict) and isinstance(user.get("username"), str):
        return user["username"]
    return None


def _is_post(d: dict) -> bool:
    return isinstance(d.get("code"), str) and any(k in d for k in _MEDIA_KEYS)


def parse_threads_html(html: str, post_code: str | None = None) -> ThreadsPost | None:
    """Find the post's media in the page HTML. None if the post has no video or photo.

    Only the post with `post_code` is used when it is on the page, so media from
    a reply or a recommended post is never picked by mistake. A post can appear
    several times (preview + full); the copy with the most media wins.
    """
    blobs = list(_json_blobs(html))
    candidates = [d for blob in blobs for d in _walk(blob) if _is_post(d)]
    if post_code:
        own = [d for d in candidates if d["code"] == post_code]
        if own:
            candidates = own
        elif candidates:
            log.warning("threads: post %s not found on page, using first post", post_code)
            candidates = candidates[:1]

    best_post, best_media = None, []
    for d in candidates:
        media = media_of(d)
        if len(media) > len(best_media):
            best_post, best_media = d, media
    if not best_media or best_post is None:
        return None
    return ThreadsPost(media=best_media, username=_username(best_post), caption=_text(best_post.get("caption")))


# --------------------------------------------------------------------------- network


def fetch_page(url: str) -> str:
    from curl_cffi import requests

    resp = requests.get(url, impersonate="chrome", timeout=30, allow_redirects=True)
    final = str(resp.url or "")
    if resp.status_code == 429:
        raise BotError(errors.RATE_LIMITED, "page 429")
    if "/login" in urlsplit(final).path or resp.status_code in (401, 403):
        raise BotError(errors.PRIVATE_OR_LOGIN, f"page HTTP {resp.status_code} -> {final}")
    if resp.status_code == 404:
        raise BotError(errors.NO_MEDIA, "page 404")
    if resp.status_code != 200:
        raise BotError(errors.EXTRACT_FAILED, f"page HTTP {resp.status_code}")
    return resp.text


def fetch_media(link: Link, workdir: Path, settings: Settings):
    from .extract import MAX_MEDIA_ITEMS, MediaResult, download_file, download_photo, video_item

    post = parse_threads_html(fetch_page(link.url), link.post_id)
    if post is None:
        raise BotError(errors.NO_MEDIA, "no media on page")
    items = []
    for idx, media in enumerate(post.media[:MAX_MEDIA_ITEMS]):
        if media.kind == "video":
            dest = workdir / f"item{idx}.mp4"
            download_file(media.url, dest, settings.max_filesize_bytes)
            items.append(video_item(dest, settings))
        else:
            items.append(download_photo(media.url, workdir, idx, settings))
    return MediaResult(items=items, author=f"@{post.username}" if post.username else None)
