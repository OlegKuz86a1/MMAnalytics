"""Small fixed public benchmark. No decks, personal data, cross-provider retries or paid default."""

import argparse
import asyncio
import json
import os
from collections import Counter
from hashlib import sha256
from time import monotonic

import httpx

from osint_agent import analysis_profile
from osint_agent.pitchdeck import verification
from osint_agent.research import deep, search_routes, search_session
from osint_agent.research.memo_sources import source_url

# Public, reproducible queries only. No project names or terms extracted from user files.
QUERIES = (
    ("identity", "ru", "Ростсельмаш официальный сайт реквизиты ИНН"),
    ("identity", "ru", "производитель насосов Ливгидромаш реквизиты официальный сайт"),
    ("market", "ru", "рынок промышленных роботов Россия 2025 статистика установок"),
    ("market", "en", "industrial robots installations 2025 annual statistics"),
    ("rivals", "ru", "производители расходомеров России сравнительные испытания"),
    ("rivals", "en", "industrial ultrasonic flow meters vendors product comparison"),
    ("demand", "ru", "поставка оптических датчиков акт приемки заказчик закупка"),
    ("demand", "en", "optical sensor deployment customer trial results report"),
    ("technology", "ru", "промышленные датчики давления паспорт технические характеристики"),
    ("technology", "en", "pressure transmitter datasheet measurement accuracy"),
    ("recent", "ru", "промышленные роботы ввод в эксплуатацию завод 2026"),
    ("recent", "en", "industrial robotics deployments factory 2026"),
)


def plan(provider, limit):
    rows = QUERIES[:limit]
    if not 1 <= limit <= len(QUERIES):
        raise ValueError("Invalid query limit")
    if any(analysis_profile.blocked_query(q, always=True) for _, _, q in rows):
        raise ValueError("Проверка данных заблокировала запрос. Сверьте словари.")
    return dict(
        provider=provider,
        max_requests=len(rows),
        queries=rows,
        batch=sha256(json.dumps(rows).encode()).hexdigest(),
    )


async def run(batch):
    if search_routes.mode() != batch["provider"]:
        raise ValueError("Search profile mismatch")
    keys = search_routes.credentials(os.getenv)
    if not search_routes.web(keys):
        raise ValueError("Для выбранного сервиса нет ключа или идентификатора каталога.")
    records = []
    statuses = Counter()
    async with httpx.AsyncClient(
        timeout=15, trust_env=False, proxy=verification.search_proxy()
    ) as c:
        with search_session.session() as session:
            for n, (_, lang, text) in enumerate(batch["queries"], 1):
                start = monotonic()
                page = await deep.fetch(c, keys, lang, text)
                if page["provider"] != batch["provider"] + "_search":
                    raise ValueError("Unexpected provider")
                links = []
                for item in page["items"]:
                    url = source_url(item.get("url") or "")
                    if url and "?" not in url and url not in links:
                        links.append(url)
                statuses[page["status"]] += 1
                records.append(
                    dict(
                        number=n,
                        status=page["status"],
                        error=page.get("error_code"),
                        ms=round((monotonic() - start) * 1000),
                        urls=links,
                    )
                )
                if session.blocked or page["status"] == "rate_limited":
                    break
            return dict(batch, statuses=dict(statuses), rows=records, counters=dict(session.counts))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=("yandex", "exa", "tavily"), required=True)
    parser.add_argument("--limit", type=int, default=len(QUERIES))
    parser.add_argument("--run", action="store_true", help="Run live queries. May incur charges.")
    args = parser.parse_args()
    os.environ["MMA_DECK_SEARCH_PROVIDER"] = args.provider
    batch = plan(args.provider, args.limit)
    output = asyncio.run(run(batch)) if args.run else dict(batch, dry_run=True)
    print(json.dumps(output, ensure_ascii=False, indent=2))
    if args.run and set(output["statuses"]) - {"ok", "empty"}:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
