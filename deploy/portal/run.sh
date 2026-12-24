#!/bin/bash
set -euo pipefail
export HOME="$(realpath ../../..)" PYTHONPATH="$PWD"
export PORTAL_DATA="$(realpath ../state)"
export TMPDIR="$PORTAL_DATA/tmp"
unset PITCHDECK_DATA_DIR MMA_PUBLIC_RESEARCH_DIR MMA_STATIC_DIR
exec "$HOME/apps/mma-harness/.venv/bin/python" -m uvicorn portal:create --factory --host 127.0.0.1 --port 15181 --no-access-log --no-proxy-headers --limit-concurrency 72
