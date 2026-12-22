#!/usr/bin/env bash
# Run only in development using a new local postgres instance.
set -eu
cd "$(dirname "$0")/../backend/osint-agent"
py="${PYTHON:-$PWD/.venv/bin/python}"
export POSTGRES_PASSWORD="$(python3 -c 'import secrets;print(secrets.token_hex(18))')"
db=$(docker run --rm --detach --pull=never --tmpfs /var/lib/postgresql/data:rw,size=512m \
    --env POSTGRES_USER=mma_test --env POSTGRES_PASSWORD --env POSTGRES_DB=mma_test \
    --publish 127.0.0.1::5432 pgvector/pgvector:pg16)
trap 'docker stop --time 2 "$db" >/dev/null' EXIT
port=$(docker port "$db" 5432/tcp | sed 's/^127.0.0.1://')
test -n "$port"
for _ in $(seq 1 40); do
    if docker exec "$db" pg_isready -h 127.0.0.1 -U mma_test -d mma_test >/dev/null 2>&1; then break; fi
    sleep 1
done
for file in migrations/000[1-8]_*.sql; do
    docker exec -i "$db" psql -X -q -v ON_ERROR_STOP=1 -U mma_test -d mma_test < "$file"
done
test ! -f .env || { echo "Use a clean checkout without .env"; exit 1; }
home=$(mktemp -d)
if [ "$#" -eq 0 ]; then
    set -- tests/unit tests/knowledge tests/integration/test_full_pipeline.py
fi
env -i HOME="$home" PATH=/usr/bin:/bin HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
    PYTHONPATH="$PWD/src:${TEST_DEPS:-}" \
    KNOWLEDGE_DATABASE_URL="postgresql://mma_test:$POSTGRES_PASSWORD@127.0.0.1:$port/mma_test" \
    "$py" -m pytest -p no:cacheprovider -q "$@" -rs --tb=short
