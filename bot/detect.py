"""Find a supported post link in message text and normalise it.

Only Instagram, X/Twitter (and its embed mirrors), Threads and YouTube hosts
are accepted. The clean URL is rebuilt from the path, so every query parameter
(igsh, utm_*, s, t, ref_src...) is dropped and the bot never fetches a host
the user chose.

Short links (t.co, Threads/Instagram /share/...) carry no post id. They are
returned with `needs_resolve=True` and turned into a real post link by
`resolve_link`, which follows redirects under a strict host allowlist.
"""

from __future__ import annotations

import html as html_lib
import logging
import re
import time
from dataclasses import dataclass
from typing import Callable
from urllib.parse import parse_qs, urljoin, urlsplit

log = logging.getLogger(__name__)

INSTAGRAM = "instagram"
X = "x"
THREADS = "threads"
YOUTUBE = "youtube"

PLATFORM_NAMES = {INSTAGRAM: "Instagram", X: "X", THREADS: "Threads", YOUTUBE: "YouTube"}

_HOSTS = {
    "instagram.com": INSTAGRAM,
    "x.com": X,
    "twitter.com": X,
    # Embed mirrors: same paths as x.com, so they are rewritten without any request.
    "fxtwitter.com": X,
    "vxtwitter.com": X,
    "fixupx.com": X,
    "threads.net": THREADS,
    "threads.com": THREADS,
    "youtube.com": YOUTUBE,
    "music.youtube.com": YOUTUBE,
    "youtu.be": YOUTUBE,
    "youtube-nocookie.com": YOUTUBE,
}
_SHORT_HOSTS = {"t.co": X}
_HOST_PREFIXES = ("www.", "m.", "mobile.")

_URL_RE = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_TRAILING = ".,;:!?)]}>»\"'"

_IG_CODE = r"[A-Za-z0-9_-]+"
_IG_RE = re.compile(rf"^/(?:[A-Za-z0-9_.]+/)?(reels?|p|tv)/({_IG_CODE})/?$")
_IG_SHARE_RE = re.compile(rf"^/share/(?:(?:reels?|p|tv)/)?({_IG_CODE})/?$")
_X_RE = re.compile(r"^/(?:([A-Za-z0-9_]{1,15})|i(?:/web)?)/status(?:es)?/(\d{1,25})(?:/(?:video|photo)/\d+)?/?$")
_TCO_RE = re.compile(r"^/([A-Za-z0-9]{4,16})/?$")
_TH_POST_RE = re.compile(rf"^/@([A-Za-z0-9_.]+)/post/({_IG_CODE})(?:/media)?/?$")
_TH_SHORT_RE = re.compile(rf"^/t/({_IG_CODE})/?$")
_TH_SHARE_RE = re.compile(rf"^/share/({_IG_CODE})/?$")
_YT_ID = r"[A-Za-z0-9_-]{11}"
_YT_ID_RE = re.compile(rf"^{_YT_ID}$")
_YT_PATH_RE = re.compile(rf"^/(shorts|live|embed|v|e)/({_YT_ID})/?$")
_YT_SHORT_RE = re.compile(rf"^/({_YT_ID})/?$")  # youtu.be/<id>

# Redirect resolution limits.
MAX_REDIRECTS = 3
RESOLVE_TIMEOUT = 10.0
_MAX_BODY = 512 * 1024


@dataclass(frozen=True)
class Link:
    platform: str
    url: str
    post_id: str
    needs_resolve: bool = False

    @property
    def platform_name(self) -> str:
        return PLATFORM_NAMES[self.platform]


def _split_host(host: str) -> str:
    host = host.lower().rstrip(".")
    for prefix in _HOST_PREFIXES:
        if host.startswith(prefix):
            return host[len(prefix):]
    return host


def _parts(raw: str):
    """urlsplit with the basic guards: http(s), no credentials, default port."""
    try:
        parts = urlsplit(raw.strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https"):
        return None
    if parts.username or parts.password or port not in (None, 80, 443):
        return None
    return parts


def host_allowed(url: str) -> bool:
    """True if a redirect may go to this URL (any platform or short-link host)."""
    parts = _parts(url)
    if parts is None:
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    return _split_host(host) in _HOSTS or host in _SHORT_HOSTS


def parse_url(raw: str) -> Link | None:
    """Return a Link for a supported post URL (maybe needing resolution), else None."""
    parts = _parts(raw)
    if parts is None:
        return None
    full_host = (parts.hostname or "").lower().rstrip(".")
    path = re.sub(r"/{2,}", "/", parts.path or "/")

    if full_host in _SHORT_HOSTS:  # t.co: exact host only
        m = _TCO_RE.match(path)
        if not m:
            return None
        return Link(_SHORT_HOSTS[full_host], f"https://t.co/{m.group(1)}", "", needs_resolve=True)

    platform = _HOSTS.get(_split_host(full_host))
    if platform is None:
        return None

    if platform == INSTAGRAM:
        # Before _IG_RE: "/share/reel/<code>" would otherwise look like "/<user>/reel/<code>",
        # but a share code is not the post's code.
        m = _IG_SHARE_RE.match(path)
        if m:
            return Link(INSTAGRAM, f"https://www.instagram.com{path.rstrip('/')}/", "", needs_resolve=True)
        m = _IG_RE.match(path)
        if m:
            kind, code = m.groups()
            kind = "reel" if kind == "reels" else kind
            return Link(INSTAGRAM, f"https://www.instagram.com/{kind}/{code}/", code)
        return None

    if platform == X:
        m = _X_RE.match(path)
        if not m:
            return None
        user, status_id = m.groups()
        user = user or "i"
        return Link(X, f"https://x.com/{user}/status/{status_id}", status_id)

    if platform == YOUTUBE:
        return _parse_youtube(_split_host(full_host), path, parts.query)

    m = _TH_POST_RE.match(path)
    if m:
        user, code = m.groups()
        return Link(THREADS, f"https://www.threads.com/@{user}/post/{code}", code)
    m = _TH_SHORT_RE.match(path)
    if m:
        (code,) = m.groups()
        return Link(THREADS, f"https://www.threads.com/t/{code}", code)
    m = _TH_SHARE_RE.match(path)
    if m:
        (code,) = m.groups()
        return Link(THREADS, f"https://www.threads.com/share/{code}", "", needs_resolve=True)
    return None


def _parse_youtube(host: str, path: str, query: str) -> Link | None:
    """watch?v=, /shorts/, /live/, /embed/, /v/, youtu.be/<id>. Playlists, channels: no."""
    video_id, kind = None, "watch"
    if host == "youtu.be":
        m = _YT_SHORT_RE.match(path)
        video_id = m and m.group(1)
    elif path.rstrip("/") == "/watch":
        ids = parse_qs(query).get("v") or []
        video_id = ids[0] if ids and _YT_ID_RE.match(ids[0]) else None
    else:
        m = _YT_PATH_RE.match(path)
        if m:
            video_id = m.group(2)
            kind = "shorts" if m.group(1) == "shorts" else "watch"
    if not video_id:
        return None
    url = (f"https://www.youtube.com/shorts/{video_id}" if kind == "shorts"
           else f"https://www.youtube.com/watch?v={video_id}")
    return Link(YOUTUBE, url, video_id)


def find_link(text: str | None) -> Link | None:
    """Return the first supported link in the text, ignoring everything else."""
    if not text:
        return None
    for match in _URL_RE.finditer(text):
        link = parse_url(match.group(0).rstrip(_TRAILING))
        if link:
            return link
    return None


# --------------------------------------------------------------------------- redirects


@dataclass
class Hop:
    status: int
    location: str | None = None
    body: str = ""


# fetch(url, timeout_seconds) -> Hop. Must NOT follow redirects itself.
Fetcher = Callable[[str, float], Hop]

_META_URL_RES = (
    re.compile(r'<meta[^>]+http-equiv=["\']?refresh["\']?[^>]+content=["\'][^"\']*?url=([^"\'>\s]+)', re.I),
    re.compile(r'<link[^>]+rel=["\']canonical["\'][^>]+href=["\']([^"\']+)', re.I),
    re.compile(r'<meta[^>]+property=["\']og:url["\'][^>]+content=["\']([^"\']+)', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:url["\']', re.I),
)


def _url_in_body(body: str) -> str | None:
    """Some hosts answer 200 with the target in a meta refresh / canonical / og:url."""
    for rx in _META_URL_RES:
        m = rx.search(body)
        if m:
            return html_lib.unescape(m.group(1))
    return None


def curl_fetch(url: str, timeout: float) -> Hop:
    """One request, no automatic redirects. Default fetcher."""
    from curl_cffi import requests

    host = (urlsplit(url).hostname or "").lower()
    kwargs: dict = {"timeout": timeout, "allow_redirects": False, "stream": True}
    if host in _SHORT_HOSTS:
        # t.co answers a plain client with a 301; a browser gets an HTML page.
        kwargs["headers"] = {"User-Agent": "curl/8.5.0"}
    else:
        kwargs["impersonate"] = "chrome"
    resp = requests.get(url, **kwargs)
    try:
        body = b""
        if not (300 <= resp.status_code < 400):
            for chunk in resp.iter_content(chunk_size=64 * 1024):
                body += chunk
                if len(body) >= _MAX_BODY:
                    break
        return Hop(resp.status_code, resp.headers.get("location"), body.decode("utf-8", "replace"))
    finally:
        resp.close()


def resolve_link(link: Link, fetch: Fetcher = curl_fetch, clock=time.monotonic) -> Link | None:
    """Follow a short/share link to the real post link.

    Every URL is checked against the host allowlist *before* it is requested,
    at most MAX_REDIRECTS redirects are followed, and the whole resolution must
    finish within RESOLVE_TIMEOUT seconds. Resolution stops as soon as a direct
    post URL is reached: the post page itself is not requested here.
    """
    if not link.needs_resolve:
        return link
    deadline = clock() + RESOLVE_TIMEOUT
    url = link.url
    for hop_no in range(MAX_REDIRECTS + 1):
        if not host_allowed(url):
            log.info("resolve: refusing host of %s", url)
            return None
        remaining = deadline - clock()
        if remaining <= 0:
            log.info("resolve: timed out for %s", link.url)
            return None
        try:
            hop = fetch(url, remaining)
        except Exception as exc:  # network errors, timeouts
            log.info("resolve: request failed for %s: %s", url, exc)
            return None

        if 300 <= hop.status < 400 and hop.location:
            if hop_no == MAX_REDIRECTS:
                log.info("resolve: too many redirects for %s", link.url)
                return None
            target = urljoin(url, hop.location)
        elif hop.status == 200:
            target = _url_in_body(hop.body)
            if not target:
                return None
            target = urljoin(url, target)
        else:
            log.info("resolve: HTTP %s for %s", hop.status, url)
            return None

        if not host_allowed(target):
            log.info("resolve: %s redirected to a disallowed host", link.url)
            return None
        result = parse_url(target)
        if result is not None and not result.needs_resolve:
            return result
        if hop.status == 200:
            return None  # page pointed at itself or at another short link: give up
        url = target
    return None
