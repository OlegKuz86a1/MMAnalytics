#!/bin/bash
# Finder and Terminal, including the system Bash 3.2 on macOS.
set -euo pipefail
umask 077
export PATH="/Applications/Docker.app/Contents/Resources/bin:/opt/homebrew/opt/node@22/bin:/usr/local/opt/node@22/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
cd "$(dirname "$0")"
ROOT="$PWD"
state="$ROOT/.mma-dev"
ui=http://127.0.0.1:15178
api=http://127.0.0.1:18080
mode=${1:-start}
with_models=0

die() { printf '\n%s\n' "$*" >&2; exit 1; }
show_url() {
    echo "Интерфейс — $ui/"
    echo "Методы сервера — $api/docs"
    if [ "$(uname -s)" = Darwin ]; then open "$ui/" || true; fi
}
healthy() {
    curl -q --noproxy '*' -fs --max-time 3 "$api/health" | grep -q '"osint-agent"' &&
    curl -q --noproxy '*' -fs --max-time 3 "$ui/health" | grep -q '"osint-agent"' &&
    curl -q --noproxy '*' -fs --max-time 3 "$ui/" | grep -qi '<title>MacroMind' &&
    curl -q --noproxy '*' -fs --max-time 3 "$ui/api/v1/pitchdeck/projects/settings" | grep -q '"methodology"'
}
wait_for_workspace() {
    for attempt in {1..75}; do
        if [ -n "${backend_pid:-}" ]; then
            kill -0 "$backend_pid" 2>/dev/null && kill -0 "$ui_pid" 2>/dev/null || return 1
        fi
        if healthy; then return; fi
        sleep 1
    done
    return 1
}
model_status() {
    if curl -q --noproxy '*' -fs --max-time 10 "$ui/api/v1/pitchdeck/status" | grep -Eq '"model_installed"[[:space:]]*:[[:space:]]*true'; then
        echo 'Сервер видит Qwen4.'
    else
        echo 'Qwen4 недоступна. Можно работать с кодом и запускать тесты.'
        echo 'Для полного анализа подключите модель по инструкции MACOS.md.'
    fi
}
prepare_key() {
    if [ ! -e "$state/models_ed25519" ] && [ ! -e "$state/models_ed25519.pub" ]; then
        ssh-keygen -q -t ed25519 -N '' -C mma-dev-mac -f "$state/models_ed25519"
    fi
    [ -s "$state/models_ed25519" ] && [ -s "$state/models_ed25519.pub" ] ||
        die 'Пара ключей неполная. Проверьте папку .mma-dev.'
    echo 'Для подключения моделей передайте администратору только следующую строку.'
    ssh-keygen -y -f "$state/models_ed25519"
    echo 'Закрытый ключ остаётся на Mac. После согласования запустите ./MMA-Dev.command start --models'
}

[ -f scripts/macos/compose.yaml ] && [ -f front/workbench.html ] &&
    [ -f backend/osint-agent/pyproject.toml ] || die 'Распакуйте архив полностью. Оставьте файл запуска в корне проекта.'
mkdir -p "$state"
if [ ! -f "$state/api.env" ]; then cp scripts/macos/api.env.example "$state/api.env"; fi
case "$mode" in
    key) prepare_key; exit 0 ;;
    start|debug|native|native-debug|stop|test|logs|status) ;;
    *) die 'Режимы запуска — start, debug, native, native-debug, key, stop, test, logs, status.' ;;
esac
if [ "${2:-}" = --models ]; then
    [ -s "$state/models_ed25519" ] || die 'Сначала выполните ./MMA-Dev.command key и согласуйте доступ к моделям.'
    [ -s "$state/known_hosts" ] || die 'Сохраните проверенный ключ сервера в .mma-dev/known_hosts. См. MACOS.md.'
    source "$ROOT/scripts/home/model-target.sh"
    with_models=1
elif [ "$#" -gt 1 ]; then
    die 'Допустим только дополнительный параметр --models.'
fi
if [ "$mode" = native ] || [ "$mode" = native-debug ]; then
    profile=backend/osint-agent/profiles/qwen4-test.env
    if [ ! -e "$profile" ]; then cp scripts/macos/qwen4.env.example "$profile"; fi
    source "$ROOT/scripts/macos/native.sh"
    exit 0
fi
command -v docker >/dev/null || die 'Установите Docker Desktop для Mac или выберите режим native. Подробнее в MACOS.md.'
docker compose version >/dev/null 2>&1 || die 'Нужен Docker Compose версии 2. Он входит в Docker Desktop.'
if ! docker info >/dev/null 2>&1; then
    if [ "$(uname -s)" = Darwin ]; then
        echo 'Запускаю Docker Desktop. Дождитесь его готовности.'
        open -a Docker || die 'Откройте Docker Desktop вручную.'
        for attempt in {1..60}; do docker info >/dev/null 2>&1 && break; sleep 2; done
    fi
    docker info >/dev/null 2>&1 || die 'Docker недоступен. Проверьте Docker Desktop.'
fi
case "$(docker context inspect --format '{{.Endpoints.docker.Host}}')" in
    unix://*) ;;
    *) die 'Выберите локальный контекст Docker Desktop.' ;;
esac
case "${DOCKER_HOST:-}" in ""|unix://*) ;; *) die 'Для этого проекта нужен локальный Docker.' ;; esac
export MMA_MAC_ENV=./.mma-dev/api.env
project=mma-dev
if [ "$mode" = test ]; then
    export MMA_MAC_ENV=./scripts/macos/api.env.example
    project=mma-dev-tests
fi
args=(--project-directory "$ROOT" -p "$project" -f scripts/macos/compose.yaml)
if [ "$mode" = debug ]; then args+=(-f scripts/macos/debug.yaml); fi
if [ "$with_models" = 1 ]; then args+=(-f scripts/macos/models.yaml); fi
dc() { docker compose "${args[@]}" "$@"; }

case "$mode" in
    stop) dc down --remove-orphans; echo 'Сервисы остановлены. Тестовые документы сохранены.' ;;
    logs) dc logs --tail 70 --follow ;;
    status) dc ps; healthy || die 'Интерфейс или сервер пока недоступен.'; model_status ;;
    test)
        # Tests never inherit private settings, live projects or the model tunnel.
        dc build ui api
        dc run --no-deps --rm -e PITCHDECK_DATA_DIR=/tmp/mma-tests -e MMA_PUBLIC_RESEARCH_DIR=/tmp/public-tests -e MMA_DECK_AUTO=0 api python -m pytest -p no:cacheprovider -q tests/unit
        dc run --no-deps --rm ui npm test
        ;;
    start|debug)
        echo 'Запускаю отдельную среду разработки. При первой сборке нужен интернет.'
        dc up --build -d --remove-orphans || die 'Сборка не завершена. Проверьте сообщения выше и раздел диагностики в MACOS.md.'
        wait_for_workspace || { dc logs --tail 30 api ui; die 'Не удалось открыть рабочее пространство.'; }
        if [ "$mode" = debug ]; then echo 'Отладчик Python доступен на 127.0.0.1:15678.'; fi
        model_status
        show_url
        echo 'После работы выполните ./MMA-Dev.command stop'
        ;;
esac
