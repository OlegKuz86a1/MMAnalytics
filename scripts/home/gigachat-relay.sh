#!/usr/bin/env bash
# Laptop only. The remote socket accepts coded observations from the private MMA.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
source scripts/home/model-target.sh
: "${MMA_GIGACHAT_KEY_FILE:?Set the local credential file path}"
: "${XDG_RUNTIME_DIR:?No private runtime directory}"
mkdir -p -m 700 "$XDG_RUNTIME_DIR/mma-giga"
export MMA_GIGACHAT_LISTEN="$XDG_RUNTIME_DIR/mma-giga/writer.sock"
options=(-o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=8 -o ServerAliveInterval=20 -o ServerAliveCountMax=3)
# OpenSSH may leave a stale remote socket on disconnect. Never replace a live listener.
remote=$(ssh "${options[@]}" "$MMA_APP_SSH" python3 - <<'PY'
import os, socket, stat
from pathlib import Path
folder = Path.home() / "apps/mma-harness/mma2/relay"
folder.mkdir(mode=0o700, exist_ok=True)
st = folder.lstat()
if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
    raise SystemExit("Unsafe relay directory")
path = folder / "writer.sock"
if path.is_socket() and not path.is_symlink() and path.stat().st_uid == os.getuid():
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(3)
        try:
            probe.connect(str(path))
        except ConnectionRefusedError:
            path.unlink()
        else:
            raise SystemExit("Relay already active")
print(path)
PY
)
[[ "$remote" =~ ^/[a-zA-Z0-9_./-]+/relay/writer.sock$ ]]
backend/osint-agent/.venv/bin/python -m osint_agent.pitchdeck.giga_relay &
worker=$!
trap 'kill "$worker" 2>/dev/null || true' EXIT
for i in {1..60}; do
  kill -0 "$worker"
  if [[ -S "$MMA_GIGACHAT_LISTEN" ]]; then break; fi
  sleep 0.2
done
[[ -S "$MMA_GIGACHAT_LISTEN" ]]
ssh -N "${options[@]}" -o ExitOnForwardFailure=yes -R "$remote:$MMA_GIGACHAT_LISTEN" "$MMA_APP_SSH" &
tunnel=$!
trap 'kill "$worker" "$tunnel" 2>/dev/null || true' EXIT
wait -n "$tunnel" "$worker"
exit 1
