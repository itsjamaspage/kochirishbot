# @kochirish_bot: social video downloader for Telegram

Send the bot a link to a public **Instagram**, **X (Twitter)**, **Threads** or **YouTube** post and it replies with the post's **videos and photos**: a single video or photo as is, carousels and multi-photo tweets as a Telegram album (up to 20 items).
Free, no ads, no paid APIs. Bot messages are in Uzbek, Russian and English (picked from the user's Telegram language).

Supported links:

| Platform | Examples |
|---|---|
| Instagram | `instagram.com/reel/…`, `/p/…`, `/tv/…`, `/share/…` |
| X | `x.com/<user>/status/<id>`, `twitter.com/…`, `mobile.twitter.com/…`, `/i/status/<id>`, `/i/web/status/<id>`, mirrors `fxtwitter.com`, `vxtwitter.com`, `fixupx.com`, and `t.co/…` short links |
| Threads | `threads.com/@user/post/…`, `threads.net/@user/post/…`, `/t/…`, `/share/…` |
| YouTube | `youtube.com/watch?v=…`, `youtu.be/…`, `/shorts/…`, `/live/…` (finished streams only), `/embed/…`, `m.` and `music.youtube.com` |

YouTube videos must also be at most `MAX_DURATION_SEC` long (15 minutes by default), and with the 50 MB limit longer videos come in lower quality. Playlists, channels and live streams are not supported; a link with `&list=…` downloads just that one video.

Short and share links (`t.co/…`, `/share/…`) are opened to find the real post: at most 3 redirects within 10 seconds, and every hop must stay on one of the hosts above, so the bot never visits any other site.

Public posts only. Each video must fit Telegram's 50 MB bot upload limit (the bot steps down to a lower quality when it can). Photos are sent in full size; anything over Telegram's 10 MB photo limit, or in a format Telegram can't show (e.g. WebP), is converted to JPEG.

---

## 1. Setup

### Create the bot

1. In Telegram, open **@BotFather**, send `/newbot` and follow the steps (username e.g. `kochirish_bot`).
2. Copy the token.
3. **For groups:** in @BotFather send `/setprivacy`, pick your bot, choose **Disable**. Without this the bot cannot see links in group messages. In groups the bot only answers messages that contain a supported link and stays silent otherwise.

### Configure

```bash
cp .env.example .env
```

Put the token in `.env`:

| Variable | Default | Meaning |
|---|---|---|
| `BOT_TOKEN` | – | Token from @BotFather (required) |
| `MAX_FILESIZE_MB` | 49 | Hard upload cap (Telegram allows 50) |
| `MAX_DURATION_SEC` | 900 | Longer videos are refused |
| `RATE_LIMIT_PER_MIN` | 5 | Downloads per Telegram user per minute |
| `MAX_CONCURRENT_DOWNLOADS` | 3 | Others wait in a queue |
| `COOKIES_DIR` | `./cookies` | Optional cookie files (see below) |
| `TMP_DIR` | `./tmp` | Temp downloads, wiped on start and after every request |
| `FIND_MUSIC` | true | Recognise songs (Shazam) in downloads and in voice/audio/video users send |
| `WEBHOOK_URL` | – | Webhook mode for hosts that need an incoming HTTPS URL (set automatically on Render). Empty = polling |
| `ADMIN_ID` | – | Your Telegram user id. If set, you get a message when one platform fails 5 times in a row |

To find your user id, message **@userinfobot**.

### Run locally (Python 3.12, ffmpeg)

Install ffmpeg first (`sudo apt install ffmpeg`, `brew install ffmpeg`, or `winget install ffmpeg` on Windows).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m bot.main
```

On Windows activate with `.venv\Scripts\activate`.

### Run with Docker

```bash
docker build -t social-dl-bot .
docker run -d --name social-dl-bot --restart unless-stopped --env-file .env -v ./cookies:/app/cookies social-dl-bot
```

Logs: `docker logs -f social-dl-bot`.

---

### YouTube needs a JavaScript runtime

yt-dlp needs a JavaScript runtime to read most YouTube formats. `pip install -r requirements.txt` installs **Deno** for that (the `deno` extra of yt-dlp), and the bot finds it on its own, even when pip's folder is not on PATH. On startup the log line shows `youtube js=deno`. If it says `youtube js=none`, run `pip install -U "yt-dlp[default,curl-cffi,deno]"`. If Node.js is installed, it is used as a fallback.

## 2. Instagram cookies (optional)

Instagram often answers "login required", especially for servers in data centers (VPS, Render, Railway…). A home internet connection is blocked much less. If Instagram keeps failing, give the bot a cookies file:

1. **Use a throwaway Instagram account, not your main one.** Instagram can flag or lock accounts whose cookies are used by bots.
2. Log in to that account in your browser (Chrome or Firefox).
3. Install a cookies.txt exporter extension, e.g. **"Get cookies.txt LOCALLY"** (Chrome) or **"cookies.txt"** (Firefox). Pick one that works locally and does not upload your cookies anywhere.
4. Open `instagram.com`, click the extension, export in **Netscape** format.
5. Save it as `cookies/instagram.txt` and restart the bot.

The same works for X: `cookies/x.txt` (only needed for sensitive or age-restricted posts), and for YouTube: `cookies/youtube.txt` (only if YouTube answers "Sign in to confirm you're not a bot", which mostly happens on servers, or for age-restricted videos). Use a throwaway Google account for that too.

Notes:
- The bot never asks users for passwords or cookies; this file is for you, the owner, only.
- `cookies/` and `.env` are in `.gitignore`. Never commit or share them.
- Cookies expire. If Instagram starts failing again after a few weeks, export a fresh file.
- When the file is missing, the bot simply tries without it.

---

## 3. Keep the bot online

The bot only answers while its process runs. Pick **one** place to run it: two copies with the same token make Telegram reject both (on one computer the bot refuses to start a second copy by itself).

### Option A: your Windows PC (best for Instagram and YouTube)

Home internet is blocked by Instagram and YouTube far less than servers are. In PowerShell, in the project folder:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\windows\install_autostart.ps1
```

This starts the bot now in a minimized window and again every time you log in to Windows. If it crashes it restarts after 15 seconds, and on every start it updates yt-dlp. The log is `logs\bot.log`.

- Keep the PC from sleeping while plugged in: `powercfg /change standby-timeout-ac 0`
- Turn autostart off: `powershell -ExecutionPolicy Bypass -File scripts\windows\uninstall_autostart.ps1`, then close the bot's window.

The bot is offline while the PC is off, asleep, or logged out.

### Option B: a free always-on server (online 24/7)

[Oracle Cloud Always Free](https://www.oracle.com/cloud/free/) gives a free Ubuntu VM that never sleeps (sign-up asks for a card for verification; Always Free resources are not charged). Google Cloud's e2-micro free tier also works. On the server:

```bash
curl -fsSL https://raw.githubusercontent.com/itsjamaspage/kochirishbot/main/deploy/linux/setup.sh | bash
```

The first run installs everything and asks you to put the token in `~/kochirishbot/.env` (`nano ~/kochirishbot/.env`); run the same command again and the bot starts as a service. It starts on boot, restarts on crash, and restarts weekly to pick up yt-dlp updates. Run the command again any time to update the bot. Logs: `journalctl -u kochirishbot -f`.

Servers are blocked more often by Instagram and YouTube: X and Threads usually just work, Instagram and YouTube may need `cookies/instagram.txt` / `cookies/youtube.txt` (section 2). Copy them with `scp cookies/*.txt <user>@<server-ip>:~/kochirishbot/cookies/` and restart: `sudo systemctl restart kochirishbot`.

### Option C: Render free plan (no card needed)

1. Sign in at [render.com](https://render.com) with GitHub.
2. **New → Web Service**, pick the `kochirishbot` repository.
3. Language **Docker**, Region **Frankfurt**, Instance type **Free**.
4. Environment variables: `BOT_TOKEN` = your token, `MAX_CONCURRENT_DOWNLOADS` = `1` (the free server has 512 MB).
5. Advanced → Health Check Path: `/health`. Click **Deploy**.

On Render the bot runs in webhook mode by itself (Render sets `RENDER_EXTERNAL_URL`): Telegram sends each message to `https://<name>.onrender.com/telegram`. Render's free plan sleeps after 15 minutes without visits, so the bot opens its own `/health` page every 10 minutes to stay awake. If it sleeps anyway (restart, deploy), the next Telegram message wakes it and that one reply comes 30–60 seconds late. For extra safety add a free job on [cron-job.org](https://cron-job.org) that opens `https://<name>.onrender.com/health` every 10 minutes.

A push to GitHub redeploys the bot. To get a newer yt-dlp: Render → your service → **Manual Deploy → Clear build cache & deploy**.

Run the bot in one place only: a copy started on your PC switches Telegram back to polling and Render stops getting messages (the next Render restart switches it back).

Docker on any server also works (section 1). Options A and B need no public URL, domain or open port.

---

## 4. Song finder (Shazam)

- **After a download:** when the video has music, buttons appear under it a few seconds later: 🎵 *Artist — Title* (opens Shazam), **YouTube** and **Spotify** (search). For albums the song comes as a short message under the album.
- **⬇️ MP3:** tap it under a found song and the bot sends the song as an audio file. It searches YouTube (only YouTube's own extractor, first result between 1 and 15 minutes) and falls back to SoundCloud; 30-second previews are rejected. The same song a second time is sent instantly from Telegram's cache. The button reads the song from its own message, so it keeps working after a restart.
- **Any audio:** send the bot a voice message (hold the mic next to the music), an audio file, a video or a video note, and it replies with the song. In groups reply `/song` to such a message.
- Uses the free `shazamio` library (no key). Telegram lets bots download files up to 20 MB, so larger videos need a shorter clip.
- Turn it off with `FIND_MUSIC=false` in `.env`.

---

## 5. Maintenance: when a platform stops working

Platforms change often and yt-dlp ships fixes often. **The first fix is always an update:**

```bash
pip install -U "yt-dlp[default,curl-cffi,deno]"
```

With Docker, rebuild the image without cache so the newest yt-dlp is installed:

```bash
docker build --no-cache -t social-dl-bot .
docker rm -f social-dl-bot
docker run -d --name social-dl-bot --restart unless-stopped --env-file .env -v ./cookies:/app/cookies social-dl-bot
```

If `ADMIN_ID` is set, the bot messages you after 5 failures in a row on one platform, which usually means it is time for this update.

**Threads:** the installed yt-dlp has no Threads extractor yet, so the bot uses its own fallback (`bot/threads.py`) that reads the public post page. On startup the log line says `threads=fallback` or `threads=yt-dlp`; once yt-dlp adds a Threads extractor the bot switches to it automatically.

---

## 6. How it works

1. Find the first supported link in the message; tracking parameters (`igsh`, `utm_*`, `s`, `t`, `ref_src`…) are dropped. Only the three platforms' own hosts are ever fetched.
2. Read the post info without downloading: every video and photo of the post, in order; check video durations.
3. For each video pick the best MP4 (H.264 + AAC) under 49 MB, stepping down 1080 → 720 → 480 → 360. If the size is unknown, take 720p or lower and check the real size after downloading. Photos are taken at the largest size offered.
4. Download to `tmp/<uuid>/`, merge video + audio with ffmpeg, then send: one item as a video or photo, several as albums (Telegram allows 10 per album; 11–20 items are split evenly into two). Delete the folder.
   X photos: yt-dlp skips them, so the bot reads them from the same tweet data yt-dlp already fetched (one request per tweet). Media files are only downloaded from the platforms' own CDNs, and yt-dlp is restricted to the platform's own extractor, so a tweet that just links to another site is never followed.
5. The Telegram `file_id`s are cached in memory (last 500 posts), so the same link a second time is sent instantly without downloading.

Errors users can see: unsupported link, no video or photo in the post, private / login required, too many requests, too large, download failed. Raw errors are only written to the log.

## 7. Development

```bash
pytest -q
```

```
bot/
  main.py       entry point, polling, command menu
  config.py     .env settings
  handlers.py   /start, /help, link messages, cache, queue
  detect.py     text -> platform + clean URL
  extract.py    yt-dlp wrapper, format choice, X photos, photo/video files
  threads.py    Threads fallback extractor
  errors.py     exceptions -> error codes
  texts.py      uz / ru / en strings
  limits.py     rate limit, file_id cache, failure streaks
  music.py      song recognition (Shazam) and audio clips
  cleanup.py    temp folders
tests/          detect, Threads parser (HTML fixtures: video, photo, carousel, text-only), format choice, X media, albums, handler flow
```

