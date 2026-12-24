#!/usr/bin/env bash
# Connect the local workstation to MMA 2.0. No LAN listener.
set -euo pipefail
source "$(dirname "$0")/model-target.sh"
if ! systemctl --user is-active --quiet mma2-home-access.service; then
  systemd-run --user --unit=mma2-home-access --description="MMA 2.0 private home access" \
    --property=Restart=on-failure --property=RestartSec=10 \
    /usr/bin/ssh -N -o StrictHostKeyChecking=yes -o BatchMode=yes \
    -o ExitOnForwardFailure=yes -o ServerAliveInterval=20 -o ServerAliveCountMax=3 \
    -L 127.0.0.1:15176:127.0.0.1:15176 "$MMA_MODEL_SSH"
fi
for i in {1..15};do
  if curl --noproxy '*' -sf --max-time 2 http://127.0.0.1:15176/health |grep -q osint-agent;then
    echo 'http://127.0.0.1:15176/'
    exit 0
  fi
  sleep 1
done
echo 'Сервер не ответил. Проверьте systemctl --user status mma2-home-access' >&2
exit 1
