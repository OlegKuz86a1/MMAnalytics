#!/usr/bin/env bash
# Isolated test cluster. Only public industry materials. Never reuse a pre-existing fund database.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
cfg='.env.industry.local'
name=mma-industry-public
if docker container inspect "$name" >/dev/null 2>&1; then
  test -s "$cfg" && test "$(docker inspect -f '{{index .Config.Labels "mma.public"}}' "$name")" = industry || { echo "Проверьте имя и профиль контейнера"; exit 1; }
  docker start "$name" >/dev/null
else
  test ! -e "$cfg" || { echo "Найден старый профиль"; exit 1; }
  export POSTGRES_PASSWORD="$(python3 -c 'import secrets;print(secrets.token_hex(24))')"
  docker run --detach --pull=never --name "$name" --label mma.public=industry \
    -e POSTGRES_PASSWORD -e POSTGRES_DB=industry -e POSTGRES_USER=mma_public \
    --publish 127.0.0.1:15439:5432 pgvector/pgvector:pg16 >/dev/null
  printf 'MMA_INDUSTRY_DATABASE_URL=postgresql://mma_public:%s@127.0.0.1:15439/industry\n' "$POSTGRES_PASSWORD" >"$cfg"
  unset POSTGRES_PASSWORD
fi
for i in $(seq 1 40);do
  if docker exec "$name" pg_isready -h 127.0.0.1 -U mma_public -d industry >/dev/null;then break;fi
  sleep 1
done
for file in migrations/000[1-8]_*.sql; do
  docker exec -i "$name" psql -X -q -v ON_ERROR_STOP=1 -U mma_public -d industry < "$file"
done
echo "База открытых публикаций MMA доступна на локальном порту 15439."
