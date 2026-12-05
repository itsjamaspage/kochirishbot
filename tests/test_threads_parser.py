from pathlib import Path

import pytest

from bot import errors
from bot.threads import _media_host_ok, parse_threads_html

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parses_main_post_video():
    post = parse_threads_html(load("threads_video_post.html"), "DAbCdEfGhIj")
    assert post is not None
    assert post.video_url.startswith("https://scontent.cdninstagram.com/")
    assert "main_hd.mp4" in post.video_url  # largest entry wins
    assert (post.width, post.height) == (1080, 1920)
    assert post.username == "zuck"
    assert post.caption == "Hello from Threads 🎬"
    assert post.thumbnail_url and "thumb_DAbCdEfGhIj.jpg" in post.thumbnail_url


def test_reply_video_is_not_taken_for_text_post():
    # The post itself has no video; a reply on the page does. Must be no_video.
    assert parse_threads_html(load("threads_text_post.html"), "DTxtOnly123") is None


def test_unknown_code_falls_back_to_first_video():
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
        ("http://scontent.cdninstagram.com/v.mp4", False),
        ("https://cdninstagram.com.evil.net/v.mp4", False),
        ("https://evil.com/v.mp4", False),
    ],
)
def test_media_host_allowlist(url, ok):
    assert _media_host_ok(url) is ok


def test_error_codes_exist():
    assert errors.NO_VIDEO in errors.ERROR_CODES
