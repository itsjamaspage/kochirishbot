from pathlib import Path

import pytest

from bot.extract import media_host_ok
from bot.threads import parse_threads_html

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_video_post():
    post = parse_threads_html(load("threads_video_post.html"), "DAbCdEfGhIj")
    assert post is not None and len(post.media) == 1
    m = post.media[0]
    assert m.kind == "video" and "main_hd.mp4" in m.url  # largest entry wins
    assert (m.width, m.height) == (1080, 1920)
    assert post.username == "zuck"
    assert post.caption == "Hello from Threads 🎬"


def test_photo_post_takes_full_size_image_not_reply_video():
    post = parse_threads_html(load("threads_photo_post.html"), "DPhoto12345")
    assert post is not None and len(post.media) == 1
    m = post.media[0]
    assert m.kind == "photo" and m.url.endswith("DPhoto12345_1080.jpg")
    assert (m.width, m.height) == (1080, 1350)


def test_carousel_keeps_order_and_kinds():
    post = parse_threads_html(load("threads_carousel_post.html"), "DCarousel99")
    assert post is not None
    assert [m.kind for m in post.media] == ["photo", "video", "photo"]
    assert post.media[0].url.endswith("c1_1080.jpg")
    assert "main_hd.mp4" in post.media[1].url
    assert post.media[2].url.endswith("c3_1080.jpg")


def test_text_only_post_has_no_media():
    # The post itself has nothing; a reply on the page has a video. Must be None.
    assert parse_threads_html(load("threads_text_post.html"), "DTxtOnly123") is None


def test_unknown_code_falls_back_to_first_post():
    post = parse_threads_html(load("threads_video_post.html"), "DoesNotExist")
    assert post is not None and "main_hd.mp4" in post.video_url


def test_no_json_at_all():
    assert parse_threads_html("<html><body>Log in to Threads</body></html>", "abc") is None


def test_versions_without_dimensions_take_first():
    html = (
        '<script type="application/json" data-sjs>'
        '{"a":[{"b":{"code":"X1","user":{"username":"u"},"video_versions":['
        '{"url":"https://a.cdninstagram.com/first.mp4"},{"url":"https://a.cdninstagram.com/second.mp4"}]}}]}'
        "</script>"
    )
    post = parse_threads_html(html, "X1")
    assert post and post.video_url.endswith("first.mp4") and post.username == "u"


@pytest.mark.parametrize(
    "url, ok",
    [
        ("https://scontent.cdninstagram.com/v.mp4", True),
        ("https://video-fra3-1.xx.fbcdn.net/v.mp4", True),
        ("https://pbs.twimg.com/media/abc.jpg?name=orig", True),
        ("http://scontent.cdninstagram.com/v.mp4", False),
        ("https://cdninstagram.com.evil.net/v.mp4", False),
        ("https://eviltwimg.com/v.mp4", False),
        ("https://evil.com/v.mp4", False),
    ],
)
def test_media_host_allowlist(url, ok):
    assert media_host_ok(url) is ok
