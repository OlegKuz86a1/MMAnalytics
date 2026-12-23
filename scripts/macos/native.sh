# Sourced by MMA-Dev.command. Keep the native instance separate from the Docker volume.
py="$state/venv/bin/python"
if [ ! -x "$py" ]; then
    for cmd in python3.11 python3.12 python3.10 python3; do
        if command -v "$cmd" >/dev/null && "$cmd" -c 'import sys;sys.exit(not ((3,10) <= sys.version_info[:2] <= (3,12)))'; then
            "$cmd" -m venv "$state/venv"
            break
        fi
    done
fi
[ -x "$py" ] || die 'Для запуска без Docker установите Python 3.11.'
command -v npm >/dev/null && node -e 'process.exit(+process.versions.node.split(".")[0]<20?1:0)' ||
    die 'Установите Node.js 22 с npm.'
if [ ! -f "$state/pyproject.toml" ] || ! cmp -s backend/osint-agent/pyproject.toml "$state/pyproject.toml"; then
    "$py" -m pip install -e "$ROOT/backend/osint-agent[dev]" 'debugpy>=1.8,<2'
    cp backend/osint-agent/pyproject.toml "$state/pyproject.toml"
fi
if [ ! -x front/node_modules/.bin/vite ] || ! cmp -s front/package-lock.json "$state/package-lock.json"; then
    (cd front && npm ci --no-fund --no-audit)
    cp front/package-lock.json "$state/package-lock.json"
fi

"$py" - <<'PY'
import socket
for port in (15178,18080):
    with socket.socket() as check:
        try:
            check.bind(('127.0.0.1',port))
        except OSError:
            raise SystemExit(f'Порт {port} занят. Остановите предыдущий запуск.')
PY
children=()
finish() {
    trap - EXIT INT TERM HUP
    for pid in "${children[@]:-}"; do
        if [ -n "$pid" ]; then kill "$pid" 2>/dev/null || true; fi
    done
    wait || true
}
trap finish EXIT
trap 'exit 0' INT TERM HUP
if [ "$with_models" = 1 ]; then
    ssh -F /dev/null -nNT -i "$state/models_ed25519" -o IdentitiesOnly=yes \
        -o "UserKnownHostsFile=\"$ROOT/scripts/macos/known_hosts\"" -o GlobalKnownHostsFile=/dev/null \
        -o StrictHostKeyChecking=yes -o BatchMode=yes -o ForwardAgent=no \
        -o ConnectTimeout=8 -o ExitOnForwardFailure=yes -o ServerAliveInterval=20 \
        -L 127.0.0.1:8090:127.0.0.1:8090 -L 127.0.0.1:18096:127.0.0.1:18096 \
        datapuls@192.168.1.250 &
    children+=("$!")
fi
if command -v redis-server >/dev/null; then
    redis-server --bind 127.0.0.1 --port 16383 --save "" --appendonly no --loglevel warning &
    children+=("$!")
else
    echo 'Redis не установлен. Для проверки кеша запустите режим Docker.'
fi
(
    cd "$state"
    export PITCHDECK_LOCAL_API=http://127.0.0.1:8090/v1 PITCHDECK_MODEL=qwen4
    export LLM_PROVIDER=local LLM_BASE_URL=http://127.0.0.1:8090/v1 LLM_MODEL=qwen4
    export PITCHDECK_DATA_DIR="$state/projects" MMA_PUBLIC_RESEARCH_DIR="$state/public"
    export MMA_DECK_EIS_DB="$state/eis/contracts.sqlite" MMA_DECK_AUTO=1
    export REDIS_HOST=127.0.0.1 REDIS_PORT=16383 PITCHDECK_ALLOW_REMOTE_LLM=false
    export PYTHONPATH="$ROOT/backend/osint-agent/src"
    cmd=(-m uvicorn osint_agent.main:create_app --factory --env-file "$state/api.env"
        --host 127.0.0.1 --port 18080 --no-proxy-headers)
    if [ "$mode" = native-debug ]; then
        exec "$py" -m debugpy --listen 127.0.0.1:15678 "${cmd[@]}"
    fi
    exec "$py" "${cmd[@]}" --reload --reload-dir "$PYTHONPATH" --reload-include '*.json'
) &
backend_pid=$!
children+=("$backend_pid")
(
    cd "$ROOT/front"
    export MMA_DEV_NATIVE=1
    exec ./node_modules/.bin/vite --config vite.mac.config.js
) &
ui_pid=$!
children+=("$ui_pid")
wait_for_workspace || die 'Проверьте журнал запуска в этом окне.'
model_status
show_url
echo 'Оставьте окно открытым. Для остановки нажмите Control+C.'
while kill -0 "$backend_pid" 2>/dev/null && kill -0 "$ui_pid" 2>/dev/null; do sleep 2; done
die 'Один из процессов остановился. Проверьте журнал выше.'
