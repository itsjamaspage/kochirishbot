#!/usr/bin/env bash
# One-command setup on a fresh Ubuntu/Debian server (e.g. Oracle Cloud Always Free):
#   curl -fsSL https://raw.githubusercontent.com/itsjamaspage/kochirishbot/main/deploy/linux/setup.sh | bash
# Run it again any time to update the bot. It installs ffmpeg + Python, clones
# the repo to ~/kochirishbot, and runs the bot as a systemd service that starts
# on boot, restarts on crash, and restarts weekly to pick up yt-dlp updates.
set -euo pipefail

REPO="${REPO:-https://github.com/itsjamaspage/kochirishbot.git}"
DIR="${DIR:-$HOME/kochirishbot}"
SERVICE=kochirishbot

sudo apt-get update -y
sudo apt-get install -y git ffmpeg python3 python3-venv python3-pip

if [ -d "$DIR/.git" ]; then
  git -C "$DIR" pull --ff-only
else
  git clone "$REPO" "$DIR"
fi
cd "$DIR"
python3 -m venv .venv
.venv/bin/pip install -q -U pip
.venv/bin/pip install -q -r requirements.txt

if [ ! -f .env ] || ! grep -qE '^BOT_TOKEN=.+' .env; then
  [ -f .env ] || cp .env.example .env
  chmod 600 .env
  echo
  echo "Put your bot token in $DIR/.env (BOT_TOKEN=...), e.g.:  nano $DIR/.env"
  echo "Then run this script again."
  exit 1
fi

sudo tee /etc/systemd/system/$SERVICE.service > /dev/null <<UNIT
[Unit]
Description=kochirish_bot Telegram bot
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$DIR
Environment=PYTHONUNBUFFERED=1
# Newest yt-dlp on every start; a failed update does not block the start.
ExecStartPre=-$DIR/.venv/bin/pip install -q -U "yt-dlp[default,curl-cffi,deno]"
ExecStart=$DIR/.venv/bin/python -m bot.main
Restart=always
RestartSec=10
# Restart once a week so the update above runs regularly.
RuntimeMaxSec=7d

[Install]
WantedBy=multi-user.target
UNIT

sudo systemctl daemon-reload
sudo systemctl enable $SERVICE
sudo systemctl restart $SERVICE
sleep 5
sudo systemctl --no-pager status $SERVICE | head -n 12
echo
echo "Logs: journalctl -u $SERVICE -f"
