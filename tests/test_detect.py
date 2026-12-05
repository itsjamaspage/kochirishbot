import pytest

from bot.detect import INSTAGRAM, THREADS, X, find_link, parse_url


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
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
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
