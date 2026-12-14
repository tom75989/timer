#!/usr/bin/env bash
# Run as root on the server from inside a checkout of this repo:  sudo ./deploy/install.sh
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/news-detective

id news-detective >/dev/null 2>&1 || useradd --system --home /var/lib/news-detective --shell /usr/sbin/nologin news-detective
install -d -o news-detective -g news-detective /var/lib/news-detective
install -d "$APP"
cp -r "$SRC/news_detective" "$SRC/requirements.txt" "$APP/"
[ -d "$APP/.venv" ] || python3 -m venv "$APP/.venv"
"$APP/.venv/bin/pip" install -q --upgrade pip
"$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"

if [ ! -f /etc/news-detective.env ]; then
  install -m 600 /dev/null /etc/news-detective.env
  echo "ANTHROPIC_API_KEY=" >> /etc/news-detective.env
  echo "Created /etc/news-detective.env: put your Anthropic API key in it, then: systemctl restart news-detective"
fi

cp "$SRC/deploy/news-detective.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now news-detective
systemctl restart news-detective
echo "Logs:   journalctl -u news-detective -f"
echo "Report: cd $APP && sudo -u news-detective ND_DB=/var/lib/news-detective/news_detective.sqlite $APP/.venv/bin/python -m news_detective report"
