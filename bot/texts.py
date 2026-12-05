"""All user-facing strings. Uzbek (Latin), Russian, English."""

from __future__ import annotations

TEXTS: dict[str, dict[str, str]] = {
    "uz": {
        "start": (
            "Salom! Men Instagram, X (Twitter) va Threads’dagi ochiq postlardan videoni yuklab beraman.\n"
            "Post havolasini yuboring.\n\n"
            "Faqat o‘zingizga tegishli yoki ruxsat olingan kontentni yuklab oling."
        ),
        "help": (
            "Qo‘llab-quvvatlanadigan havolalar:\n"
            "• Instagram: /reel/, /p/, /tv/\n"
            "• X: x.com/…/status/…, twitter.com/…/status/…\n"
            "• Threads: threads.com/@user/post/…, /t/…\n\n"
            "Video hajmi {limit} MB dan oshmasligi kerak.\n"
            "Faqat o‘zingizga tegishli yoki ruxsat olingan kontentni yuklab oling."
        ),
        "cmd_start": "Botni ishga tushirish",
        "cmd_help": "Yordam",
        "downloading": "Yuklanmoqda…",
        "queued": "Navbatdasiz, biroz kuting…",
        "unsupported_url": "Bu havola qo‘llab-quvvatlanmaydi. Instagram, X yoki Threads post havolasini yuboring.",
        "no_video": "Bu postda video yo‘q.",
        "private_or_login": "Bu post yopiq yoki kirishni talab qiladi. Faqat ochiq postlar yuklanadi.",
        "rate_limited": "Juda ko‘p so‘rov. Bir daqiqadan keyin qayta urinib ko‘ring.",
        "too_large": "Video juda katta yoki juda uzun, Telegram orqali yuborib bo‘lmaydi.",
        "extract_failed": "Videoni yuklab bo‘lmadi. Keyinroq qayta urinib ko‘ring.",
    },
    "ru": {
        "start": (
            "Привет! Я скачиваю видео из открытых постов Instagram, X (Twitter) и Threads.\n"
            "Пришлите ссылку на пост.\n\n"
            "Скачивайте только свой контент или контент, на который у вас есть разрешение."
        ),
        "help": (
            "Поддерживаемые ссылки:\n"
            "• Instagram: /reel/, /p/, /tv/\n"
            "• X: x.com/…/status/…, twitter.com/…/status/…\n"
            "• Threads: threads.com/@user/post/…, /t/…\n\n"
            "Максимальный размер видео — {limit} МБ.\n"
            "Скачивайте только свой контент или контент, на который у вас есть разрешение."
        ),
        "cmd_start": "Запустить бота",
        "cmd_help": "Помощь",
        "downloading": "Скачиваю…",
        "queued": "Вы в очереди, подождите немного…",
        "unsupported_url": "Эта ссылка не поддерживается. Пришлите ссылку на пост Instagram, X или Threads.",
        "no_video": "В этом посте нет видео.",
        "private_or_login": "Пост закрыт или требует входа. Скачиваются только открытые посты.",
        "rate_limited": "Слишком много запросов. Попробуйте через минуту.",
        "too_large": "Видео слишком большое или длинное для отправки в Telegram.",
        "extract_failed": "Не удалось скачать видео. Попробуйте позже.",
    },
    "en": {
        "start": (
            "Hi! I download videos from public Instagram, X (Twitter) and Threads posts.\n"
            "Send me a link.\n\n"
            "Download only content you own or have permission to use."
        ),
        "help": (
            "Supported links:\n"
            "• Instagram: /reel/, /p/, /tv/\n"
            "• X: x.com/…/status/…, twitter.com/…/status/…\n"
            "• Threads: threads.com/@user/post/…, /t/…\n\n"
            "Videos must be under {limit} MB.\n"
            "Download only content you own or have permission to use."
        ),
        "cmd_start": "Start the bot",
        "cmd_help": "Help",
        "downloading": "Downloading…",
        "queued": "You are in the queue, please wait…",
        "unsupported_url": "This link is not supported. Send an Instagram, X or Threads post link.",
        "no_video": "This post has no video.",
        "private_or_login": "This post is private or needs a login. Only public posts work.",
        "rate_limited": "Too many requests. Please try again in a minute.",
        "too_large": "The video is too large or too long to send via Telegram.",
        "extract_failed": "Could not download the video. Please try again later.",
    },
}

LANGS = tuple(TEXTS)


def pick_lang(language_code: str | None) -> str:
    code = (language_code or "").lower().split("-")[0]
    return code if code in ("uz", "ru") else "en"


def t(lang: str, key: str, **kwargs) -> str:
    text = TEXTS.get(lang, TEXTS["en"]).get(key) or TEXTS["en"][key]
    return text.format(**kwargs) if kwargs else text
