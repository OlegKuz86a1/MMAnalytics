#!/usr/bin/env bash
# Private fixture site. Never use a production repository or a public listener.
set -euo pipefail
cd "$(dirname "$0")/../.."
umask 077
export MMA_DOCUMENTS_D1_ROOT="$PWD/runtime/documents-d1"
if [[ -f "$MMA_DOCUMENTS_D1_ROOT/audit/calc-pkgs/calc/usr/lib/libreoffice/program/libsclo.so" ]]; then
  export MMA_CALC_HOME="$MMA_DOCUMENTS_D1_ROOT/audit/calc-pkgs/calc/usr/lib/libreoffice"
fi
export PITCHDECK_DATA_DIR="$MMA_DOCUMENTS_D1_ROOT"
export PITCHDECK_MODEL=qwen4
export PITCHDECK_LOCAL_API=http://127.0.0.1:8090/v1
if [[ -x "$MMA_DOCUMENTS_D1_ROOT/local-tools/usr/bin/tesseract" ]]; then
  export MMA_LOCAL_TOOLS="$MMA_DOCUMENTS_D1_ROOT/local-tools"
fi
export MMA_STATIC_DIR="$PWD/front/dist-home"
export PYTHONPATH="$PWD/backend/osint-agent/src:$PWD/backend/osint-agent"
mkdir -p "$PITCHDECK_DATA_DIR"
test "$(realpath "$PITCHDECK_DATA_DIR")" = "$PITCHDECK_DATA_DIR"
test -f "$MMA_STATIC_DIR/index.html"
python -c 'from osint_agent.api.deals import documents_enabled; assert documents_enabled()'
echo "Тестовая база $PITCHDECK_DATA_DIR/deals.sqlite3"
exec python -m uvicorn web:app --app-dir scripts/home --lifespan off --host 127.0.0.1 --port 15186 --no-access-log
