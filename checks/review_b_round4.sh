#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/.."
export TEST_DEPS="$PWD/backend/osint-agent/tests/knowledge"
bash checks/test_pg.sh ../../checks/review_b_round4.py
