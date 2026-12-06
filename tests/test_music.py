"""Song recognition: parsing, clips (real ffmpeg), and the Telegram flows with a fake Shazam."""

import asyncio
import datetime as dt
import subprocess

import pytest
from aiogram.methods import EditMessageReplyMarkup, EditMessageText, SendMediaGroup, SendMessage, SendVideo
from aiogram.types import Chat, Document, Message, User, Video, Voice

from bot import handlers
from bot.config import Settings
from bot.extract import MediaItem, MediaResult
from bot.handlers import Services, cmd_song, on_media, on_message
from bot.music import MusicFinder, Song, clip_offsets, extract_clip, extract_clips, parse_song
from tests.test_handlers import TOKEN, FakeBot

SONG = Song("Blinding Lights", "The Weeknd", "https://www.shazam.com/track/510947", "https://img/cover.jpg")
ANSWER = {
    "matches": [{"id": "1", "offset": 10.1, "timeskew": 0.0001, "frequencyskew": 0.0}],
    "track": {
        "key": "510947", "title": "Blinding Lights", "subtitle": "The Weeknd",
        "url": "https://www.shazam.com/track/510947",
        "images": {"coverart": "https://img/small.jpg", "coverarthq": "https://img/cover.jpg"},
    },
}


# --------------------------------------------------------------------------- pure parts


def test_parse_song():
    assert parse_song(ANSWER) == SONG
    no_url = {"track": {"key": 42, "title": "T", "subtitle": ""}}
    song = parse_song(no_url)
    assert song.shazam_url == "https://www.shazam.com/track/42" and song.label == "T"
    for empty in (None, {}, {"matches": []}, {"track": {}}, {"track": "x"}):
        assert parse_song(empty) is None


def test_song_links():
    assert SONG.label == "The Weeknd — Blinding Lights"
    assert SONG.youtube_url == "https://www.youtube.com/results?search_query=The%20Weeknd%20Blinding%20Lights"
    assert SONG.spotify_url == "https://open.spotify.com/search/The%20Weeknd%20Blinding%20Lights"


def test_clip_offsets():
    assert clip_offsets(None) == [0.0] and clip_offsets(30) == [0.0]
    assert clip_offsets(120) == [0.0, 52.5]


def _make(tmp_path, name, *args):
    path = tmp_path / name
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args, str(path)], check=True)
    return path


def test_extract_clip_from_video_and_voice(tmp_path):
    video = _make(tmp_path, "v.mp4", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10", "-f", "lavfi",
                  "-i", "sine=frequency=440", "-t", "20", "-c:v", "libx264", "-c:a", "aac", "-shortest")
    voice = _make(tmp_path, "voice.ogg", "-f", "lavfi", "-i", "sine=frequency=500:duration=8", "-c:a", "libopus")
    silent = _make(tmp_path, "silent.mp4", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=10", "-t", "5",
                   "-c:v", "libx264")
    clip = extract_clip(video, 0)
    assert clip[:4] == b"RIFF" and clip[8:12] == b"WAVE"
    assert int.from_bytes(clip[4:8], "little") == len(clip) - 8  # real length in the header
    assert 15 * 16000 * 2 <= len(clip) < 15 * 16000 * 2 + 1000  # 15 s, mono, 16-bit, 16 kHz
    assert extract_clip(voice, 0)[:4] == b"RIFF"
    assert extract_clip(silent, 0) is None  # no audio track
    assert extract_clip(tmp_path / "missing.mp4", 0) is None
    assert len(extract_clips(video, 20)) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["silent.mp4", "v.mp4", "voice.ogg"]  # no clip files left


def test_clip_is_accepted_by_shazam_signature(tmp_path):
    from shazamio_core import Recognizer, SearchParams  # local signature only, no network
    audio = _make(tmp_path, "a.m4a", "-f", "lavfi", "-i", "sine=frequency=440:duration=20", "-c:a", "aac")
    clip = extract_clip(audio, 0)

    async def sign():
        return await Recognizer(segment_duration_seconds=12).recognize_bytes(
            clip, options=SearchParams(segment_duration_seconds=12))
    sig = asyncio.run(sign())
    assert sig.signature.uri.startswith("data:audio/vnd.shazam.sig;base64,")


class FakeShazam:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0

    async def recognize(self, data):
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def finder(*answers):
    f = MusicFinder()
    f._shazam = FakeShazam(answers)
    return f


def test_recognize_first_match_wins():
    f = finder({"matches": []}, ANSWER)
    assert asyncio.run(f.recognize_clips([b"a", b"b"])) == SONG
    assert f._shazam.calls == 2


def test_recognize_no_match_and_errors():
    assert asyncio.run(finder({}, {}).recognize_clips([b"a", b"b"])) is None
    f = finder(ConnectionError("down"), ANSWER)  # one error, then a match
    assert asyncio.run(f.recognize_clips([b"a", b"b"])) == SONG
    with pytest.raises(ConnectionError):
        asyncio.run(finder(ConnectionError("down")).recognize_clips([b"a"]))
    assert asyncio.run(MusicFinder(enabled=False).recognize_clips([b"a"])) is None
    assert asyncio.run(finder().recognize_clips([])) is None


# --------------------------------------------------------------------------- Telegram flows


class MusicBot(FakeBot):
    def __init__(self):
        super().__init__()
        self.downloads = []

    async def download(self, file, destination=None, timeout=30, **kw):
        self.downloads.append(file)
        destination.write_bytes(b"audio")


@pytest.fixture
def services(tmp_path):
    s = Settings(bot_token=TOKEN, tmp_dir=tmp_path / "tmp", cookies_dir=tmp_path / "c")
    s.tmp_dir.mkdir()
    return Services.from_settings(s)


def msg(bot, chat_type="private", lang="en", **media):
    return Message(
        message_id=7, date=dt.datetime.now(), chat=Chat(id=42 if chat_type == "private" else -100, type=chat_type),
        from_user=User(id=42, is_bot=False, first_name="J", language_code=lang), **media,
    ).as_(bot)


VOICE = {"voice": Voice(file_id="VOICE1", file_unique_id="v", duration=9, file_size=30_000)}


def run_all(coro, services):
    async def main():
        await coro
        if services.tasks:
            await asyncio.gather(*services.tasks)
    asyncio.run(main())


def patch_recognize(monkeypatch, services, result):
    async def recognize_file(path, duration=None):
        assert path.exists()
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(services.music, "recognize_file", recognize_file)


def test_voice_in_private_finds_song(services, monkeypatch):
    patch_recognize(monkeypatch, services, SONG)
    bot = MusicBot()
    run_all(on_media(msg(bot, **VOICE), bot, services), services)
    assert bot.downloads == ["VOICE1"]
    edit = bot.of(EditMessageText)[-1]
    assert edit.text == "🎵 The Weeknd — Blinding Lights"
    buttons = [b for row in edit.reply_markup.inline_keyboard for b in row]
    assert [b.url for b in buttons] == [SONG.shazam_url, SONG.youtube_url, SONG.spotify_url, None]
    assert buttons[-1].callback_data == "mp3"
    assert list(services.settings.tmp_dir.iterdir()) == []


@pytest.mark.parametrize("result, key_text", [(None, "Couldn't recognise"), (RuntimeError("x"), "isn't available")])
def test_voice_not_found_or_error(services, monkeypatch, result, key_text):
    patch_recognize(monkeypatch, services, result)
    bot = MusicBot()
    run_all(on_media(msg(bot, lang="en", **VOICE), bot, services), services)
    assert key_text in bot.of(EditMessageText)[-1].text
    assert list(services.settings.tmp_dir.iterdir()) == []


def test_media_in_group_is_ignored_without_command(services, monkeypatch):
    patch_recognize(monkeypatch, services, SONG)
    bot = MusicBot()
    run_all(on_media(msg(bot, chat_type="supergroup", **VOICE), bot, services), services)
    assert bot.calls == [] and bot.downloads == []


def test_song_command_reply_in_group(services, monkeypatch):
    patch_recognize(monkeypatch, services, SONG)
    bot = MusicBot()
    target = msg(bot, chat_type="supergroup", **VOICE)
    command = msg(bot, chat_type="supergroup", text="/song", reply_to_message=target)
    run_all(cmd_song(command, bot, services), services)
    assert bot.downloads == ["VOICE1"] and "Blinding Lights" in bot.of(EditMessageText)[-1].text


def test_song_command_without_media_explains(services):
    bot = MusicBot()
    run_all(cmd_song(msg(bot, text="/song", lang="ru"), bot, services), services)
    assert "голосовое" in bot.of(SendMessage)[0].text and bot.downloads == []


def test_too_big_file_not_downloaded(services):
    bot = MusicBot()
    big = {"video": Video(file_id="BIG", file_unique_id="b", width=1, height=1, duration=60, file_size=30_000_000)}
    run_all(on_media(msg(bot, **big), bot, services), services)
    assert bot.downloads == [] and "too big" in bot.of(SendMessage)[0].text


def test_non_media_document_ignored(services):
    bot = MusicBot()
    doc = {"document": Document(file_id="D", file_unique_id="d", mime_type="application/pdf")}
    run_all(on_media(msg(bot, **doc), bot, services), services)
    assert bot.calls == []


def test_video_with_link_caption_downloads_post(services, monkeypatch):
    called = []
    monkeypatch.setattr(handlers, "on_message", lambda m, b, s: _record(called))
    bot = MusicBot()
    vid = {"video": Video(file_id="V", file_unique_id="v", width=1, height=1, duration=5),
           "caption": "https://x.com/NASA/status/1790000000000000000"}
    run_all(on_media(msg(bot, **vid), bot, services), services)
    assert called == [True] and bot.downloads == []


async def _record(called):
    called.append(True)


# --------------------------------------------------------------------------- after a download


def fetch_items(kinds):
    def fetch(link, workdir, settings):
        items = []
        for i, kind in enumerate(kinds):
            p = workdir / f"item{i}.{'mp4' if kind == 'video' else 'jpg'}"
            p.write_bytes(b"\0")
            items.append(MediaItem(kind=kind, path=p, duration=30 if kind == "video" else None))
        return MediaResult(items=items, author="@nasa")
    return fetch


def test_downloaded_video_gets_song_buttons_and_cache_keeps_them(services, monkeypatch):
    monkeypatch.setattr(handlers, "fetch_media", fetch_items(["video"]))
    monkeypatch.setattr(handlers, "extract_clips", lambda path, duration: [b"clip"])
    services.music._shazam = FakeShazam([ANSWER])
    bot = MusicBot()
    url = "https://www.instagram.com/reel/DgRRAVgC-IY/"
    run_all(on_message(msg(bot, text=url), bot, services), services)
    edits = bot.of(EditMessageReplyMarkup)
    assert len(edits) == 1 and edits[0].reply_markup.inline_keyboard[0][0].url == SONG.shazam_url
    assert services.cache.get(("instagram", "DgRRAVgC-IY"))[2] == SONG

    bot2 = MusicBot()  # same link again: from cache, buttons included, no new search
    run_all(on_message(msg(bot2, text=url), bot2, services), services)
    sent = bot2.of(SendVideo)[0]
    assert sent.reply_markup.inline_keyboard[0][0].url == SONG.shazam_url
    assert services.music._shazam.calls == 1


def test_album_song_goes_in_a_note(services, monkeypatch):
    monkeypatch.setattr(handlers, "fetch_media", fetch_items(["photo", "video"]))
    monkeypatch.setattr(handlers, "extract_clips", lambda path, duration: [b"clip"])
    services.music._shazam = FakeShazam([ANSWER])
    bot = MusicBot()
    run_all(on_message(msg(bot, text="https://www.instagram.com/p/Cx-Y_z12345/"), bot, services), services)
    assert bot.of(SendMediaGroup)
    note = [m for m in bot.of(SendMessage) if m.text.startswith("🎵")]
    assert len(note) == 1 and note[0].reply_markup.inline_keyboard[0][0].url == SONG.shazam_url


def test_no_song_search_when_disabled_or_photos_only(services, monkeypatch):
    monkeypatch.setattr(handlers, "extract_clips", lambda *a: pytest.fail("no clip expected"))
    monkeypatch.setattr(handlers, "fetch_media", fetch_items(["photo"]))
    bot = MusicBot()
    run_all(on_message(msg(bot, text="https://www.instagram.com/p/Cx-Y_z12345/"), bot, services), services)
    services.music.enabled = False
    monkeypatch.setattr(handlers, "fetch_media", fetch_items(["video"]))
    run_all(on_message(msg(bot, text="https://x.com/a/status/9"), bot, services), services)
    assert not bot.of(EditMessageReplyMarkup)
