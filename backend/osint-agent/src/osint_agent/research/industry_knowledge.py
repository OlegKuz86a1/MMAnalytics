"""Read the public sector corpus via MMA's PostgreSQL documents/snapshots/chunks."""

import asyncio
import hashlib
import io
import json
import os
import re
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from urllib.parse import urljoin

from dotenv import dotenv_values
from lxml import html
from openpyxl import load_workbook
from psycopg.types.json import Jsonb

from osint_agent.knowledge.pg_repository import KnowledgePgRepository

from .industry_reader import ROS, download

LANDING = "https://rosstat.gov.ru/enterprise_industrial"
SPACE = "mma-public-industry"
TYPES = [
    "industry_rosstat",
    "industry_analysis",
    "industry_ranking",
    "industry_association",
    "industry_exhibition",
    "industry_comparison",
    "industry_statistics",
]


def repo():
    url = os.getenv("MMA_INDUSTRY_DATABASE_URL")
    if not url:
        local = Path(__file__).resolve().parents[3] / ".env.industry.local"
        if local.is_file():
            url = dotenv_values(local, interpolate=False).get("MMA_INDUSTRY_DATABASE_URL")
    if not url:
        return None
    return KnowledgePgRepository(url, application_name="mma-public-industry")


def links(raw, year):
    page = html.fromstring(raw, parser=html.HTMLParser(no_network=True, encoding="utf-8"))
    results = {}
    for block in page.xpath(
        '//div[contains(concat(" ",normalize-space(@class)," ")," document-list__item ")]'
    ):
        title = " ".join(block.xpath('string(.//div[@class="document-list__item-title"])').split())
        m = re.fullmatch(
            r"Производство основных видов продукции в натуральном выражении(?: в соответствии с ОКПД2)? за (20\d\d) год\.?",
            title,
            re.I,
        )
        if not m or not year - 3 <= int(m[1]) < year:
            continue
        for href in block.xpath(".//a/@href"):
            if href.lower().endswith(".xlsx") and href.startswith("/storage/mediabank/"):
                results[int(m[1])] = urljoin(LANDING, href)
    return {k: results[k] for k in sorted(results, reverse=True)[:2]}


def parse_book(raw, year):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if sum(x.file_size for x in z.infolist()) > 100_000_000:
            raise ValueError("Размер книги")
    book = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False)
    try:
        for sheet in book:
            if not re.fullmatch(r"\d\d", sheet.title):
                continue
            correct = False
            header = False
            group = None
            for n, row in enumerate(sheet.iter_rows(max_col=3, values_only=True), 1):
                name, code, total = row
                name = " ".join(str(name or "").split()).replace(";^", " / ")
                code = str(code or "").strip()
                if n == 1:
                    correct = str(year) in name and "Российской Федерации" in name
                    if not correct:
                        break
                if n < 12 and "Код" in code and "всего" in str(total).lower():
                    header = True
                if not header:
                    continue
                if re.fullmatch(r"\d{2}(?:\.\d{1,3})+", code) and name:
                    group = (name, code)
                elif group and name and re.fullmatch(r"\d{3}", code):
                    if type(total) not in (int, float) or total < 0:
                        continue
                    yield dict(
                        year=year,
                        product=group[0],
                        code=group[1],
                        unit=name,
                        unit_code=code,
                        value=str(total),
                        row=n,
                        sheet=sheet.title,
                    )
                else:
                    group = None
    finally:
        book.close()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def store_document(db, kind, url, title, sha, metadata, chunks):
    """Atomically publish immutable excerpts and source metadata, scoped to the public corpus."""
    from uuid import uuid4

    if not chunks or kind not in [*TYPES, *AUTO_TYPES.values()]:
        return 0
    slug = digest(
        json.dumps([kind, url, sha, metadata, chunks], sort_keys=True, ensure_ascii=False).encode()
    )
    with db.tx() as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (slug,))
        if c.execute(
            "SELECT 1 FROM documents WHERE workspace_id=%s AND origin_id=%s", (SPACE, slug)
        ).fetchone():
            return 0
        did, sid = uuid4(), uuid4()
        c.execute(
            """INSERT INTO documents (id,source_type,workspace_id,origin_id,url,title,checksum,metadata,index_status)
           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'ready')""",
            (did, kind, SPACE, slug, url, title[:240], sha, Jsonb(metadata)),
        )
        c.execute(
            """INSERT INTO source_snapshots (id,document_id,content_hash,parse_status,extraction_version)
           VALUES (%s,%s,%s,'ok','industry-1')""",
            (sid, did, sha),
        )
        with c.cursor() as cur:
            cur.executemany(
                """INSERT INTO chunks (document_id,snapshot_id,chunk_index,text,heading,page,content_hash,lang,preprocessing_version)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,'ru','industry-1')""",
                [
                    (did, sid, i, text, heading, page, digest(text.encode()))
                    for i, (text, heading, page) in enumerate(chunks)
                ],
            )
    return len(chunks)


def sync_book(db, raw, year, url):
    chunks = []
    for r in parse_book(raw, year):
        text = f"Россия • выпуск • {year} год • ОКПД2 {r['code']} • {r['product']} • {r['value']} {r['unit']} • лист {r['sheet']}, строка {r['row']}"
        chunks.append((text, json.dumps(r, ensure_ascii=False), None))
    if not chunks:
        raise ValueError("Не удалось распознать таблицу Росстата")
    return store_document(
        db,
        TYPES[0],
        url,
        f"Росстат · производство продукции в натуральном выражении за {year} год",
        digest(raw),
        {"year": year, "landing": LANDING},
        chunks,
    )


async def refresh():
    db = repo()
    if not db:
        raise RuntimeError("Не настроена база отраслевой аналитики")
    try:
        _, page, _ = await asyncio.wait_for(download(LANDING, ROS, workbook=True), 35)
        urls = links(page, date.today().year)
        if not urls:
            raise ValueError("Росстат изменил формат страницы")
        for year, url in urls.items():
            final, raw, _ = await asyncio.wait_for(download(url, ROS, workbook=True), 45)
            count = await asyncio.to_thread(sync_book, db, raw, year, final)
            print(year, final, count, flush=True)
    finally:
        db.close()


def category(term, product):
    from .russian import significant

    if re.search(r"\b(?:услуг|перевоз|ремонт|аренд|консалтинг)", term, re.I):
        return None
    head = re.split(
        r"\s+(?:для|на основе|кроме|за исключением|из|предназначенн)\b|[,;(]", product.casefold()
    )[0]
    words = [w for w in re.findall("[а-яёa-z0-9]{3,}", term.casefold()) if significant(w)]
    stems = [w[: min(8, max(4, len(w) - 1))] for w in words]
    if not stems or not any(len(w) >= 4 for w in stems):
        return None
    hits = [w for w in stems if re.search(r"\b" + re.escape(w), head)]
    if not hits:
        return None
    if (
        len(stems) == 1
        and not head.startswith(hits[0])
        and not (head.startswith("изделия ") and "издел" in term.casefold())
    ):
        return None
    if len(hits) == len(stems):
        return "match"
    if len(hits) >= 2 and len(hits) == len(stems) - 1 and stems[-1] in hits:
        return "related"
    return None


def stats(db, term):
    from .russian import significant

    words = significant(term)
    if not words:
        return []
    clause = " OR ".join("c.text ILIKE %s" for _ in words)
    with db.tx() as c:
        rows = c.execute(
            f"""WITH latest AS (
            SELECT DISTINCT ON (metadata->>'year') id,url,checksum FROM documents
            WHERE workspace_id=%s AND source_type='industry_rosstat' AND withdrawn_at IS NULL AND deal_id IS NULL
            ORDER BY metadata->>'year',retrieved_at DESC,id DESC)
            SELECT c.heading,d.url,d.checksum FROM latest d JOIN chunks c ON c.document_id=d.id
            WHERE {clause}""",
            [SPACE] + ["%" + w + "%" for w in words],
        ).fetchall()
    matched = {}
    for row in rows:
        rec = json.loads(row["heading"])
        scope = category(term, rec["product"])
        if not scope:
            continue
        full = scope == "match"
        key = (rec["code"], rec["unit_code"], rec["unit"], rec["product"].casefold())
        r = matched.setdefault(
            key,
            dict(
                product=rec["product"],
                unit=rec["unit"],
                code=rec["code"],
                related=not full,
                years=[],
            ),
        )
        r["years"].append(
            {k: rec[k] for k in ("year", "value", "sheet", "row")}
            | dict(url=row["url"], sha=row["checksum"])
        )
    answers = []
    for row in matched.values():
        v = row["years"]
        v.sort(key=lambda x: x["year"])
        if len(v) == 2 and v[1]["year"] - v[0]["year"] == 1 and Decimal(v[0]["value"]) > 0:
            row["change"] = str(
                ((Decimal(v[1]["value"]) / Decimal(v[0]["value"]) - 1) * 100).quantize(
                    Decimal("0.1")
                )
            )
        answers.append(row)
    return sorted(
        answers,
        key=lambda x: (
            x["related"],
            -len(x["years"]),
            len(x["code"]),
            len(x["product"]),
            x["code"],
        ),
    )[:5]


if __name__ == "__main__":
    asyncio.run(refresh())

ANALYTICS = TYPES[1:]


def sync_reports(db, pack):
    """Only public primary excerpts. Never store company identifiers, user prompts or model answers."""
    groups = {}
    for x in pack["cards"]:
        kind = "industry_" + ("ranking" if x["kind"] == "rating" else x["kind"])
        if kind not in ANALYTICS or not x["direct"]:
            continue
        groups.setdefault((kind, x["url"], x["sha"]), []).append(x)
    count = 0
    for (kind, url, sha), items in groups.items():
        chunks = [
            (x["quote"], "Прогноз" if x["forecast"] else "Фрагмент публикации", x["page"])
            for x in sorted(items, key=lambda x: x["quote"])
        ]
        count += store_document(
            db, kind, url, items[0]["title"], sha, {"format": items[0]["format"]}, chunks
        )
    return count


def search(db, term, *, include_tables=True):
    """Require every term. Restrict results before ranking to public documents without deal or evidence joins."""
    words = list(dict.fromkeys(re.findall(r"[a-zа-яё0-9]{2,}", term.casefold())))[:8]
    if not words:
        return []
    clause = " AND ".join("(c.text ILIKE %s OR d.title ILIKE %s)" for _ in words)
    with db.tx() as c:
        rows = c.execute(
            f"""WITH latest AS (
        SELECT DISTINCT ON (url,source_type) id,url,title,source_type,retrieved_at FROM documents
        WHERE workspace_id=%s AND source_type=ANY(%s) AND withdrawn_at IS NULL AND deal_id IS NULL AND index_status='ready'
        ORDER BY url,source_type,retrieved_at DESC,id DESC)
        SELECT d.title,d.url,d.source_type,c.page,c.text,c.heading
        FROM latest d JOIN chunks c ON c.document_id=d.id
        WHERE c.evidence_id IS NULL AND {clause}
        ORDER BY (d.source_type='industry_rosstat'),d.retrieved_at DESC,c.chunk_index,c.id LIMIT 40""",
            [SPACE, TYPES if include_tables else ANALYTICS]
            + [f"%{w}%" for w in words for _ in range(2)],
        ).fetchall()
    return [
        dict(
            title=x["title"],
            url=x["url"],
            kind=x["source_type"][9:],
            page=x["page"],
            quote=x["text"],
            forecast=x["heading"] == "Прогноз",
        )
        for x in rows
    ]


def lookup(term):
    db = repo()
    if not db:
        return None
    try:
        return search(db, term)
    finally:
        db.close()


def connect(pack, term):
    db = repo()
    if not db:
        return {"state": "unconfigured"}
    try:
        by_url = {x["url"] for x in pack["cards"]}
        related = []
        for x in search(db, term, include_tables=False):
            if x["url"] not in by_url:
                related.append(x)
                by_url.add(x["url"])
        return dict(
            state="ready", stats=stats(db, term), stored=sync_reports(db, pack), related=related[:5]
        )
    finally:
        db.close()


# Automatic observations are a distinct layer: never treat vendor claims as market statistics.
AUTO_TYPES = {"market": "industry_auto_market", "offer": "industry_auto_offer"}


def topic_id(topic):
    tokens = sorted(set(re.findall(r"[a-zа-яё]+", topic.ru.casefold())))
    return digest(" ".join(tokens).encode())


def save_public(db, topic, items):
    """Only HTML/PDF excerpts. Do not copy model outputs or private project references."""
    count = 0
    for doc in items:
        if doc.get("mode") != "page" or doc["kind"] not in AUTO_TYPES:
            continue
        quotes = sorted(set(doc["quotes"]))
        chunks = [(q, "Публичный источник", None) for q in quotes]
        count += store_document(
            db,
            AUTO_TYPES[doc["kind"]],
            doc["url"],
            doc["title"],
            digest("\n".join(quotes).encode()),
            {"topic_hash": topic_id(topic)},
            chunks,
        )
    return count


def load_public(db, topic):
    """Read the latest snapshot per URL. Evidence older than 90 days must be retrieved again."""
    with db.tx() as c:
        data = c.execute(
            """
            WITH newest AS (
              SELECT DISTINCT ON (url,source_type) id,url,title,source_type,retrieved_at,withdrawn_at
              FROM documents WHERE workspace_id=%s AND source_type=ANY(%s)
                AND metadata->>'topic_hash'=%s AND deal_id IS NULL AND index_status='ready'
              ORDER BY url,source_type,retrieved_at DESC,id DESC
            )
            SELECT d.url,d.title,d.source_type,d.retrieved_at,
                   array_agg(c.text ORDER BY c.chunk_index) AS quotes
            FROM newest d JOIN chunks c ON c.document_id=d.id
            WHERE c.evidence_id IS NULL AND d.withdrawn_at IS NULL
              AND d.retrieved_at>=now()-interval '90 days'
            GROUP BY d.url,d.title,d.source_type,d.retrieved_at
            ORDER BY d.retrieved_at DESC LIMIT 24
            """,
            (SPACE, list(AUTO_TYPES.values()), topic_id(topic)),
        ).fetchall()
    return [
        dict(
            kind=x["source_type"].removeprefix("industry_auto_"),
            url=x["url"],
            title=x["title"],
            quotes=x["quotes"],
            mode="archive",
            date=x["retrieved_at"].date().isoformat(),
        )
        for x in data
    ]
