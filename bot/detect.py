"""Find a supported post link in message text and normalise it.

Only Instagram, X/Twitter and Threads hosts are accepted. The clean URL is
rebuilt from the path, so every query parameter (igsh, utm_*, s, t, ref_src...)
is dropped and the bot never fetches a host the user chose.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

INSTAGRAM = "instagram"
X = "x"
THREADS = "threads"

PLATFORM_NAMES = {INSTAGRAM: "Instagram", X: "X", THREADS: "Threads"}

_HOSTS = {
    "instagram.com": INSTAGRAM,
    "x.com": X,
    "twitter.com": X,
    "threads.net": THREADS,
    "threads.com": THREADS,
}
_HOST_PREFIXES = ("www.", "m.", "mobile.")

_URL_RE = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_TRAILING = ".,;:!?)]}>»\"'"

_IG_CODE = r"[A-Za-z0-9_-]+"
_IG_RE = re.compile(rf"^/(?:[A-Za-z0-9_.]+/)?(reels?|p|tv)/({_IG_CODE})/?$")
_X_RE = re.compile(r"^/(?:([A-Za-z0-9_]{1,15})|i(?:/web)?)/status(?:es)?/(\d{1,25})(?:/(?:video|photo)/\d+)?/?$")
_TH_POST_RE = re.compile(rf"^/@([A-Za-z0-9_.]+)/post/({_IG_CODE})(?:/media)?/?$")
_TH_SHORT_RE = re.compile(rf"^/t/({_IG_CODE})/?$")


@dataclass(frozen=True)
class Link:
    platform: str
    url: str
    post_id: str

    @property
    def platform_name(self) -> str:
        return PLATFORM_NAMES[self.platform]


def _platform_for_host(host: str) -> str | None:
    host = host.lower().rstrip(".")
    for prefix in _HOST_PREFIXES:
        if host.startswith(prefix):
            host = host[len(prefix):]
            break
    return _HOSTS.get(host)


def parse_url(raw: str) -> Link | None:
    """Return a Link for a supported post URL, else None."""
    try:
        parts = urlsplit(raw.strip())
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https"):
        return None
    if parts.username or parts.password or parts.port not in (None, 80, 443):
        return None
    platform = _platform_for_host(parts.hostname or "")
    if platform is None:
        return None
    path = re.sub(r"/{2,}", "/", parts.path or "/")

    if platform == INSTAGRAM:
        m = _IG_RE.match(path)
        if not m:
            return None
        kind, code = m.groups()
        kind = "reel" if kind == "reels" else kind
        return Link(INSTAGRAM, f"https://www.instagram.com/{kind}/{code}/", code)

    if platform == X:
        m = _X_RE.match(path)
        if not m:
            return None
        user, status_id = m.groups()
        user = user or "i"
        return Link(X, f"https://x.com/{user}/status/{status_id}", status_id)

    m = _TH_POST_RE.match(path)
    if m:
        user, code = m.groups()
        return Link(THREADS, f"https://www.threads.com/@{user}/post/{code}", code)
    m = _TH_SHORT_RE.match(path)
    if m:
        (code,) = m.groups()
        return Link(THREADS, f"https://www.threads.com/t/{code}", code)
    return None


def find_link(text: str | None) -> Link | None:
    """Return the first supported link in the text, ignoring everything else."""
    if not text:
        return None
    for match in _URL_RE.finditer(text):
        link = parse_url(match.group(0).rstrip(_TRAILING))
        if link:
            return link
    return None
