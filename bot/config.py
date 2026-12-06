from pathlib import Path

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    bot_token: SecretStr
    max_filesize_mb: int = 49
    max_duration_sec: int = 900
    rate_limit_per_min: int = 5
    max_concurrent_downloads: int = 3
    cookies_dir: Path = Path("./cookies")
    tmp_dir: Path = Path("./tmp")
    admin_id: int | None = None
    find_music: bool = True  # Shazam song recognition

    @field_validator("admin_id", mode="before")
    @classmethod
    def _empty_admin(cls, v):
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @property
    def max_filesize_bytes(self) -> int:
        return self.max_filesize_mb * 1024 * 1024

    def cookie_file(self, platform: str) -> Path | None:
        """Optional Netscape cookie file for a platform, e.g. cookies/instagram.txt."""
        path = self.cookies_dir / f"{platform}.txt"
        return path if path.is_file() else None
