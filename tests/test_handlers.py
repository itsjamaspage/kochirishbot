"""Handler flow with a fake Bot: no network, no Telegram."""

import asyncio
import datetime as dt
import itertools

import pytest
from aiogram import Bot
from aiogram.methods import DeleteMessage, EditMessageText, SendChatAction, SendMessage, SendVideo
from aiogram.types import Chat, Message, User, Video

from bot import errors, handlers
from bot.config import Settings
from bot.extract import VideoResult
from bot.handlers import Services, on_message

TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
_ids = itertools.count(1000)


class FakeBot(Bot):
    def __init__(self):
        super().__init__(TOKEN)
        self.calls = []

    async def __call__(self, method, request_timeout=None):
        self.calls.append(method)
        if isinstance(method, (SendMessage, SendVideo)):
            msg = Message(
                message_id=next(_ids), date=dt.datetime.now(), chat=Chat(id=method.chat_id, type="private"),
                text=getattr(method, "text", None),
                video=Video(file_id="FILE_ID", file_unique_id="u", width=1, height=1, duration=1)
                if isinstance(method, SendVideo) else None,
            )
            return msg.as_(self)
        return True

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


def fake_fetch_ok(calls):
    def fetch(link, workdir, settings):
        calls.append(link)
        p = workdir / "video.mp4"
        p.write_bytes(b"\0" * 10)
        return VideoResult(path=p, author="@nasa", width=1280, height=720, duration=6)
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
    monkeypatch.setattr(handlers, "fetch_video", fake_fetch_ok(fetched))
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
    assert bot2.of(SendVideo)[0].video == "FILE_ID"
    assert not bot2.of(SendChatAction)


def test_error_edits_status_and_cleans(services, monkeypatch):
    def fetch(link, workdir, settings):
        (workdir / "video.mp4.part").write_bytes(b"x")
        raise errors.BotError(errors.PRIVATE_OR_LOGIN, "login required")
    monkeypatch.setattr(handlers, "fetch_video", fetch)
    bot = FakeBot()
    run(on_message(make_message(bot, "https://www.instagram.com/reel/C1a2B3c4D5e/", lang="ru"), bot, services))
    edits = bot.of(EditMessageText)
    assert len(edits) == 1 and "закрыт" in edits[0].text
    assert "login required" not in edits[0].text
    assert list(services.settings.tmp_dir.iterdir()) == []


def test_raw_exception_never_reaches_user(services, monkeypatch):
    def fetch(link, workdir, settings):
        raise RuntimeError("Traceback secret /home/path")
    monkeypatch.setattr(handlers, "fetch_video", fetch)
    bot = FakeBot()
    run(on_message(make_message(bot, "https://www.threads.net/t/DAbCdEfGhIj", lang="uz"), bot, services))
    text = bot.of(EditMessageText)[0].text
    assert "secret" not in text and text.startswith("Videoni yuklab")


def test_user_rate_limit(services, monkeypatch):
    monkeypatch.setattr(handlers, "fetch_video", fake_fetch_ok([]))
    bot = FakeBot()
    for i in range(4):
        run(on_message(make_message(bot, f"https://x.com/a/status/{i + 1}"), bot, services))
    assert len(bot.of(SendVideo)) == 3
    assert "Too many requests" in bot.of(SendMessage)[-1].text


def test_admin_alert_after_five_failures(services, monkeypatch):
    services.settings.admin_id = 777
    services.settings.rate_limit_per_min = 0
    services.rate.limit = 0
    monkeypatch.setattr(handlers, "fetch_video", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    bot = FakeBot()
    for i in range(5):
        run(on_message(make_message(bot, f"https://x.com/a/status/{i + 1}"), bot, services))
    alerts = [m for m in bot.of(SendMessage) if m.chat_id == 777]
    assert len(alerts) == 1 and "yt-dlp" in alerts[0].text
