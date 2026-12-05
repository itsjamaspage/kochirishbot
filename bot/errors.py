"""Exceptions -> internal error codes. Raw exception text never reaches users."""

from __future__ import annotations

UNSUPPORTED_URL = "unsupported_url"
NO_MEDIA = "no_media"
PRIVATE_OR_LOGIN = "private_or_login"
RATE_LIMITED = "rate_limited"
TOO_LARGE = "too_large"
EXTRACT_FAILED = "extract_failed"

ERROR_CODES = (UNSUPPORTED_URL, NO_MEDIA, PRIVATE_OR_LOGIN, RATE_LIMITED, TOO_LARGE, EXTRACT_FAILED)


class BotError(Exception):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


# Checked in order; the first group with a matching needle wins.
_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (TOO_LARGE, ("larger than max-filesize", "file is larger than")),
    (RATE_LIMITED, ("rate-limit", "rate limit", "ratelimit", "too many requests", "http error 429", " 429")),
    (PRIVATE_OR_LOGIN, (
        "login required", "requires login", "log in", "login to", "sign in", "authentication",
        "use --cookies", "--cookies-from-browser", "private", "age-restricted", "nsfw",
        "sensitive", "you need to log", "not authorized", "protected",
    )),
    (NO_MEDIA, (
        "no video", "no media", "there's no video", "there is no video",
        "no video formats found", "does not contain a video",
    )),
    (UNSUPPORTED_URL, ("unsupported url", "no suitable extractor")),
)


def classify_message(message: str) -> str:
    low = message.lower()
    for code, needles in _RULES:
        if any(n in low for n in needles):
            return code
    return EXTRACT_FAILED


def map_exception(exc: BaseException) -> str:
    """Map any exception (yt-dlp, network, our own) to an error code."""
    if isinstance(exc, BotError):
        return exc.code
    try:
        from aiogram.exceptions import TelegramEntityTooLarge

        if isinstance(exc, TelegramEntityTooLarge):
            return TOO_LARGE
    except ImportError:  # pragma: no cover
        pass
    return classify_message(f"{type(exc).__name__}: {exc}")
