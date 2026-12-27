#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${MMA_GIGACHAT_KEY_FILE:?Set the local credential file path}"
test -r "$MMA_GIGACHAT_KEY_FILE"
if ! systemctl --user is-active --quiet mma-giga-relay.service; then
  systemd-run --user --collect --unit=mma-giga-relay --working-directory="$PWD" \
    --property=UMask=0077 --property=Restart=on-failure --property=RestartSec=10 \
    --setenv="MMA_GIGACHAT_KEY_FILE=$MMA_GIGACHAT_KEY_FILE" \
    /usr/bin/bash "$PWD/scripts/home/gigachat-relay.sh"
fi
