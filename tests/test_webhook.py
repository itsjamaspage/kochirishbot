"""Webhook mode (Render): settings, health check, secret check."""

import asyncio

import pytest
from aiohttp.test_utils import TestClient, TestServer
from aiogram import Bot, Dispatcher

from bot.config import Settings
from bot.main import WEBHOOK_PATH, build_app
from tests.test_handlers import TOKEN


def test_webhook_url_from_render_env(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # no .env
    monkeypatch.setenv("BOT_TOKEN", TOKEN)
    assert Settings().webhook_url is None
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://kochirish.onrender.com/")
    monkeypatch.setenv("PORT", "10000")
    s = Settings()
    assert s.webhook_url == "https://kochirish.onrender.com" and s.port == 10000
    monkeypatch.setenv("WEBHOOK_URL", "")
    monkeypatch.delenv("RENDER_EXTERNAL_URL")
    assert Settings().webhook_url is None
    monkeypatch.setenv("WEBHOOK_URL", "http://insecure.example")
    with pytest.raises(ValueError):
        Settings()


def test_secret_is_stable_and_valid():
    a = Settings(bot_token=TOKEN).webhook_secret
    assert a == Settings(bot_token=TOKEN).webhook_secret and len(a) == 48 and a.isalnum()
    assert TOKEN.split(":")[1] not in a


def test_health_and_secret_check():
    settings = Settings(bot_token=TOKEN, webhook_url="https://x.onrender.com")

    async def main():
        bot = Bot(TOKEN)
        client = TestClient(TestServer(build_app(bot, Dispatcher(), settings)))
        await client.start_server()
        try:
            for path in ("/", "/health"):
                r = await client.get(path)
                assert r.status == 200 and await r.text() == "ok"
            update = {"update_id": 1}
            r = await client.post(WEBHOOK_PATH, json=update)
            assert r.status == 401
            r = await client.post(WEBHOOK_PATH, json=update,
                                  headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"})
            assert r.status == 401
            r = await client.post(WEBHOOK_PATH, json=update,
                                  headers={"X-Telegram-Bot-Api-Secret-Token": settings.webhook_secret})
            assert r.status == 200
        finally:
            await client.close()

    asyncio.run(main())
