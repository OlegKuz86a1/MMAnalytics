#!/bin/sh
# Выполнять на сервере: sudo sh /opt/macromind-radar/hackathon/deploy/public-url.sh
set -eu
if ! systemctl is-active --quiet radar-public-tunnel; then
    echo 'Публичный туннель сейчас не работает' >&2
    exit 1
fi
url=$(journalctl -u radar-public-tunnel --no-pager -n 200 -o cat |
    grep -oE 'https://[a-z0-9]+\.lhr\.life' | tail -1)
if [ -z "$url" ]; then
    echo 'Адрес ещё не выдан; проверьте журнал службы' >&2
    exit 1
fi
curl --fail --silent --show-error --max-time 20 "$url/api/health" >/dev/null
printf '%s\n' "$url"
