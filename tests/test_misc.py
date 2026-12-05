"""Limits, caption, texts, error mapping, format choice."""

import pytest

from bot import errors
from bot.detect import parse_url
from bot.extract import best_image_url, choose_format, estimate_size, x_media, x_photo_url
from bot.handlers import build_caption
from bot.limits import FailureStreak, FileIdCache, RateLimiter
from bot.texts import TEXTS, pick_lang, t


def test_rate_limiter_sliding_window():
    now = [0.0]
    rl = RateLimiter(2, 60, clock=lambda: now[0])
    assert rl.allow(1) and rl.allow(1)
    assert not rl.allow(1)
    assert rl.allow(2)  # other user unaffected
    now[0] = 61
    assert rl.allow(1)


def test_cache_drops_oldest():
    c = FileIdCache(2)
    c.put(("x", "1"), ("video", "a", ""))
    c.put(("x", "2"), ("video", "b", ""))
    c.put(("x", "3"), ("video", "c", ""))
    assert c.get(("x", "1")) is None and len(c) == 2


def test_failure_streak():
    s = FailureStreak(3)
    assert not s.failure("x") and not s.failure("x")
    s.success("x")
    assert not s.failure("x") and not s.failure("x") and s.failure("x")


def test_caption_limit():
    link = parse_url("https://x.com/NASA/status/1790000000000000000")
    assert build_caption("@NASA", link) == "@NASA · X\nhttps://x.com/NASA/status/1790000000000000000"
    long = build_caption("A" * 500, link)
    assert len(long) <= 200 and long.endswith(link.url)
    assert build_caption(None, link) == "X\n" + link.url


def test_languages_complete():
    keys = set(TEXTS["en"])
    for lang in ("uz", "ru"):
        assert set(TEXTS[lang]) == keys
    for code in errors.ERROR_CODES:
        assert code in keys
    for lang in ("uz", "ru", "en"):
        assert "YouTube" in t(lang, "start") and "YouTube" in t(lang, "unsupported_url")
        help_text = t(lang, "help", limit=49, minutes=15)
        assert "49" in help_text and "15" in help_text and "youtu.be" in help_text
    assert pick_lang("uz") == "uz" and pick_lang("ru-RU") == "ru" and pick_lang("de") == "en"
    assert pick_lang(None) == "en"


@pytest.mark.parametrize(
    "msg, code",
    [
        ("ERROR: [Instagram] C1: Requested content is not available, rate-limit reached or login required", errors.RATE_LIMITED),
        ("ERROR: [Instagram] abc: Instagram sent an empty media response. Check if this post is accessible in your browser without being logged-in. Use --cookies", errors.PRIVATE_OR_LOGIN),
        ("ERROR: [twitter] 123: No video could be found in this tweet", errors.NO_MEDIA),
        ("ERROR: [twitter] 123: NSFW tweet requires authentication. Use --cookies", errors.PRIVATE_OR_LOGIN),
        ("ERROR: [Instagram] x: There is no video in this post", errors.NO_MEDIA),
        ("HTTP Error 429: Too Many Requests", errors.RATE_LIMITED),
        ("ERROR: Unsupported URL: https://x.com/home", errors.UNSUPPORTED_URL),
        ("ERROR: something weird happened", errors.EXTRACT_FAILED),
    ],
)
def test_error_mapping(msg, code):
    assert errors.classify_message(msg) == code


def _fmt(fid, height, size, vcodec="avc1", acodec="mp4a", ext="mp4"):
    return {"format_id": fid, "url": f"https://video.twimg.com/{fid}.mp4", "ext": ext, "height": height,
            "width": height * 16 // 9, "filesize": size, "vcodec": vcodec, "acodec": acodec, "protocol": "https"}


def _info(formats, duration=60):
    return {"id": "1", "title": "t", "extractor": "twitter", "extractor_key": "Twitter",
            "webpage_url": "https://x.com/a/status/1", "duration": duration, "formats": formats}


MB = 1024 * 1024
OPTS = {"quiet": True, "no_warnings": True}


def test_choose_best_that_fits():
    info = _info([_fmt("360", 360, 5 * MB), _fmt("720", 720, 20 * MB), _fmt("1080", 1080, 40 * MB)])
    spec, known = choose_format(info, OPTS, 49 * MB)
    assert known and "1080" in spec


def test_choose_steps_down():
    info = _info([_fmt("360", 360, 5 * MB), _fmt("720", 720, 30 * MB), _fmt("1080", 1080, 90 * MB)])
    spec, known = choose_format(info, OPTS, 49 * MB)
    assert known and "height<=?720" in spec


def test_choose_too_large():
    info = _info([_fmt("360", 360, 60 * MB), _fmt("1080", 1080, 200 * MB)])
    with pytest.raises(errors.BotError) as e:
        choose_format(info, OPTS, 49 * MB)
    assert e.value.code == errors.TOO_LARGE


def test_choose_too_large_when_lower_heights_missing():
    info = _info([_fmt("1080", 1080, 200 * MB)])
    with pytest.raises(errors.BotError) as e:
        choose_format(info, OPTS, 49 * MB)
    assert e.value.code == errors.TOO_LARGE


def test_choose_unknown_size_caps_720():
    info = _info([_fmt("720", 720, None), _fmt("1080", 1080, None)], duration=None)
    spec, known = choose_format(info, OPTS, 49 * MB)
    assert not known and "height<=?720" in spec


def test_estimate_from_bitrate():
    assert estimate_size({"tbr": 800}, 100) == 10_000_000
    assert estimate_size({"requested_formats": [{"filesize": 10}, {"filesize_approx": 5}]}, None) == 15
    assert estimate_size({}, None) is None


def test_best_image_url_picks_largest():
    entry = {"thumbnails": [{"url": "s", "width": 320, "height": 400}, {"url": "l", "width": 1080, "height": 1350},
                            {"url": "m", "width": 640, "height": 800}]}
    assert best_image_url(entry) == "l"
    assert best_image_url({"thumbnails": [{"url": "a"}, {"url": "b"}]}) == "b"
    assert best_image_url({"thumbnail": "t"}) == "t"


def test_x_media_and_photo_url():
    status = {
        "extended_entities": {"media": [
            {"type": "photo", "media_url_https": "https://pbs.twimg.com/media/AAA.jpg"},
            {"type": "video"},
        ]},
        "quoted_status": {"extended_entities": {"media": [
            {"type": "photo", "media_url_https": "https://pbs.twimg.com/media/BBB.png?x=1"}]}},
    }
    media = x_media(status)
    assert [m["type"] for m in media] == ["photo", "video", "photo"]
    assert x_photo_url(media[0]) == "https://pbs.twimg.com/media/AAA.jpg?name=orig"
    assert x_photo_url(media[2]) == "https://pbs.twimg.com/media/BBB.png?name=orig"


@pytest.mark.parametrize("n, sizes", [(2, [2]), (10, [10]), (11, [6, 5]), (19, [10, 9]), (20, [10, 10])])
def test_album_split(n, sizes):
    from bot.handlers import _split
    assert [len(c) for c in _split(list(range(n)))] == sizes


def test_youtube_live_stream_rejected(monkeypatch, tmp_path):
    import yt_dlp
    from bot.config import Settings
    from bot.detect import parse_url
    from bot.extract import fetch_media

    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info",
                        lambda self, url, download=True, **kw: {"id": "x", "is_live": True, "live_status": "is_live"})
    s = Settings(bot_token="1:x", tmp_dir=tmp_path)
    with pytest.raises(errors.BotError) as e:
        fetch_media(parse_url("https://youtu.be/dQw4w9WgXcQ"), tmp_path, s)
    assert e.value.code == errors.UNSUPPORTED_URL


def test_youtube_gets_js_runtime_and_only_youtube_extractor(monkeypatch, tmp_path):
    import yt_dlp
    from bot import extract
    from bot.config import Settings
    from bot.detect import parse_url

    seen = {}

    def fake(self, url, download=True, **kw):
        seen.update(self.params)
        return {"id": "x", "duration": 5000, "formats": [{"format_id": "18", "url": "https://r1.googlevideo.com/v", "vcodec": "avc1"}]}
    monkeypatch.setattr(yt_dlp.YoutubeDL, "extract_info", fake)
    s = Settings(bot_token="1:x", tmp_dir=tmp_path)
    with pytest.raises(errors.BotError) as e:  # 5000 s > 900 s
        extract.fetch_media(parse_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"), tmp_path, s)
    assert e.value.code == errors.TOO_LARGE
    assert seen["allowed_extractors"] == ["youtube"]
    assert seen["js_runtimes"] == extract.js_runtimes()
