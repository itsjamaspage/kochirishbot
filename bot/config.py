from pathlib import Path

import hashlib

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", populate_by_name=True)

    bot_token: SecretStr
    max_filesize_mb: int = 49
    max_duration_sec: int = 900
    rate_limit_per_min: int = 5
    max_concurrent_downloads: int = 3
    cookies_dir: Path = Path("./cookies")
    tmp_dir: Path = Path("./tmp")
    admin_id: int | None = None
    find_music: bool = True  # Shazam song recognition
    # Webhook mode (for hosts like Render that sleep without incoming traffic).
    # Empty = long polling. Render sets RENDER_EXTERNAL_URL on its own.
    webhook_url: str | None = Field(None, validation_alias=AliasChoices("WEBHOOK_URL", "RENDER_EXTERNAL_URL"))
    port: int = 8080

    @field_validator("admin_id", "webhook_url", mode="before")
    @classmethod
    def _empty_to_none(cls, v):
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @field_validator("webhook_url")
    @classmethod
    def _https_base(cls, v):
        if v is None:
            return None
        v = v.strip().rstrip("/")
        if not v.startswith("https://"):
            raise ValueError("WEBHOOK_URL must start with https://")
        return v

    @property
    def webhook_secret(self) -> str:
        """Telegram sends this back in every webhook call; derived from the token so there is nothing extra to set."""
        return hashlib.sha256(b"webhook:" + self.bot_token.get_secret_value().encode()).hexdigest()[:48]

    @property
    def max_filesize_bytes(self) -> int:
        return self.max_filesize_mb * 1024 * 1024

    def cookie_file(self, platform: str) -> Path | None:
        """Optional Netscape cookie file for a platform, e.g. cookies/instagram.txt."""
        path = self.cookies_dir / f"{platform}.txt"
        return path if path.is_file() else None
