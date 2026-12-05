import pytest

from bot.detect import INSTAGRAM, THREADS, X, YOUTUBE, find_link, parse_url


@pytest.mark.parametrize(
    "raw, platform, clean, post_id",
    [
        # Instagram
        ("https://www.instagram.com/reel/C1a2B3c4D5e/?igsh=MTc4MmM1YmI2Ng==", INSTAGRAM,
         "https://www.instagram.com/reel/C1a2B3c4D5e/", "C1a2B3c4D5e"),
        ("https://instagram.com/reels/C1a2B3c4D5e", INSTAGRAM,
         "https://www.instagram.com/reel/C1a2B3c4D5e/", "C1a2B3c4D5e"),
        ("https://m.instagram.com/p/Cx-Y_z12345/?utm_source=ig_web_copy_link", INSTAGRAM,
         "https://www.instagram.com/p/Cx-Y_z12345/", "Cx-Y_z12345"),
        ("http://www.instagram.com/tv/B9abcdefGHI/", INSTAGRAM,
         "https://www.instagram.com/tv/B9abcdefGHI/", "B9abcdefGHI"),
        ("https://www.instagram.com/some.user/reel/C1a2B3c4D5e/", INSTAGRAM,
         "https://www.instagram.com/reel/C1a2B3c4D5e/", "C1a2B3c4D5e"),
        # X / Twitter
        ("https://x.com/NASA/status/1790000000000000000?s=20&t=abcDEF", X,
         "https://x.com/NASA/status/1790000000000000000", "1790000000000000000"),
        ("https://twitter.com/NASA/status/1790000000000000000", X,
         "https://x.com/NASA/status/1790000000000000000", "1790000000000000000"),
        ("https://mobile.twitter.com/NASA/status/1790000000000000000?ref_src=twsrc%5Etfw", X,
         "https://x.com/NASA/status/1790000000000000000", "1790000000000000000"),
        ("https://www.x.com/NASA/status/1790000000000000000/video/1", X,
         "https://x.com/NASA/status/1790000000000000000", "1790000000000000000"),
        ("https://x.com/i/status/1790000000000000000", X,
         "https://x.com/i/status/1790000000000000000", "1790000000000000000"),
        ("https://twitter.com/i/web/status/1790000000000000000", X,
         "https://x.com/i/status/1790000000000000000", "1790000000000000000"),
        # Threads
        ("https://www.threads.net/@zuck/post/DAbCdEfGhIj?xmt=AQGz", THREADS,
         "https://www.threads.com/@zuck/post/DAbCdEfGhIj", "DAbCdEfGhIj"),
        ("https://threads.com/@some.user_1/post/DAbCdEfGhIj/", THREADS,
         "https://www.threads.com/@some.user_1/post/DAbCdEfGhIj", "DAbCdEfGhIj"),
        ("https://www.threads.net/t/DAbCdEfGhIj", THREADS,
         "https://www.threads.com/t/DAbCdEfGhIj", "DAbCdEfGhIj"),
        ("HTTPS://WWW.THREADS.COM/@zuck/post/DAbCdEfGhIj", THREADS,
         "https://www.threads.com/@zuck/post/DAbCdEfGhIj", "DAbCdEfGhIj"),
    ],
)
def test_valid(raw, platform, clean, post_id):
    link = parse_url(raw)
    assert link is not None
    assert (link.platform, link.url, link.post_id) == (platform, clean, post_id)


@pytest.mark.parametrize(
    "raw",
    [
        "ftp://x.com/NASA/status/1790000000000000000",
        "javascript:alert(1)",
        "https://evil.com/NASA/status/1790000000000000000",
        "https://x.com.evil.com/NASA/status/1790000000000000000",
        "https://evilx.com/NASA/status/1790000000000000000",
        "https://instagram.com.attacker.net/reel/C1a2B3c4D5e/",
        "https://user:pass@x.com/NASA/status/1790000000000000000",
        "https://x.com:8443/NASA/status/1790000000000000000",
        "https://api.x.com/NASA/status/1790000000000000000",
        "https://www.tiktok.com/@user/video/123",
        # right host, not a post
        "https://www.instagram.com/",
        "https://www.instagram.com/nasa/",
        "https://www.instagram.com/stories/nasa/3300000000000000000/",
        "https://www.instagram.com/explore/tags/cats/",
        "https://x.com/NASA",
        "https://x.com/NASA/status/notanumber",
        "https://x.com/home",
        "https://www.threads.net/@zuck",
        "https://www.threads.net/",
    ],
)
def test_invalid(raw):
    assert parse_url(raw) is None


def test_find_first_supported_link_in_text():
    text = (
        "look at this https://youtube.com/watch?v=1 and "
        "(https://x.com/NASA/status/1790000000000000000?s=46). also "
        "https://www.instagram.com/reel/C1a2B3c4D5e/"
    )
    link = find_link(text)
    assert link and link.platform == X and link.post_id == "1790000000000000000"


def test_find_link_trailing_punctuation():
    link = find_link("Reel: https://www.instagram.com/reel/C1a2B3c4D5e/?igsh=abc.")
    assert link and link.url == "https://www.instagram.com/reel/C1a2B3c4D5e/"


@pytest.mark.parametrize("text", [None, "", "hello", "x.com/NASA/status/1790000000000000000", "https://example.com"])
def test_find_link_none(text):
    assert find_link(text) is None


# --------------------------------------------------------------------------- new hosts / paths

from bot.detect import MAX_REDIRECTS, Hop, Link, host_allowed, resolve_link  # noqa: E402


@pytest.mark.parametrize(
    "raw, clean",
    [
        ("https://mobile.twitter.com/NASA/status/1790000000000000000", "https://x.com/NASA/status/1790000000000000000"),
        ("https://fxtwitter.com/NASA/status/1790000000000000000", "https://x.com/NASA/status/1790000000000000000"),
        ("https://www.fxtwitter.com/NASA/status/1790000000000000000/video/1", "https://x.com/NASA/status/1790000000000000000"),
        ("https://vxtwitter.com/NASA/status/1790000000000000000?s=20", "https://x.com/NASA/status/1790000000000000000"),
        ("https://fixupx.com/NASA/status/1790000000000000000", "https://x.com/NASA/status/1790000000000000000"),
        ("https://x.com/i/status/1790000000000000000", "https://x.com/i/status/1790000000000000000"),
        ("https://x.com/i/web/status/1790000000000000000", "https://x.com/i/status/1790000000000000000"),
        ("https://fixupx.com/i/web/status/1790000000000000000", "https://x.com/i/status/1790000000000000000"),
    ],
)
def test_x_mirrors_rewritten_without_network(raw, clean):
    link = parse_url(raw)
    assert link and link.platform == X and link.url == clean and not link.needs_resolve


@pytest.mark.parametrize(
    "raw, platform, url",
    [
        ("https://www.threads.com/share/F7leQVaV-", THREADS, "https://www.threads.com/share/F7leQVaV-"),
        ("https://threads.net/share/F7leQVaV-/?xmt=abc", THREADS, "https://www.threads.com/share/F7leQVaV-"),
        ("https://t.co/AbC123xyZ", X, "https://t.co/AbC123xyZ"),
        ("http://t.co/AbC123xyZ?amp=1", X, "https://t.co/AbC123xyZ"),
        ("https://www.instagram.com/share/reel/BAabc-12_/", INSTAGRAM, "https://www.instagram.com/share/reel/BAabc-12_/"),
        ("https://www.instagram.com/share/BAabc-12_", INSTAGRAM, "https://www.instagram.com/share/BAabc-12_/"),
    ],
)
def test_short_links_need_resolution(raw, platform, url):
    link = parse_url(raw)
    assert link and link.needs_resolve and link.platform == platform and link.url == url and link.post_id == ""


@pytest.mark.parametrize(
    "raw",
    [
        "https://www.t.co/AbC123xyZ",  # t.co only as the exact host
        "https://t.co.evil.com/AbC123xyZ",
        "https://t.co/",
        "https://t.co/a/b",
        "https://fxtwitter.com.evil.com/NASA/status/1",
        "https://notfxtwitter.com/NASA/status/1",
        "https://fxtwitter.com/NASA",
        "https://www.threads.com/share/",
        "https://www.threads.com/share/a/b",
    ],
)
def test_short_link_invalid(raw):
    assert parse_url(raw) is None


def test_find_link_threads_share_in_text():
    link = find_link("look https://www.threads.com/share/F7leQVaV- !!")
    assert link and link.needs_resolve and link.platform == THREADS


# --------------------------------------------------------------------------- resolver


class FakeNet:
    """Scripted responses; records every URL actually requested."""

    def __init__(self, routes, tick=0.0):
        self.routes = routes
        self.requested = []
        self.now = 0.0
        self.tick = tick

    def clock(self):
        return self.now

    def fetch(self, url, timeout):
        self.requested.append((url, timeout))
        self.now += self.tick
        hop = self.routes.get(url)
        if isinstance(hop, Exception):
            raise hop
        return hop or Hop(404)


SHARE = parse_url("https://www.threads.com/share/F7leQVaV-")
TCO = parse_url("https://t.co/AbC123xyZ")


def test_resolve_threads_share_redirect():
    net = FakeNet({SHARE.url: Hop(302, "/@zuck/post/DAbCdEfGhIj?xmt=123")})
    link = resolve_link(SHARE, net.fetch, net.clock)
    assert link == Link(THREADS, "https://www.threads.com/@zuck/post/DAbCdEfGhIj", "DAbCdEfGhIj")
    assert [u for u, _ in net.requested] == [SHARE.url]  # the post page itself is not fetched


def test_resolve_threads_share_via_page_meta():
    body = '<html><head><link rel="canonical" href="https://www.threads.com/@zuck/post/DAbCdEfGhIj"></head></html>'
    net = FakeNet({SHARE.url: Hop(200, body=body)})
    assert resolve_link(SHARE, net.fetch, net.clock).post_id == "DAbCdEfGhIj"


def test_resolve_og_url_and_meta_refresh():
    og = '<meta property="og:url" content="https://www.threads.net/@a.b/post/Code_1-x" />'
    net = FakeNet({SHARE.url: Hop(200, body=og)})
    assert resolve_link(SHARE, net.fetch, net.clock).url == "https://www.threads.com/@a.b/post/Code_1-x"
    refresh = '<META http-equiv="refresh" content="0;URL=https://twitter.com/NASA/status/42?s=1">'
    net = FakeNet({TCO.url: Hop(200, body=refresh)})
    assert resolve_link(TCO, net.fetch, net.clock).url == "https://x.com/NASA/status/42"


def test_resolve_tco_chain_to_threads_share():
    net = FakeNet({
        TCO.url: Hop(301, "https://www.threads.com/share/F7leQVaV-"),
        SHARE.url: Hop(302, "https://www.threads.com/@zuck/post/DAbCdEfGhIj"),
    })
    assert resolve_link(TCO, net.fetch, net.clock).post_id == "DAbCdEfGhIj"
    assert len(net.requested) == 2


def test_resolve_tco_to_tweet_with_mirror_host():
    net = FakeNet({TCO.url: Hop(301, "https://fxtwitter.com/NASA/status/1790000000000000000/video/1")})
    assert resolve_link(TCO, net.fetch, net.clock).url == "https://x.com/NASA/status/1790000000000000000"


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.com/@zuck/post/DAbCdEfGhIj",
        "http://169.254.169.254/latest/meta-data/",
        "http://127.0.0.1:8080/",
        "https://x.com.evil.com/NASA/status/1",
        "file:///etc/passwd",
        "https://user:pw@www.threads.com/@zuck/post/A",
        "https://www.threads.com:8443/@zuck/post/A",
    ],
)
def test_resolve_never_requests_disallowed_host(target):
    net = FakeNet({TCO.url: Hop(301, target)})
    assert resolve_link(TCO, net.fetch, net.clock) is None
    assert [u for u, _ in net.requested] == [TCO.url]


def test_resolve_disallowed_host_from_page_body_not_requested():
    net = FakeNet({SHARE.url: Hop(200, body='<link rel="canonical" href="https://evil.com/@zuck/post/X">')})
    assert resolve_link(SHARE, net.fetch, net.clock) is None
    assert len(net.requested) == 1


def test_resolve_max_redirects():
    # share -> share2 -> share3 -> share4 (a 4th redirect) -> post: refused
    chain = [f"https://www.threads.com/share/S{i}" for i in range(5)]
    routes = {chain[i]: Hop(302, chain[i + 1]) for i in range(4)}
    net = FakeNet(routes)
    assert resolve_link(parse_url(chain[0]), net.fetch, net.clock) is None
    assert len(net.requested) == MAX_REDIRECTS + 1
    # exactly MAX_REDIRECTS redirects is fine
    routes = {chain[i]: Hop(302, chain[i + 1]) for i in range(MAX_REDIRECTS - 1)}
    routes[chain[MAX_REDIRECTS - 1]] = Hop(302, "https://www.threads.com/@zuck/post/Done1")
    net = FakeNet(routes)
    assert resolve_link(parse_url(chain[0]), net.fetch, net.clock).post_id == "Done1"


def test_resolve_redirect_loop_stops():
    net = FakeNet({SHARE.url: Hop(302, SHARE.url)})
    assert resolve_link(SHARE, net.fetch, net.clock) is None
    assert len(net.requested) == MAX_REDIRECTS + 1


def test_resolve_total_timeout():
    chain = [f"https://www.threads.com/share/S{i}" for i in range(4)]
    net = FakeNet({chain[i]: Hop(302, chain[i + 1]) for i in range(3)}, tick=6.0)
    assert resolve_link(parse_url(chain[0]), net.fetch, net.clock) is None
    assert len(net.requested) == 2  # 0s + 6s; at 12s the 10s budget is gone
    assert net.requested[0][1] == 10.0 and net.requested[1][1] == pytest.approx(4.0)


@pytest.mark.parametrize("hop", [Hop(404), Hop(500), Hop(302, None), Hop(200, body="<html>login</html>"), TimeoutError("slow")])
def test_resolve_failures_return_none(hop):
    net = FakeNet({SHARE.url: hop})
    assert resolve_link(SHARE, net.fetch, net.clock) is None


def test_resolve_passthrough_for_direct_links():
    link = parse_url("https://x.com/NASA/status/1")
    assert resolve_link(link, lambda *a: pytest.fail("no request expected")) is link


def test_host_allowed():
    assert host_allowed("https://t.co/x") and host_allowed("https://www.threads.net/x")
    assert host_allowed("https://vxtwitter.com/x")
    assert not host_allowed("https://www.t.co/x") and not host_allowed("https://evil.com/")
    assert not host_allowed("ftp://x.com/") and not host_allowed("https://x.com:444/")


# --------------------------------------------------------------------------- YouTube

W = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
S = "https://www.youtube.com/shorts/dQw4w9WgXcQ"


@pytest.mark.parametrize(
    "raw, clean",
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", W),
        ("https://youtube.com/watch?v=dQw4w9WgXcQ&list=PL123&index=2&t=42s&si=abc", W),
        ("https://m.youtube.com/watch?feature=share&v=dQw4w9WgXcQ", W),
        ("https://music.youtube.com/watch?v=dQw4w9WgXcQ&si=x", W),
        ("http://www.youtube.com/watch/?v=dQw4w9WgXcQ", W),
        ("https://youtu.be/dQw4w9WgXcQ?si=TrAcKiNg&t=10", W),
        ("https://www.youtube.com/shorts/dQw4w9WgXcQ?feature=share", S),
        ("https://youtube.com/shorts/dQw4w9WgXcQ/", S),
        ("https://www.youtube.com/live/dQw4w9WgXcQ?si=x", W),
        ("https://www.youtube.com/embed/dQw4w9WgXcQ", W),
        ("https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?start=3", W),
        ("https://www.youtube.com/v/dQw4w9WgXcQ", W),
    ],
)
def test_youtube_valid(raw, clean):
    link = parse_url(raw)
    assert link and link.platform == YOUTUBE and link.url == clean and link.post_id == "dQw4w9WgXcQ"
    assert not link.needs_resolve and link.platform_name == "YouTube"


@pytest.mark.parametrize(
    "raw",
    [
        "https://www.youtube.com/",
        "https://www.youtube.com/watch",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQX",  # 12 chars
        "https://www.youtube.com/watch?list=PL123",
        "https://www.youtube.com/playlist?list=PL123",
        "https://www.youtube.com/@NASA",
        "https://www.youtube.com/channel/UC_x5XG1OV2P6uZZ5FSM9Ttw",
        "https://www.youtube.com/results?search_query=cats",
        "https://youtu.be/",
        "https://youtu.be/dQw4w9WgXcQ/extra",
        "https://www.youtube.com.evil.com/watch?v=dQw4w9WgXcQ",
        "https://music.instagram.com/reel/C1a2B3c4D5e/",
        "https://gaming.youtube.com/watch?v=dQw4w9WgXcQ",
    ],
)
def test_youtube_invalid(raw):
    assert parse_url(raw) is None


def test_tco_to_youtube_resolves_without_fetching_youtube():
    net = FakeNet({TCO.url: Hop(301, "https://youtu.be/dQw4w9WgXcQ")})
    assert resolve_link(TCO, net.fetch, net.clock).url == W
    assert len(net.requested) == 1
