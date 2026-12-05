"""Handler flow with a fake Bot: no network, no Telegram."""

import asyncio
import datetime as dt
import itertools

import pytest
from aiogram import Bot
from aiogram.methods import (
    DeleteMessage, EditMessageText, SendChatAction, SendMediaGroup, SendMessage, SendPhoto, SendVideo,
)
from aiogram.types import Chat, InputMediaPhoto, InputMediaVideo, Message, PhotoSize, User, Video

from bot import errors, handlers
from bot.config import Settings
from bot.extract import MediaItem, MediaResult
from bot.handlers import Services, on_message

TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
_ids = itertools.count(1000)


class FakeBot(Bot):
    def __init__(self):
        super().__init__(TOKEN)
        self.calls = []

    async def __call__(self, method, request_timeout=None):
        self.calls.append(method)
        if isinstance(method, SendMediaGroup):
            return [self._msg(method.chat_id, "photo" if isinstance(m, InputMediaPhoto) else "video")
                    for m in method.media]
        if isinstance(method, SendPhoto):
            return self._msg(method.chat_id, "photo")
        if isinstance(method, SendVideo):
            return self._msg(method.chat_id, "video")
        if isinstance(method, SendMessage):
            return self._msg(method.chat_id, None, text=method.text)
        return True

    def _msg(self, chat_id, kind, text=None):
        n = next(_ids)
        return Message(
            message_id=n, date=dt.datetime.now(), chat=Chat(id=chat_id, type="private"), text=text,
            video=Video(file_id=f"VID{n}", file_unique_id="u", width=1, height=1, duration=1) if kind == "video" else None,
            photo=[PhotoSize(file_id=f"small{n}", file_unique_id="s", width=90, height=90),
                   PhotoSize(file_id=f"PHO{n}", file_unique_id="p", width=1080, height=1080)] if kind == "photo" else None,
        ).as_(self)

    def of(self, kind):
        return [c for c in self.calls if isinstance(c, kind)]


def make_message(bot, text, chat_type="private", lang="en"):
    return Message(
        message_id=1, date=dt.datetime.now(), text=text,
        chat=Chat(id=-100 if chat_type != "private" else 42, type=chat_type),
        from_user=User(id=42, is_bot=False, first_name="J", language_code=lang),
    ).as_(bot)


@pytest.fixture
def services(tmp_path):
    s = Settings(bot_token=TOKEN, tmp_dir=tmp_path / "tmp", cookies_dir=tmp_path / "cookies", rate_limit_per_min=3)
    s.tmp_dir.mkdir()
    return Services.from_settings(s)


def run(coro):
    return asyncio.run(coro)


def fake_fetch_ok(calls, kinds=("video",)):
    def fetch(link, workdir, settings):
        calls.append(link)
        items = []
        for i, kind in enumerate(kinds):
            p = workdir / (f"item{i}.mp4" if kind == "video" else f"item{i}.jpg")
            p.write_bytes(b"\0" * 10)
            items.append(MediaItem(kind=kind, path=p, width=1280, height=720, duration=6 if kind == "video" else None))
        return MediaResult(items=items, author="@nasa")
    return fetch


def test_private_unsupported_gets_message(services):
    bot = FakeBot()
    run(on_message(make_message(bot, "hello https://youtube.com/x"), bot, services))
    sent = bot.of(SendMessage)
    assert len(sent) == 1 and "not supported" in sent[0].text


def test_group_unsupported_is_silent(services):
    bot = FakeBot()
    run(on_message(make_message(bot, "lol https://youtube.com/x", chat_type="supergroup"), bot, services))
    assert bot.calls == []


def test_success_then_cache_hit(services, monkeypatch):
    fetched = []
    monkeypatch.setattr(handlers, "fetch_media", fake_fetch_ok(fetched))
    bot = FakeBot()
    url = "https://x.com/NASA/status/1790000000000000000?s=20"
    run(on_message(make_message(bot, url, chat_type="group"), bot, services))

    videos = bot.of(SendVideo)
    assert len(videos) == 1
    v = videos[0]
    assert v.supports_streaming and v.width == 1280 and v.duration == 6
    assert v.caption == "@nasa · X\nhttps://x.com/NASA/status/1790000000000000000"
    assert v.reply_parameters.message_id == 1
    assert len(bot.of(DeleteMessage)) == 1  # status message removed
    assert list(services.settings.tmp_dir.iterdir()) == []  # temp folder gone

    bot2 = FakeBot()
    run(on_message(make_message(bot2, url), bot2, services))
    assert len(fetched) == 1  # no second download
    assert bot2.of(SendVideo)[0].video.startswith("VID")  # resent by file_id
    assert not bot2.of(SendChatAction)


def test_error_edits_status_and_cleans(services, monkeypatch):
    def fetch(link, workdir, settings):
        (workdir / "video.mp4.part").write_bytes(b"x")
        raise errors.BotError(errors.PRIVATE_OR_LOGIN, "login required")
    monkeypatch.setattr(handlers, "fetch_media", fetch)
    bot = FakeBot()
    run(on_message(make_message(bot, "https://www.instagram.com/reel/C1a2B3c4D5e/", lang="ru"), bot, services))
    edits = bot.of(EditMessageText)
    assert len(edits) == 1 and "закрыт" in edits[0].text
    assert "login required" not in edits[0].text
    assert list(services.settings.tmp_dir.iterdir()) == []


def test_raw_exception_never_reaches_user(services, monkeypatch):
    def fetch(link, workdir, settings):
        raise RuntimeError("Traceback secret /home/path")
    monkeypatch.setattr(handlers, "fetch_media", fetch)
    bot = FakeBot()
    run(on_message(make_message(bot, "https://www.threads.net/t/DAbCdEfGhIj", lang="uz"), bot, services))
    text = bot.of(EditMessageText)[0].text
    assert "secret" not in text and text.startswith("Yuklab bo")


def test_user_rate_limit(services, monkeypatch):
    monkeypatch.setattr(handlers, "fetch_media", fake_fetch_ok([]))
    bot = FakeBot()
    for i in range(4):
        run(on_message(make_message(bot, f"https://x.com/a/status/{i + 1}"), bot, services))
    assert len(bot.of(SendVideo)) == 3
    assert "Too many requests" in bot.of(SendMessage)[-1].text


def test_admin_alert_after_five_failures(services, monkeypatch):
    services.settings.admin_id = 777
    services.settings.rate_limit_per_min = 0
    services.rate.limit = 0
    monkeypatch.setattr(handlers, "fetch_media", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    bot = FakeBot()
    for i in range(5):
        run(on_message(make_message(bot, f"https://x.com/a/status/{i + 1}"), bot, services))
    alerts = [m for m in bot.of(SendMessage) if m.chat_id == 777]
    assert len(alerts) == 1 and "yt-dlp" in alerts[0].text


def test_single_photo(services, monkeypatch):
    monkeypatch.setattr(handlers, "fetch_media", fake_fetch_ok([], kinds=("photo",)))
    bot = FakeBot()
    run(on_message(make_message(bot, "https://www.instagram.com/p/Cx-Y_z12345/"), bot, services))
    photos = bot.of(SendPhoto)
    assert len(photos) == 1 and not bot.of(SendVideo) and not bot.of(SendMediaGroup)
    assert photos[0].caption.startswith("@nasa · Instagram")
    assert list(services.settings.tmp_dir.iterdir()) == []


def test_carousel_album_and_cached_album(services, monkeypatch):
    fetched = []
    kinds = ("photo", "video", "photo") + ("photo",) * 9  # 12 items -> two albums of 6
    monkeypatch.setattr(handlers, "fetch_media", fake_fetch_ok(fetched, kinds=kinds))
    bot = FakeBot()
    url = "https://www.threads.net/@zuck/post/DCarousel99"
    run(on_message(make_message(bot, url), bot, services))
    groups = bot.of(SendMediaGroup)
    assert [len(g.media) for g in groups] == [6, 6]
    first = groups[0].media
    assert isinstance(first[0], InputMediaPhoto) and isinstance(first[1], InputMediaVideo)
    assert first[1].supports_streaming and first[1].duration == 6
    assert first[0].caption.startswith("@nasa · Threads")
    assert all(m.caption is None for g in groups for m in g.media[1:]) and groups[1].media[0].caption is None
    assert list(services.settings.tmp_dir.iterdir()) == []

    bot2 = FakeBot()
    run(on_message(make_message(bot2, url), bot2, services))
    assert len(fetched) == 1
    again = bot2.of(SendMediaGroup)
    assert [len(g.media) for g in again] == [6, 6]
    assert again[0].media[0].media.startswith("PHO") and again[0].media[1].media.startswith("VID")


def test_share_link_resolved_then_downloaded(services, monkeypatch):
    from bot.detect import parse_url
    fetched = []
    monkeypatch.setattr(handlers, "fetch_media", fake_fetch_ok(fetched))
    monkeypatch.setattr(handlers, "resolve_link",
                        lambda link: parse_url("https://www.threads.com/@zuck/post/DAbCdEfGhIj"))
    bot = FakeBot()
    run(on_message(make_message(bot, "https://www.threads.com/share/F7leQVaV-"), bot, services))
    assert fetched and fetched[0].post_id == "DAbCdEfGhIj"
    assert bot.of(SendVideo)[0].caption.endswith("https://www.threads.com/@zuck/post/DAbCdEfGhIj")
    # one rate-limit slot for resolve + download, not two
    assert len(services.rate._hits[42]) == 1


@pytest.mark.parametrize("chat_type, replies", [("private", 1), ("supergroup", 0)])
def test_unresolvable_short_link(services, monkeypatch, chat_type, replies):
    monkeypatch.setattr(handlers, "resolve_link", lambda link: None)
    monkeypatch.setattr(handlers, "fetch_media", lambda *a: pytest.fail("must not download"))
    bot = FakeBot()
    run(on_message(make_message(bot, "see https://t.co/AbC123xyZ", chat_type=chat_type), bot, services))
    assert len(bot.of(SendMessage)) == replies
    if replies:
        assert "not supported" in bot.of(SendMessage)[0].text
