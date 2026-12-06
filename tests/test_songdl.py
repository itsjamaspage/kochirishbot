"""MP3 button: keyboard round trip, search result choice, preview check, Telegram flow."""

import asyncio
import datetime as dt
import subprocess

import pytest
from aiogram.methods import AnswerCallbackQuery, SendAudio, SendMessage
from aiogram.types import Audio, CallbackQuery, Chat, Message, User

from bot import handlers, songdl
from bot.config import Settings
from bot.handlers import Services, on_mp3, song_from_keyboard, song_keyboard
from bot.music import Song
from bot.songdl import SongFile, download_song, pick_entry
from tests.test_handlers import TOKEN, FakeBot

SONG = Song("Под кайфом (1999)", "Blatnoy Udar Aziz", "https://www.shazam.com/track/1", None)


def test_keyboard_round_trip():
    query, title, performer = song_from_keyboard(song_keyboard(SONG))
    assert query == "Blatnoy Udar Aziz Под кайфом (1999)"
    assert (title, performer) == ("Под кайфом (1999)", "Blatnoy Udar Aziz")
    no_artist = song_from_keyboard(song_keyboard(Song("Solo", "", "https://www.shazam.com/track/2", None)))
    assert no_artist == ("Solo", "Solo", "")
    assert song_from_keyboard(None) is None


def test_pick_entry_skips_previews_lives_and_mixes():
    entries = [
        None,
        {"url": "u1", "duration": 30},  # preview / short
        {"url": "u2", "duration": 240, "live_status": "is_live"},
        {"url": "u3", "duration": 3 * 3600},  # 3-hour mix
        {"url": "u4"},  # unknown length
        {"url": "u5", "duration": 215},
    ]
    assert pick_entry(entries, 900)["url"] == "u5"
    assert pick_entry(entries[:5], 900) is None


def _audio(path, seconds):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
                    "-c:a", {"webm": "libopus", "mp3": "libmp3lame"}.get(str(path).rsplit(".", 1)[1], "aac"),
                    str(path)], check=True)


class FakeYDL:
    """Stands in for yt_dlp.YoutubeDL: search results per prefix, then a 'download'."""
    plan: dict = {}
    calls: list = []

    def __init__(self, opts):
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def extract_info(self, url, download=False):
        FakeYDL.calls.append((url, download, self.opts["allowed_extractors"]))
        prefix = url.split(":")[0].rstrip("0123456789") if not download else None
        if not download:
            step = FakeYDL.plan[prefix]
            if isinstance(step, Exception):
                raise step
            return {"entries": [{"url": f"https://{prefix}/song", "duration": step["duration"]}]}
        step = FakeYDL.plan[url.split("/")[2]]
        out = self.opts["outtmpl"].replace("%(ext)s", step["ext"])
        _audio(out, step["real"])
        return {"duration": step["duration"]}


@pytest.fixture
def fake_ydl(monkeypatch):
    FakeYDL.calls = []
    monkeypatch.setattr(songdl.yt_dlp, "YoutubeDL", FakeYDL)
    return FakeYDL


@pytest.fixture
def settings(tmp_path):
    return Settings(bot_token=TOKEN, tmp_dir=tmp_path / "tmp", cookies_dir=tmp_path / "c")


def test_youtube_first(fake_ydl, settings, tmp_path):
    fake_ydl.plan = {"ytsearch": {"duration": 70, "ext": "m4a", "real": 70}}
    song = download_song("artist title", tmp_path, settings)
    assert song.path.suffix == ".m4a" and 69 <= song.duration <= 71
    assert fake_ydl.calls[0][0] == "ytsearch5:artist title"
    assert fake_ydl.calls[0][2] == [r"youtube(:.*)?"]  # only YouTube's own extractor


def test_soundcloud_preview_rejected_and_errors_fall_through(fake_ydl, settings, tmp_path):
    fake_ydl.plan = {"ytsearch": RuntimeError("Sign in to confirm you're not a bot"),
                     "scsearch": {"duration": 200, "ext": "mp3", "real": 30}}  # 30 s preview of a 200 s song
    assert download_song("x", tmp_path, settings) is None
    assert [c[2] for c in fake_ydl.calls] == [[r"youtube(:.*)?"], [r"soundcloud(:.*)?"], [r"soundcloud(:.*)?"]]


def test_webm_converted_to_mp3(fake_ydl, settings, tmp_path):
    fake_ydl.plan = {"ytsearch": {"duration": 65, "ext": "webm", "real": 65}}
    song = download_song("x", tmp_path, settings)
    assert song.path.name == "song_audio.mp3"


# --------------------------------------------------------------------------- Telegram flow


class AudioBot(FakeBot):
    async def __call__(self, method, request_timeout=None):
        if isinstance(method, SendAudio):
            self.calls.append(method)
            return Message(message_id=99, date=dt.datetime.now(), chat=Chat(id=method.chat_id, type="private"),
                           audio=Audio(file_id="AUD1", file_unique_id="a", duration=200)).as_(self)
        return await super().__call__(method, request_timeout)


def tap(bot, markup, lang="en"):
    msg = Message(message_id=5, date=dt.datetime.now(), chat=Chat(id=42, type="private"),
                  video=None, text="post", reply_markup=markup).as_(bot)
    return CallbackQuery(id="cb", chat_instance="ci", data="mp3", message=msg,
                         from_user=User(id=42, is_bot=False, first_name="J", language_code=lang)).as_(bot)


@pytest.fixture
def services(settings):
    settings.tmp_dir.mkdir()
    return Services.from_settings(settings)


def test_tap_sends_audio_then_cache(services, monkeypatch, tmp_path):
    got = []

    def fake_download(query, workdir, settings):
        got.append(query)
        path = workdir / "song.m4a"
        path.write_bytes(b"\0")
        return SongFile(path=path, duration=200)
    monkeypatch.setattr(handlers, "download_song", fake_download)

    bot = AudioBot()
    asyncio.run(on_mp3(tap(bot, song_keyboard(SONG)), bot, services))
    audio = bot.of(SendAudio)[0]
    assert got == ["Blatnoy Udar Aziz Под кайфом (1999)"]
    assert audio.title == "Под кайфом (1999)" and audio.performer == "Blatnoy Udar Aziz"
    assert audio.reply_parameters.message_id == 5
    assert list(services.settings.tmp_dir.iterdir()) == []

    bot2 = AudioBot()  # second tap: by file_id, no new download
    asyncio.run(on_mp3(tap(bot2, song_keyboard(SONG)), bot2, services))
    assert bot2.of(SendAudio)[0].audio == "AUD1" and len(got) == 1


def test_tap_not_found_and_bad_keyboard(services, monkeypatch):
    monkeypatch.setattr(handlers, "download_song", lambda *a: None)
    bot = AudioBot()
    asyncio.run(on_mp3(tap(bot, song_keyboard(SONG), lang="ru"), bot, services))
    assert "Не удалось найти" in bot.of(SendMessage)[0].text and not bot.of(SendAudio)

    bot2 = AudioBot()
    asyncio.run(on_mp3(tap(bot2, None), bot2, services))
    answer = bot2.of(AnswerCallbackQuery)[0]
    assert answer.show_alert and not bot2.of(SendMessage)
    assert list(services.settings.tmp_dir.iterdir()) == []
