#!/usr/bin/env bash
# Run on a laptop with the trusted SSH key. This does not publish the app.
set -euo pipefail
source "$(dirname "$0")/model-target.sh"
server=${MMA_MODEL_SSH##*@}
host=${1:-$server}
route=()
case "$host" in
  "$server") ;;
  100.*)
    if ! [[ "$host" =~ ^100\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]] ||
         ! (( 10#${BASH_REMATCH[1]} >= 64 && 10#${BASH_REMATCH[1]} <= 127 &&
              10#${BASH_REMATCH[2]} <= 255 && 10#${BASH_REMATCH[3]} <= 255 )); then
      echo 'Проверьте адрес сервера в Tailscale.' >&2
      exit 2
    fi
    route=(-o "HostName=$host" -o "HostKeyAlias=$server") ;;
  *) echo 'Укажите частный адрес сервера, выданный Tailscale.' >&2; exit 2 ;;
esac
echo 'После подключения откройте http://127.0.0.1:15176/ . Для отключения нажмите Ctrl+C.'
exec ssh -N "${route[@]}" -o StrictHostKeyChecking=yes \
  -o ForwardAgent=no -o ConnectTimeout=12 -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=20 -o ServerAliveCountMax=3 \
  -L 127.0.0.1:15176:127.0.0.1:15175 "$MMA_MODEL_SSH"
