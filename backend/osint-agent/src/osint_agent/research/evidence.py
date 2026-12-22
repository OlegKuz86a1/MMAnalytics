"""Extract traceable leads without automatic legal opinions or fabricated estimates."""

import re
from collections import Counter
from hashlib import sha256
from urllib.parse import parse_qsl, urlsplit

from osint_agent.research.collector import canonical
from osint_agent.research.patents import BASE, publication
from osint_agent.research.signals import market_signals
from osint_agent.research.terms import affinity, stems

SIGNS = {
    "market": r"продаж|объем|объём|парк|производств|спрос|рынк|млрд|млн|installed|installations|sales|billion|million|market size|shipment",
    "competitors": r"manufactur|products?|application|series|model|производ|выпуска|серии|модел|постав|аналог|каталог",
    "technology": r"результат|испытан|огранич|эксперимент|сниж|увелич|test|result|measur|demonstrat|performance|experiment|failure|limit|reduc",
    "demand": r"контракт|заказчик|исполн|поставк|пилот|закупк|contract|deliver|pilot|purchas|order|install",
}
FORECAST = (
    r"прогноз|ожида|к 20\d\d году|forecast|predict|projected|expected|will reach|cagr|outlook"
)
MEASURE = r"\d[\d ,.]*\s*(?:%|млн|млрд|тыс|шт|единиц|руб|million|billion|robots|units|mm|mg|bar|час|мкм|мпа|мг|мм)|(?:usd|\$|₽)\s*\d"
LEVELS = {
    "text": "Текст из поиска",
    "snippet": "Выдержка из выдачи",
    "abstract": "Аннотация",
    "metadata": "Библиография",
}


def clean(s):
    compact = " ".join((s or "").split())
    compact = re.sub(r"[\w.+-]+@[\w.-]+\.\w+", "[контакт скрыт]", compact)
    return re.sub(r"(?<!\d)\+7[ (.-]*\d{3}[ ).-]*\d{3}[ .-]*\d{2}[ .-]*\d{2}(?!\d)", "[контакт скрыт]", compact)


def excerpt(raw, section, topics):
    parts = [
        clean(v).strip("# •*") for v in re.split(r"\n+|(?<=[.!?])\s+(?=[А-ЯA-Z0-9])", raw[:20000])
    ]

    def rank(v):
        return (
            3 * bool(re.search(SIGNS[section], v, re.I))
            + 2 * bool(re.search(MEASURE, v, re.I))
            + 2 * affinity(v, topics)
            + (1 if re.search(r"20[12]\d", v) else 0)
            - (3 if re.search(FORECAST, v, re.I) and section == "market" else 0)
            - 2 * int(v.count("|") > 3)
        )

    return max((v for v in parts if len(v) > 35), key=rank, default="")[:380]


def tables(text):
    """Only labelled substitution tables with actual model numbers on both sides."""
    if not re.search(
        r"аналог|совместим|interchange|cross.?reference|equivalent", text[:1200], re.I
    ):
        return []
    head = []
    result = []
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            head = []
            continue
        row = [clean(v) for v in line.strip().strip("|").split("|")]
        if len(row) < 2 or len(row) > 12:
            continue
        if not head and all(
            len(v) < 30 and not re.search(r"\d{2}", v) and re.search("[а-яa-z]", v, re.I)
            for v in row
        ):
            head = row
        elif len(head) == len(row) and re.search(r"\d", row[0]):
            cells = [
                {"brand": h, "model": v}
                for h, v in zip(head, row)
                if h.lower() not in ("категория", "тип", "category", "размер")
                and len(v) <= 42
                and re.search(r"\d", v)
                and re.search("[а-яa-z]", v, re.I)
            ]
            if len(cells) > 1:
                result.append(cells)
    return result[:12]


def classify(section, text, quote, level):
    if section == "market":
        if re.search(
            "сегмент.*выруч|segment revenue|opens.*plant|capacity|мощност|производитель .*элемент",
            quote,
            re.I,
        ):
            return "Отдельная компания"
        if re.search(FORECAST, quote, re.I):
            return "Прогноз"
        if re.search(MEASURE, quote, re.I):
            return "Показатель для сверки"
        return "Обзор"
    if section == "technology":
        if re.search(r"обзор|review|survey", text[:200], re.I):
            return "Обзор исследований"
        if re.search(r"experiment|испытан|измерен|measured|tested", text, re.I):
            return "Упоминание испытаний"
        return "Метод или ограничение"
    if section == "demand":
        if re.search("закупк|тендер|procurement|tender", text, re.I):
            return "Упоминание закупки"
        if re.search("пилот|pilot", text, re.I):
            return "Упоминание пилота"
        return "Требует проверки"
    if re.search(
        r"аналоги|сравнени|рейтинг|топ.\d|производители |comparison|top \d|таблица подбор",
        text[:190],
        re.I,
    ):
        return "Подборка"
    if re.search(r"дистриб|дилер|distribut|reseller|перепрод", text, re.I):
        return "Возможный поставщик"
    if re.search(
        r"изготавливаем|мы производим|наше производство|we manufactur|our factory|our production",
        text,
        re.I,
    ):
        return "Заявляет о производстве"
    return "Возможный аналог"


def public_url(url):
    url = canonical(url)
    if not url or re.search(r"[\s\\\x00-\x1f]", url):
        return ""
    if any(
        re.search("token|sign|key|auth|secret|credential", k, re.I)
        for k, _ in parse_qsl(urlsplit(url).query)
    ):
        return ""
    return url


def analyze(data, patents, *, exclude=()):
    topics = (stems(data["ru"]), stems(data["en"]))
    events = {e["id"]: e for e in data["attempts"]}
    groups = {s: [] for s in SIGNS}
    comparisons = []
    rejected = Counter()
    families = {}
    seen = set()
    for doc in data["leads"]:
        url = public_url(doc["url"])
        if not url:
            rejected["unsafe_link"] += 1
            continue
        host = urlsplit(url).hostname.removeprefix("www.")
        number = publication(doc)
        if number:
            if number in seen:
                continue
            seen.add(number)
            p = patents.get(number, {"number": number, "status": "unread"})
            if p["status"] == "after_cutoff":
                rejected["after_cutoff"] += 1
                continue
            for match in doc["matches"]:
                if events.get(match.get("request_id"), {}).get("provider") != "rospatent":
                    continue
                entry = match["record"]
                if entry["publication"] == number and entry["publication_date"] <= data["cutoff"]:
                    p = dict(p, registry_url=entry["registry_url"],
                             title=p.get("title") or entry["title"],
                             published=p.get("published") or entry["publication_date"],
                             applicants=p.get("applicants") or entry["applicants"],
                             classes=p.get("classes") or entry["classes"])
            title = clean(p.get("title") or doc["matches"][0]["record"].get("title"))
            similarity = affinity(title, topics)
            if similarity < 0.49 and not p.get("claims"):
                rejected["weak_patent_title"] += 1
                continue
            claims = [
                {
                    **c,
                    "overlap": c.get("full_overlap")
                    if c.get("full_overlap") is not None
                    else round(affinity(c["excerpt"], topics), 3),
                }
                for c in p.get("claims", [])
            ]
            key = p.get("family") or "publication:" + number
            families.setdefault(key, []).append(
                {
                    **p,
                    "title": title,
                    "claims": claims,
                    "url": BASE + number + ("/ru" if number.startswith("RU") else "/en"),
                    "overlap": round(similarity, 3),
                    "relevant": similarity >= 0.66
                    and any(c["overlap"] >= 0.66 for c in claims)
                    and (similarity == 1 or any(c["overlap"] == 1 for c in claims)),
                }
            )
            continue
        for match in doc["matches"]:
            event = events[match["request_id"]]
            section = event["section"]
            if section not in groups:
                continue
            if section == "competitors" and any(
                host == h or host.endswith("." + h) for h in exclude
            ):
                rejected["self"] += 1
                continue
            r = match["record"]
            title = clean(r.get("title"))
            level, raw = next(
                (
                    (level, r[k])
                    for k, level in (
                        ("abstract", "abstract"),
                        ("document_text", "text"),
                        ("passage", "snippet"),
                    )
                    if r.get(k)
                ),
                ("metadata", title),
            )
            overlap = affinity(title + " " + raw[:2200], topics)
            rows = tables(raw) if section == "competitors" and level == "text" else []
            if rows and ("table", repr(rows[0])) not in seen and overlap >= 0.33:
                comparisons.append({"url": url, "host": host, "rows": rows})
                seen.add(("table", repr(rows[0])))
            if (
                overlap < 0.49
                or not title
                or (section == "technology" and affinity(title, topics) < 0.49)
            ):
                rejected["weak_match"] += 1
                continue
            quote = excerpt(raw, section, topics)
            if not quote or not re.search(SIGNS[section], title + " " + raw[:3500], re.I):
                rejected["no_evidence"] += 1
                continue
            label = classify(section, title + " " + raw[:2400], quote, level)
            quality = (
                3 * overlap
                + 2 * (level in ("text", "abstract"))
                + (match["date_status"] == "recent")
                + int(bool(re.search(MEASURE, quote, re.I)))
                - 2 * (label in ("Подборка", "Прогноз", "Отдельная компания"))
                + 2 * int(level == "abstract")
                - int(match["date_status"] == "historical")
            )
            groups[section].append(
                dict(
                    url=url,
                    id=doc["id"],
                    host=host,
                    title=title[:205],
                    language=event["lang"],
                    source=event["provider"],
                    level=LEVELS[level],
                    label=label,
                    excerpt=quote,
                    digest=sha256(raw.encode()).hexdigest(),
                    freshness=match["date_status"],
                    date=(r.get("publication_date") or r.get("published_date") or "")[:10],
                    score=round(quality, 2),
                )
            )
    for section, items in groups.items():
        dedup = set()
        grouped = []
        for i in sorted(items, key=lambda i: (-i["score"], i["url"])):
            keys = {i["url"], i["excerpt"].casefold(), i["title"].casefold()}
            if section == "competitors":
                keys.add(i["host"])
            if keys & dedup:
                rejected["duplicate"] += 1
                continue
            dedup.update(keys)
            grouped.append(i)
        groups[section] = grouped
    groups["patents"] = sorted(
        [
            dict(id=k, publications=v, relevant=any(p["relevant"] for p in v))
            for k, v in families.items()
        ],
        key=lambda f: (not f["relevant"], -max(p["overlap"] for p in f["publications"]), f["id"]),
    )
    summary = {}
    for section, items in groups.items():
        labels = Counter(i.get("label") for i in items)
        if section == "patents":
            summary[section] = (
                f"У {sum(i['relevant'] for i in items)} групп совпали термины в заголовке и пункте формулы. Нужна проверка каждого признака. Права и действие патентов не проверены."
            )
        elif section == "market":
            summary[section] = (
                f"Числовые ориентиры есть в {labels['Показатель для сверки']} материалах. До сверки периода, продукта и единиц нельзя объединять оценки или считать долю компании."
            )
        elif section == "competitors":
            summary[section] = (
                f"В подборке {len(items)} разных сайтов. Таблиц возможных замен — {len(comparisons)}. Для подтверждения конкурента проверьте покупателя, роль и территорию поставок."
            )
        elif section == "technology":
            summary[section] = (
                f"Исследований с аннотацией — {sum(i['level'] == 'Аннотация' for i in items)}. Для оценки готовности продукта нужен протокол самого проекта с условиями и длительностью испытания."
            )
        else:
            summary[section] = (
                f"Материалов с упоминанием закупки — {labels['Упоминание закупки']}. Оплату и повторные заказы по такой выдаче подтвердить нельзя."
            )
    return dict(
        market_signals=market_signals(groups["market"], int(data["cutoff"][:4])),
        summary=summary,
        ru=data["ru"],
        en=data["en"],
        cutoff=data["cutoff"],
        sections=groups,
        comparisons=comparisons,
        leads=len(data["leads"]),
        excluded=dict(rejected),
        budget=data["budget"],
        attempts=[{k: v for k, v in e.items() if k != "coverage"} for e in events.values()],
        claims_read=sum(bool(p.get("claims")) for p in patents.values()),
        partial=True,
    )
