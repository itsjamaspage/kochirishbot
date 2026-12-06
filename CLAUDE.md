# Social Video Downloader Bot — build spec for Claude Code

Owner: Jamshid Khakimjonov (GitHub: itsjamaspage)

## 1. Goal

A free Telegram bot: the user sends a public post link from Instagram, X (Twitter) or Threads, the bot replies with the post's videos (MP4) and photos in the chat.

No ads, no paid APIs, no web site. Total running cost: $0.

## 2. Scope

In scope (v1):

- Instagram: reels, post videos, photos and carousels (`/reel/`, `/p/`, `/tv/`)
- X: tweet videos, GIFs and photos (`x.com/.../status/...`, `twitter.com/.../status/...`)
- Threads: post videos, photos and carousels (`threads.net` and `threads.com`, `/@user/post/...`, `/t/...` and `/share/...`)
- YouTube: single videos and Shorts (`watch?v=`, `youtu.be/`, `/shorts/`, `/live/` (finished only), `/embed/`); no playlists, channels or live streams. Short links (`t.co`, `/share/`) are resolved under the host allowlist (max 3 redirects, 10 s)
- Several items (carousel, multi-photo tweet) are sent as Telegram albums of up to 10; max 20 items per post
- Private chat with the bot: send a link, get the video
- Works in groups too: the bot answers only messages that contain a supported link
- Bot messages in Uzbek, Russian and English
- Song finder (Shazam via `shazamio`, free): buttons under downloaded videos with music; voice/audio/video/video notes sent in private (or `/song` as a reply in groups) are recognised. a ⬇️ MP3 button under a found song sends the song as audio (`bot/songdl.py`: YouTube search, SoundCloud fallback, previews rejected). `FIND_MUSIC=false` turns it off
- Always online: `scripts/windows/install_autostart.ps1` (PC) or `deploy/linux/setup.sh` (free VM, systemd). One instance per token; the bot holds a localhost port so a second copy on one machine exits

Out of scope (v1):

- Private accounts, stories, DMs, live streams
- Bulk / profile scraping
- Database, user accounts, payments, admin panel
- Inline mode

Rules:

- Public content only. Never ask a user for their social media password or cookies.
- Delete every downloaded file right after it is sent (or after a failure).

## 3. Stack

- Python 3.12
- `aiogram` 3.x, long polling (no webhook, no public URL needed, so it runs on a home PC or any host)
- `yt-dlp` as a Python library (not a subprocess), installed as `yt-dlp[default,curl-cffi,deno]` so browser impersonation works and YouTube has a JavaScript runtime
- `ffmpeg` (system binary) for merging video + audio
- `pydantic-settings` for config
- Tests: `pytest`
- Docker for deployment

## 4. Project structure

```
social-dl-bot/
  CLAUDE.md
  README.md
  requirements.txt
  Dockerfile
  .env.example
  .gitignore            # must include cookies/, tmp/, .env
  bot/
    main.py             # entry point: startup, polling
    config.py           # env settings
    handlers.py         # /start, /help, link messages
    detect.py           # text -> platform + clean URL
    extract.py          # yt-dlp wrapper: info + download
    threads.py          # Threads fallback extractor (section 7)
    errors.py           # exceptions -> error codes
    texts.py            # all user-facing strings: uz, ru, en
    limits.py           # per-user rate limit, concurrency
    cleanup.py          # temp file removal
  tests/
    test_detect.py
    test_threads_parser.py
    fixtures/
  cookies/              # gitignored, optional cookie files (owner only)
  tmp/                  # gitignored, temp downloads
```

## 5. Bot behaviour

### Commands

- `/start` — short welcome: what the bot does, the three supported platforms, "send me a link".
- `/help` — supported link types, the 50 MB limit. (No permission line: removed at the owner's request.)

Register both with `set_my_commands`.

### Link message flow

1. Find the first supported URL in the message text (ignore the rest).
2. No supported URL:
   - private chat: reply with the `unsupported_url` text
   - group: stay silent
3. Reply to the user's message with a status message ("Downloading...") and send the `upload_video` chat action while working.
4. Get info (no download yet). Check duration and size limits.
5. Pick the format (section 6), download to `tmp/<uuid>/`.
6. Send with `send_video` as a reply to the original message:
   - `supports_streaming=True`
   - pass `width`, `height`, `duration` and a thumbnail when known
   - caption: `<author> · <platform>` plus the original link, max 200 characters
7. Delete the status message. Delete the temp folder.
8. On any error: edit the status message into the error text, delete the temp folder.

### Cache

Keep an in-memory dict `{(platform, post_id): telegram_file_id}` (max 500 entries, drop the oldest). If the same post is requested again, send by `file_id` without downloading. No persistence needed.

## 6. Telegram file size limit

The standard Bot API lets a bot upload at most 50 MB. Treat 49 MB as the hard cap.

Format selection, in order:

1. Best MP4 (H.264 + AAC) whose known or estimated size is under 49 MB.
2. If the best one is too big, step down through lower heights (1080 → 720 → 480 → 360) until one fits.
3. If size is unknown, download the 720p-or-lower format and check the real file size after download.
4. If nothing fits: reply with the `too_large` text. Do not re-encode in v1.

yt-dlp format string for the default case:

```
bv*[ext=mp4][height<=1080]+ba[ext=m4a]/b[ext=mp4][height<=1080]/b
```

Merge output to MP4 (`merge_output_format: "mp4"`).

## 7. Platform notes (read before coding)

### X

Usually works with plain yt-dlp, no cookies. Some sensitive / age-restricted posts need cookies: support optional `cookies/x.txt`.

### Instagram

The hard one. Instagram often answers "login required" or an empty response, especially from datacenter IPs (Render, Railway, VPS). A home PC connection is blocked far less.

- Enable impersonation (needs `curl-cffi`).
- Support optional `cookies/instagram.txt` (Netscape format, exported by the bot owner from his own browser session). If the file exists, pass it to yt-dlp; if not, try without.
- On a login error return `private_or_login`.
- README must explain how to export the cookies file, and that a throwaway account is safer than a main one because Instagram can flag accounts used this way.

### YouTube

- Uses yt-dlp's `youtube` extractor only (`allowed_extractors`), with `js_runtimes` from `extract.js_runtimes()` (Deno from the `deno` pip package, Node as fallback).
- Live and upcoming streams → `unsupported_url`. Duration limit and size step-down as for every video.
- Optional `cookies/youtube.txt` for "Sign in to confirm you're not a bot".

### Threads

First check whether the installed yt-dlp has a Threads extractor:

```
python -c "import yt_dlp; print([e.IE_NAME for e in yt_dlp.extractor.gen_extractors() if 'thread' in e.IE_NAME.lower()])"
```

- If it has one: use it, done.
- If not: implement `threads.py` as a fallback:
  1. GET the public post page with `curl_cffi.requests` and `impersonate="chrome"`.
  2. Find the embedded JSON in the HTML (`<script type="application/json" data-sjs>` blocks) and locate the object that contains `video_versions`.
  3. Take the best entry in `video_versions`; also read caption, username and thumbnail (`image_versions2`).
  4. Stream the MP4 URL to disk, enforcing the size limit while downloading.
  5. No `video_versions` or images found: return `no_media`. Carousels: one item per `carousel_media` entry.
- Same return shape as `extract.py`, so `handlers.py` does not care which path ran.
- The page structure changes often. Write the parser defensively (recursive key search, not fixed paths) and test it against a saved HTML fixture.

## 8. URL detection (`detect.py`)

- Accept only `http` / `https` and only these hosts (with or without `www.` / `m.` / `mobile.`):
  - `instagram.com`
  - `x.com`, `twitter.com`
  - `threads.net`, `threads.com`
- Everything else is `unsupported_url`. The bot must never fetch an arbitrary user-supplied host.
- Strip tracking params (`igsh`, `utm_*`, `s`, `t`, `ref_src`).
- Return `(platform, clean_url, post_id)`.

## 9. Errors

Internal codes, each with a text in `texts.py` in all three languages:

| Code | When |
|---|---|
| `unsupported_url` | Not an Instagram / X / Threads post link |
| `no_media` | Post exists but has no video or photo |
| `private_or_login` | Platform demands login, or the account is private |
| `rate_limited` | The platform blocked us, or the user hit the bot's own limit |
| `too_large` | No format fits under 49 MB, or over `MAX_DURATION_SEC` |
| `extract_failed` | Anything else |

Map yt-dlp exceptions to these codes in `errors.py`. Never send a stack trace or raw exception text to a user. Log the full error to stdout.

## 10. Languages (`texts.py`)

- One dict per language: `uz`, `ru`, `en`.
- Choose by `message.from_user.language_code`: `uz` → Uzbek, `ru` → Russian, anything else → English.
- Uzbek in Latin script.
- Keep every text short: one or two sentences.

## 11. Config (`.env`)

```
BOT_TOKEN=                    # from @BotFather
MAX_FILESIZE_MB=49
MAX_DURATION_SEC=900
RATE_LIMIT_PER_MIN=5          # per Telegram user
MAX_CONCURRENT_DOWNLOADS=3
COOKIES_DIR=./cookies
TMP_DIR=./tmp
ADMIN_ID=                     # optional: owner's Telegram user id
```

## 12. Safety and limits

- Per-user rate limit (in-memory sliding window, keyed by Telegram user id).
- Global cap of `MAX_CONCURRENT_DOWNLOADS` (asyncio semaphore). Extra requests wait in line; tell the user they are queued.
- Run yt-dlp in a thread (`asyncio.to_thread`) so polling is never blocked.
- Wipe `tmp/` on startup.
- Never log the bot token or cookie contents. Never commit `.env` or `cookies/`.
- If `ADMIN_ID` is set, send the owner a short message when `extract_failed` happens 5 times in a row for one platform (it usually means yt-dlp needs an update).

## 13. Build order

Do these in order. Finish and test each before starting the next.

1. Scaffold, config, `/start` and `/help` in three languages. Confirm the bot answers.
2. `detect.py` + `tests/test_detect.py` (valid and invalid links for all three platforms).
3. X: info + download + `send_video` + cleanup. Test with a real public tweet.
4. Size logic from section 6. Test with a long video.
5. Instagram: impersonation, optional cookies, error mapping.
6. Threads: check for a native extractor, otherwise build `threads.py` with a fixture test.
7. Rate limit, concurrency cap, `file_id` cache.
8. Group behaviour (silent unless a supported link is present).
9. Dockerfile (python:3.12-slim + ffmpeg), README.

## 14. Commands

```
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m bot.main
pytest -q
```

Docker:

```
docker build -t social-dl-bot .
docker run -d --restart unless-stopped --env-file .env -v ./cookies:/app/cookies social-dl-bot
```

## 15. Owner setup (README must cover this)

1. Create the bot in @BotFather with `/newbot`, copy the token into `.env`.
2. For groups: in @BotFather run `/setprivacy` and choose Disable, so the bot can see links in group messages.
3. Optional: add `cookies/instagram.txt`.
4. Start the bot.

Hosting: long polling needs a process that stays running. Free web hosts that sleep when idle will stop the bot. A home PC or an always-on free VM is the realistic free option.

## 16. Maintenance

Platforms change often and yt-dlp ships fixes often. When a platform stops working, the first fix is always:

```
pip install -U "yt-dlp[default,curl-cffi,deno]"
```

Do not pin yt-dlp to an exact version. Use `yt-dlp[default,curl-cffi,deno]>=<current version>`.

## 17. Definition of done

- A public X video, a public Instagram reel and a public Threads video each arrive in the chat as a playable MP4 with sound.
- A video over 50 MB arrives in a lower quality, or the user gets the `too_large` text.
- Sending the same link twice is instant the second time.
- Unsupported links get a clear message in private chat and silence in groups.
- `pytest` passes and `tmp/` is empty after each request.
- README covers setup, cookies and the update command.

## 18. Later (not now)

- Local Bot API server to raise the upload limit to 2 GB
- TikTok
- Audio-only (MP3) button
- Usage stats for the owner
