"""Nine subject-specific decisions with passage ids, critique and immutable sources."""

import re

from . import chapter_research as chapters
from . import depth_facts as facts
from . import depth_peers as dp
from . import discovery as d
from . import publication, review_contracts, team_cards
from .project_form import fingerprint

RULES = dp.RULES
IDS = {"type": "array", "items": d.INT, "maxItems": 3}
ANS = d.fields(number=d.INT, text=d.STRING, refs=IDS)
DRAFT = d.fields(
    finding=d.STRING,
    consequence=d.STRING,
    refs=IDS,
    answers={"type": "array", "items": ANS, "maxItems": 4},
)
DECISION = d.fields(
    accept={"type": "array", "items": d.INT, "maxItems": 5},
    discard={"type": "array", "items": d.INT, "maxItems": 14},
)
MISLEADING = re.compile(
    r"безусловн|гарантир\w+ (?:побед|продаж|доход|успех)|прямой конкурент|доказанн\w* "
    r"превосход|подтвержд[её]нн\w* оплат",
    re.I,
)


def signature(data, memo):
    return fingerprint(
        [
            data.get("version"),
            data.get("revision"),
            (data.get("chapter_research") or {}).get("seal"),
            publication.indexed(memo),
        ]
    )


def controls(ch):
    out = {}
    for i, x in enumerate(ch["checks"], 1):
        if not x.get("missing"):
            out[i] = ["check", i - 1, x["label"], x["text"]]
    for i, x in enumerate(ch["lines"]):
        if not x.get("topic") and not x.get("deck_candidate"):
            out[i + 1 + len(ch["checks"])] = ["line", i, x["title"], x["text"]]
    return out


def context(key, chapter, docs, report, peers, calculated):
    rows = []
    seen = set()

    def add(source, text, refs):
        if not text or not refs or text in seen:
            return
        seen.add(text)
        rows.append(dict(kind=source, text=text[:970], sources=refs))

    special = {
        "team": r"директор|основател|руководит|управлен|совладел|акционе|команда",
        "finance": r"выручк|чистая прибыль|финанс|затрат|прогноз|прибыл|план продаж",
        "deal": r"инвестиц|привлеч|партн[её]р|капитал|транш|дол[ияю]|средства",
        "solution": r"сравн|износ|эффект|контрол|результат|до внедрен|после внедрен",
        "business": r"цена|за тонну|тари[фв]|прода[её]|стоимост|доллар|рубл|\$|₽",
        "market": r"рынок|рынка|рынке|географ|заказчик",
        "traction": r"отгруз|договор|клиент|контракт|внедр|постав",
        "problem": r"проблем|вызов|коррози|отказ|теря|просто[йя]|потер|снижа",
        "product": r"конструкц|устройств|схема|технолог|принцип|компонент|состав",
    }
    if key in calculated:
        a = calculated[key]
        add(a["status"], a["text"], a["sources"])
    if key in {"finance", "deal", "team"}:
        for x in chapter["lines"]:
            if x["title"].startswith(("Кто руководит", "Динамика по", "Состав команды")):
                add("Сверка с реестром и документом", x["text"], x["sources"])
    if key == "finance":
        for y in sorted(
            (report.get("company_check") or {}).get("years", []),
            key=lambda x: str(x["year"]),
            reverse=True,
        )[:3]:
            if y.get("url") and y.get("net_profit") is not None and y.get("revenue") is not None:
                add(
                    "Юрлицо в целом",
                    f"{y['year']} год. Выручка {y['revenue']:.0f} ₽, чистая прибыль "
                    f"{y['net_profit']:.0f} ₽.",
                    [facts.dated.source(y)],
                )
    if key in {"product", "solution", "traction", "problem", "market", "business"}:
        for case in peers["cases"][:4]:
            if key not in {"market", "business"} and case["subject"] != "project":
                continue
            if (
                key == "product"
                and case["subject"] == "project"
                and len(peers["cases"]) > 1
                and case is peers["cases"][0]
            ):
                continue
            add(
                "Сторонняя публикация, авторство требует проверки"
                if case["subject"] == "project"
                else "О другом поставщике",
                " ".join(x["quote"] for x in case["sources"]),
                case["sources"],
            )
    if key in {"business", "deal", "market", "traction", "solution"}:
        for q in (report.get("claim_check") or {}).get("items", []):
            if re.search(special[key], q["claim"], re.I):
                add(
                    "Заявление проекта без независимой сверки",
                    q["claim"],
                    [x for x in q["refs"] if x.get("file")],
                )
    ranked = []
    for doc in docs[:6]:
        for page in doc["pages"][:100]:
            text = d.flatten(page["text"])
            if len(text) < 30:
                continue
            for i in range(0, min(2500, len(text)), 850):
                portion = text[i : i + 950]
                score = 3 * len(set(re.findall(special[key], portion, re.I))) + chapters.terms(
                    key, portion
                )
                if score and len(portion) > 40:
                    ranked.append(
                        (
                            score,
                            portion,
                            dict(
                                file=doc["name"],
                                part=page["number"],
                                place=f"Стр. {page['number']}",
                                quote=portion,
                            ),
                        )
                    )
    for _, text, ref in sorted(ranked, key=lambda x: -x[0])[:6]:
        add("Документ проекта", text, [ref])
    return rows[:14]


def decision_rows(ch, answer, refs, report):
    items = {}
    if not isinstance(answer, dict):
        return items
    main = dict(
        number=0,
        refs=answer.get("refs"),
        text=" ".join(str(answer.get(x) or "").strip() for x in ("finding", "consequence")).strip(),
    )
    answers_raw = answer.get("answers") or []
    if not isinstance(answers_raw, list) or len(answers_raw) > 4:
        return items
    for obj in [main, *answers_raw]:
        if not isinstance(obj, dict):
            continue
        n = obj.get("number")
        if type(n) is not int or n < 0 or n > len(ch["checks"]) or n in items:
            continue
        text = d.flatten(str(obj.get("text") or ""))
        numbers = obj.get("refs")
        if not isinstance(numbers, list) or not 1 <= len(numbers) <= 3:
            continue
        sources = [dp.select(refs, i) for i in numbers]
        if not all(sources):
            continue
        evidence = [dict(quote=x["text"]) for x in sources]
        if (
            not dp.text_ok(text, evidence)
            or MISLEADING.search(text)
            or team_cards.misattributed(text, report.get("team_cards", []))
            or publication.reason("depth", dict(text=text), report.get("recipient") or {})
        ):
            continue
        if n and not answers(ch["id"], n, text, report):
            continue
        if any(s["kind"] == "О другом поставщике" for s in sources) and ch["id"] not in (
            "market",
            "solution",
        ):
            continue
        links = []
        for s in sources:
            for ref in s["sources"]:
                if ref not in links:
                    links.append(ref)
        if not links:
            continue
        title = ch["checks"][n - 1]["label"] if n else RULES["topics"][ch["id"]][0]
        items[n] = dict(title=title, text=text, sources=links, refs=numbers)
    return items


def answers(key, n, text, report):
    if (key, n) == ("deal", 1) and (report.get("recipient") or {}).get("state") != "named":
        return False
    if key == "deal" and n in (3, 4, 7) and not re.search(r"\d", text):
        return False
    if key == "deal" and n == 4 and not re.search(r"капитал|акци|размы|дол[яию] фонда", text, re.I):
        return False
    if (
        key == "team"
        and n in (2, 4, 5)
        and re.search("дол[ияю] рынк|лидер рынк|производственн. мощност", text, re.I)
    ):
        return False
    return not re.match(
        r"^(нет |недостаточно|отсутству|не раскры|не указан|неизвест|данных нет|нужно |запроси)",
        text,
        re.I,
    )


async def study(client, ch, docs, report, peers, calc):
    key = ch["id"]
    task = RULES["topics"][key]
    labels = {i: t["label"] for i, t in enumerate(ch["checks"], 1)}
    old = controls(ch)
    pool = context(key, ch, docs, report, peers, calc)
    if not pool:
        return {}
    payload = dict(
        section=task,
        period=report["field_review"].get("year"),
        criteria=labels,
        evidence={n: [x["kind"], x["text"]] for n, x in enumerate(pool, 1)},
    )
    draft = await dp.ask(client, "section." + key, "study", payload, DRAFT, 1370)
    candidates = decision_rows(ch, draft, pool, report)
    verification = dict(
        payload,
        old={i: x[2:] for i, x in old.items()},
        new={i: [x["title"], x["text"], x["refs"]] for i, x in candidates.items()},
    )
    verdict = await dp.ask(client, "judge." + key, "editor", verification, DECISION, 380)
    decision = review_contracts.editorial(verdict, candidates, old)
    if decision is None:
        return {}
    keep = [dict(candidates[i], number=i) for i in candidates if i in decision.accept]
    remove = [old[n][:2] for n in decision.discard]
    return dict(passed=keep, remove=remove, proposed=len(candidates))


async def investigate(client, docs, data, memo, peers, progress):
    calc = facts.calculations(data)
    from . import review_parallel

    async def examine(job):
        n, ch = job
        progress(f"Проверяем выводы для фонда · {n} из {len(memo['chapters'])} · {ch['title']}")
        return ch["id"], await study(client, ch, docs, data, peers, calc)

    pairs = await review_parallel.ordered(enumerate(memo["chapters"], 1), examine)
    chapters = {key: result for key, result in pairs if result}
    return await abstracts(
        client,
        docs,
        data,
        memo,
        peers,
        progress,
        dict(chapters=chapters, computed=calc, base=signature(data, memo)),
    )


async def abstracts(client, docs, data, memo, peers, progress, result):
    review = {}
    new = {}
    for ch in memo["chapters"]:
        key = ch["id"]
        part = result["chapters"].setdefault(key, dict(passed=[], remove=[], proposed=0))
        if any(x["number"] == 0 for x in part["passed"]):
            continue
        pool = context(key, ch, docs, data, peers, result["computed"])
        if not pool:
            continue
        progress("Уточняем вывод для фонда · " + ch["title"])
        obj = await dp.ask(
            client,
            "brief." + key,
            "note",
            dict(
                task=RULES["topics"][key],
                period=data["field_review"].get("year"),
                evidence={n: [x["kind"], x["text"]] for n, x in enumerate(pool, 1)},
            ),
            d.fields(fact=d.STRING, implication=d.STRING, refs=dict(IDS, maxItems=1)),
            470,
        )
        item = decision_rows(
            ch,
            dict(finding=obj.get("fact"), consequence=obj.get("implication"), refs=obj.get("refs")),
            pool,
            data,
        ).get(0)
        if item:
            new[key] = dict(item, origin=pool[item["refs"][0] - 1]["kind"])
            review[key] = [
                RULES["topics"][key],
                item["text"],
                [[pool[i - 1]["kind"], pool[i - 1]["text"]] for i in item["refs"]],
            ]
    for i in range(0, len(review), 3):
        tests = {k: review[k] for k in list(review)[i : i + 3]}
        passed = await dp.ask(
            client,
            f"review_notes.{i}",
            "review_notes",
            tests,
            d.fields(**dict.fromkeys(tests, {"type": "boolean"})),
            300,
        )
        for k in tests:
            if passed.get(k) is True:
                result["chapters"][k]["passed"].insert(0, dict(new[k], number=0))
    return result


def bind(base, peers, web, extra, orders):
    pages = {x["url"] for batch in (web, extra) for x in batch.get("pages", [])}
    stats = dict(
        pages=len(pages),
        domains=len({d.deep.publisher(url) for url in pages}),
        queries=sum(x.get("requested", 0) for x in (web, extra)),
        answered=sum(x.get("responses", 0) for x in (web, extra)),
        compared=len(peers.get("domains", [])),
        papers=peers.get("papers", 0),
    )
    domains = {x["domain"] for x in orders}
    notices = [x for x in dp.trial_notices(peers, extra, web) if x["domain"] not in domains]
    record = dict(
        base, peers=peers, orders=[*orders, *notices], stats=stats, method=fingerprint(RULES)
    )
    return dict(record, seal=fingerprint(record))


def current(data, memo, record):
    return bool(
        record
        and record.get("base") == signature(data, memo)
        and record.get("seal") == fingerprint({k: v for k, v in record.items() if k != "seal"})
    )


async def prepare(client, rec, docs, data, memo, progress):
    from . import depth_search as search

    web = await d.limited(search.gather, rec, data, progress, seconds=140, default={})
    if web:
        web = await d.limited(search.expand, web, progress, seconds=105, default=web)
    prior = data["chapter_research"].get("peers") or {}
    peers = await d.limited(
        dp.research,
        client,
        docs,
        web,
        prior,
        progress,
        seconds=410,
        default=dict(items=[], cases=[]),
    )
    extra = {}
    if peers["items"]:
        progress("Ищем подтверждения заказов и поставок")
        extra = await d.limited(search.follow, peers["items"], web["topic"], seconds=90, default={})
    orders = await d.limited(
        dp.applications, client, peers, extra, web, progress, seconds=130, default=[]
    )
    base = await investigate(client, docs, data, memo, peers, progress)
    await reconcile(client, docs, data, memo, peers, progress, base)
    record = bind(enrich(base, docs), peers, web, extra, orders)
    record = await interpret(client, data, memo, record, progress)
    from . import trade_claims

    record = await d.limited(
        trade_claims.prepare,
        client,
        docs,
        data,
        record,
        web,
        extra,
        progress,
        seconds=585,
        default=record,
    )
    from . import execution_review

    context = web
    if not web.get("topic"):
        context = dict(topic=search.plan(rec, data)[1])
    offers = [*peers["items"], *(record.get("trade") or {}).get("offers", [])]
    execution = await d.limited(
        execution_review.prepare, client, data, context, progress, offers, seconds=225, default={}
    )
    if execution:
        record = {k: v for k, v in record.items() if k != "seal"}
        record["execution"] = execution
        record["stats"] = dict(record["stats"], execution=execution["stats"])
        record["seal"] = fingerprint(record)
    if (context.get("topic") or {}).get("topic"):
        from copy import deepcopy

        from . import qualification_review

        market = deepcopy(next((ch for ch in memo["chapters"] if ch["id"] == "market"), {}))
        market_evidence(market, data, deepcopy(record))
        review = await d.limited(
            qualification_review.prepare,
            client,
            context["topic"],
            execution or {},
            market["alternatives"],
            peers.get("cases", []),
            progress,
            seconds=360,
            default={},
        )
        if review:
            record = {k: v for k, v in record.items() if k != "seal"}
            record["qualification"] = review
            record["stats"] = dict(record["stats"], qualification=review["stats"])
            record["seal"] = fingerprint(record)
    return record


def replace_check(ch, n, item, status="Частично"):
    if not 1 <= n <= len(ch["checks"]) or not item.get("sources"):
        return
    ch["checks"][n - 1].update(
        text=item["text"], sources=item["sources"], missing=False, status=status
    )


def market_evidence(ch, data, record):
    peers = record["peers"]
    additional = (record.get("trade") or {}).get("offers", [])
    offers = dp.alternatives(data, ch.get("alternatives", []), [*peers["items"], *additional])
    if record.get("trade"):
        for x in offers:
            if x["name"] == x["pairs"]["product"][1].get("place") and re.search(
                r"покрыти[ея]|каталог|продукци|описание|характеристик|^приборы|^оборудование",
                x["name"],
                re.I,
            ):
                x["name"] = x["domain"]
    if execution := record.get("execution"):
        from . import execution_memo

        execution_memo.upgrade(offers, execution["pairs"])
    ch["alternatives"] = offers
    names = {x["domain"]: x for x in offers}
    result = []
    for entry in record["orders"]:
        dom = entry["domain"]
        if dom not in names:
            continue
        dp.vendor_identity(names[dom], entry)
        origin = "публикация поставщика" if entry["supplier"] else "внешняя публикация"
        tag = {"award": "Получен заказ", "trial": "Испытания", "delivered": "Применение"}[
            entry["status"]
        ]
        text = entry["text"]
        if entry["status"] == "award":
            text += " Исполнение заказа требует отдельной проверки."
        if entry["status"] == "trial":
            text += " Испытания не подтверждают серийную поставку."
        result.append(dict(title=f"{tag} · {origin} · {dom}", text=text, sources=entry["sources"]))
    potential = [x for x in offers if x["category"] == "likely"]
    if potential and not any(x["category"] == "direct" for x in offers):
        x = potential[0]
        gaps = ", ".join(dp.commercial.AXES[g].lower() for g in dp.AXES if g not in x["pairs"])
        if (
            record.get("trade")
            and len(potential) > 1
            and all(set(t["pairs"]) == {"product", "buyers"} for t in potential[:2])
        ):
            a, b = potential[:2]
            refs = [t["pairs"]["product"][1] for t in (a, b)]
            for t in (a, b):
                for ref in (t.get("identity"), *t["pairs"]["buyers"]):
                    if ref and ref not in refs:
                        refs.append(ref)
            result.insert(
                0,
                dict(
                    title="Кого сравнить на условиях заказчика",
                    text=(
                        f"{a['name']} и {b['name']} решают ту же задачу для похожих покупателей. "
                        "Чтобы проверить взаимозаменяемость, запросите предложения по одному "
                        "техническому заданию с доставкой в один регион. У каждого поставщика "
                        "запросите акт приёмки аналогичной партии."
                    ),
                    sources=refs,
                ),
            )
        elif gaps:
            refs = []
            if x.get("identity"):
                refs.append(x["identity"])
            for axis in ("product", "buyers"):
                for src in x["pairs"][axis]:
                    if src and src not in refs:
                        refs.append(src)
            result.insert(
                0,
                dict(
                    title="Кого проверить в первую очередь",
                    text=(
                        f"Первый кандидат — {x['name']}. {x['text'].rstrip('.')}. "
                        f"Остаются без подтверждения следующие условия — {gaps}. "
                        "Сопоставьте предложения по одному техническому заданию "
                        "и проверьте приёмку у заказчика."
                    ),
                    sources=refs,
                ),
            )
    return result


UNSAFE = re.compile(
    r"(?<!не )одинаков\w* услов|при сопоставимых услов|отказать в финансирован|отказ от инвестиц|"
    r"не совпадает с фактическ|единственн\w* российск|подтвержд[её]нный покупател|"
    r"договор[её]нности могут не действовать|замена не является срочн|"
    r"отказы не повторялись|каждой версии|необходимо инвестир|решение откладывается",
    re.I,
)


def enrich(record, docs):
    for k, fn in [("solution", facts.paired_sample), ("deal", facts.funding)]:
        if result := fn(docs):
            record["computed"][k] = result
    return record


def check_item(ch, n, text, src):
    from .criterion_review import answers_question

    key = ch["id"]
    if UNSAFE.search(text) or not answers_question(f"{key}.c{n - 1}", text):
        return False
    if key == "team" and n == 1 and "владелец" in text.lower():
        return False
    if key == "problem" and n == 6 and not re.search("срочн|срок|обязател", text, re.I):
        return False
    return bool(src)


def contextualize(ch, record):
    key = ch["id"]
    events = [x for x in record["peers"]["cases"] if x["subject"] == "project"]
    # Show each observation once; a field test is not a payment or a repeat order.
    seen = set()
    for x in events:
        domain = d.deep.publisher(x["sources"][0]["url"])
        if domain in seen:
            continue
        seen.add(domain)
        technical = bool(re.search("испытани|наработк|опытно-промыслов", x["text"], re.I))
        if key != ("product" if technical else "traction"):
            continue
        body = re.split(r"(?<=\.)\s+Поставщик\s*—", x["text"])[0]
        body = re.sub(r";\s+([а-яё])", lambda m: ". " + m[1].upper(), body)
        body = body.replace("По ОПИ", "По данным испытаний")
        if technical:
            limit = "Эти испытания не устанавливают срок службы всей линейки."
        else:
            limit = (
                "Статья описывает применение у заказчика. Она не устанавливает стоимость "
                "заказа и факт оплаты."
            )
        yield dict(
            title=f"Что сообщает публикация на {domain}",
            text=body + " " + limit,
            sources=x["sources"],
        )


def attach(data, memo, record):
    if not current(data, memo, record):
        return False
    # A model citation can share an object with the input memo until JSON serialization.
    # Work on an isolated copy so rendering never changes a sealed research record.
    from copy import deepcopy

    record = deepcopy(record)
    for ch in memo["chapters"]:
        key = ch["id"]
        result = record["chapters"].get(key, {})
        calc = record["computed"].get(key)
        new = []
        protected = (
            "Состав команды",
            "Кто руководит",
            "Что видно на скане",
            "Динамика по",
            "Отгрузки по данным проекта",
        )
        keep_checks = {"team": {1}, "finance": {1, 5}}
        for x in result.get("passed", []):
            n = x["number"]
            text = x["text"]
            if UNSAFE.search(text):
                continue
            if n == 0:
                if not calc and not (
                    key == "team"
                    and any(row["title"].startswith("Кто руководит") for row in ch["lines"])
                ):
                    new.append(dict(title=x["title"], text=text, sources=x["sources"]))
        if calc:
            new.append({t: calc[t] for t in ("title", "text", "sources")})
        if key == "market":
            new.extend(market_evidence(ch, data, record))
        new.extend(contextualize(ch, record))
        if key == "problem":
            costs = next(
                (
                    x
                    for x in result.get("passed", [])
                    if x["number"] == 4 and not UNSAFE.search(x["text"])
                ),
                None,
            )
            if costs and not new:
                new.append(
                    dict(
                        title="Как оценить стоимость отказа",
                        text=costs["text"],
                        sources=costs["sources"],
                    )
                )
        for kind, index in result.get("remove", []):
            if (
                kind != "check"
                or index + 1 in keep_checks.get(key, ())
                or index + 1 in result.get("retain", [])
            ):
                continue
            item = ch["checks"][index]
            # Retain traceable partial results when a model asks for more evidence.
            if (
                (item.get("status") or "").startswith("Частично")
                and item["sources"]
                and re.search(r"\d", item["text"])
                and not UNSAFE.search(item["text"])
                and check_item(ch, index + 1, item["text"], item["sources"])
            ):
                continue
            item.update(
                status="Недостаточно данных",
                missing=True,
                sources=[],
                text=chapters.TOPICS[key]["evidence_needed"][index],
            )
        applied = set()
        for x in result.get("passed", []):
            n = x["number"]
            if n in applied or not n or n in keep_checks.get(key, ()):
                continue
            if key == "product" and n == 3 and any(y.get("url") for y in x["sources"]) and new:
                continue
            if key == "problem" and n == 3 and re.search(r"отгрузк|поставк", x["text"], re.I):
                continue
            if not check_item(ch, n, x["text"], x["sources"]):
                continue
            if key == "problem" and n == 4 and any(row["text"] == x["text"] for row in new):
                x = dict(
                    x,
                    text=(
                        "Для перевода эффекта в деньги нужны частота отказов, стоимость "
                        "ремонта и потери за время простоя."
                    ),
                )
            applied.add(n)
            replace_check(ch, n, x)
        if calc:
            for n, t in calc.get("checks", {}).items():
                replace_check(ch, int(n), dict(text=t, sources=calc["sources"]), calc["status"])
            if key == "business":
                replace_check(
                    ch,
                    2,
                    dict(
                        text=calc["text"].split(". ")[0]
                        + ". Объём партии, дата и условия расчёта требуют сверки.",
                        sources=calc["sources"],
                    ),
                )
        if key == "team":
            for i, item in enumerate(ch["checks"], 1):
                if i in (2, 4) and re.search(
                    r"дол[яиейю]|лидер рынка|вертикально интегрирован", item["text"], re.I
                ):
                    item.update(
                        status="Недостаточно данных",
                        missing=True,
                        sources=[],
                        text=chapters.TOPICS[key]["evidence_needed"][i - 1],
                    )
        if key == "product":
            protocol = next(
                (x for x in ch["lines"] if x["title"].startswith("Что видно на скане")), None
            )
            if protocol:
                replace_check(
                    ch,
                    4,
                    dict(
                        text=(
                            "На скане видны условия испытаний. Для оценки результата нужны "
                            "критерии приёмки и измеренные значения."
                        ),
                        sources=protocol["sources"],
                    ),
                )
        keep = []
        for i, x in enumerate(ch["lines"]):
            if x.get("topic") or x["title"].startswith(protected):
                keep.append(x)
            elif x.get("deck_candidate"):
                if not any(
                    x["deck_candidate"].lower().endswith(v["name"].lower())
                    for v in ch.get("alternatives", [])
                ):
                    keep.append(x)
            elif ["line", i] not in result.get("remove", []) and not UNSAFE.search(x["text"]):
                if new and x["title"] == "Сверка с внешним источником":
                    continue
                if key == "team" and "вертикально интегрирован" in x["text"].lower():
                    continue
                keep.append(x)
        ch["lines"] = [*new, *keep]
        observations(ch, data, record)
        if trade := record.get("trade"):
            from . import trade_claims

            trade_claims.insert(ch, data, trade)
        if execution := record.get("execution"):
            from . import execution_memo

            execution_memo.insert(ch, execution)
        if qualification := record.get("qualification"):
            from . import qualification_review

            qualification_review.insert(ch, qualification)
        if insight := record.get("insights", {}).get(key):
            ch["lines"].append(dict(insight))
            ch["verdict"] = ""
        for x in ch["lines"]:
            publication.clean(x)
    if (record.get("trade") or {}).get("policy") == 2:
        from . import trade_claims

        trade_claims.consistency(memo)
    return True


async def reconcile(client, docs, data, memo, peers, progress, base):
    """Review earlier partial answers against their own sources, not another chapter's excerpts."""
    docmap = {
        (doc["name"], x["number"]): d.flatten(x["text"]) for doc in docs for x in doc["pages"]
    }
    for ch in memo["chapters"]:
        key = ch["id"]
        progress("Сверяем ответы с исходными страницами · " + ch["title"])
        pool = context(key, ch, docs, data, peers, base["computed"])
        if not pool:
            continue
        old = {}
        for i, x in enumerate(ch["checks"], 1):
            if x["missing"]:
                continue
            sources = [
                (s.get("quote") or docmap.get((s.get("file"), s.get("part")), ""))[:850]
                for s in x["sources"][:2]
            ]
            if any(sources):
                old[i] = [x["status"], x["text"], sources]
        payload = dict(
            task=RULES["topics"][key],
            criteria={i: x["label"] for i, x in enumerate(ch["checks"], 1)},
            old=old,
            evidence={n: [x["kind"], x["text"]] for n, x in enumerate(pool, 1)},
        )
        reply = await dp.ask(
            client,
            "answer." + key,
            "reconcile",
            payload,
            d.fields(keep=dict(IDS, maxItems=8), answers=dict(type="array", items=ANS, maxItems=3)),
            770,
        )
        part = base["chapters"].setdefault(key, dict(passed=[], remove=[], proposed=0))
        part["retain"] = [n for n in reply.get("keep", []) if type(n) is int and n in old]
        more = decision_rows(ch, reply, pool, data)
        tests = {
            str(i): [
                x["title"],
                x["text"],
                [[pool[n - 1]["kind"], pool[n - 1]["text"]] for n in x["refs"]],
            ]
            for i, x in more.items()
            if i and check_item(ch, i, x["text"], x["sources"])
        }
        if not tests:
            continue
        verdict = await dp.ask(
            client,
            "accept." + key,
            "accept_additions",
            tests,
            d.fields(**dict.fromkeys(tests, {"type": "boolean"})),
            230,
        )
        for i in tests:
            if verdict.get(i) is True:
                part["passed"].append(dict(more[int(i)], number=int(i)))
    return base


def observations(ch, data, record):
    """Use verified primary structures in place of unsupported model inferences."""
    key = ch["id"]

    def partial(n, text, refs):
        replace_check(ch, n, dict(text=text, sources=refs))

    def unknown(n):
        if len(ch["checks"]) >= n:
            ch["checks"][n - 1].update(
                status="Недостаточно данных",
                missing=True,
                sources=[],
                text=chapters.TOPICS[key]["evidence_needed"][n - 1],
            )

    computed = record["computed"]
    when = (data.get("field_review") or {}).get("year")
    if key == "business" and when:
        for i in (1, 5, 6):
            if len(ch["checks"]) >= i:
                row = ch["checks"][i - 1]
                if not row.get("missing") and all(s.get("file") for s in row["sources"]):
                    row["status"] = f"Частично · заявление команды за {when} год"
    if key == "product" and len(ch["checks"]) >= 6:
        row = ch["checks"][5]
        if "зависимость от ограниченного числа" in row["text"]:
            row["text"] = (
                row["text"].split("Это создаёт зависимость")[0].strip()
                + " Стоит уточнить число квалифицированных подрядчиков."
            )
    if key == "market":
        for x in ch["lines"]:
            if x.get("topic") == "exit" and re.search(
                "мотив покупателя|запатентован", x["text"], re.I
            ):
                x["text"] = x["text"].partition(". ")[0].rstrip(".") + (
                    ". Чтобы проверить этот сценарий, выясните, какие права на "
                    "технологию можно передать вместе с долей. Интерес к продукту сам по "
                    "себе не подтверждает интерес к покупке компании."
                )
    if key == "team":
        check = data.get("company_check") or {}
        inn = (check.get("profile") or {}).get("inn")
        for line in ch["lines"]:
            if line["title"] == "Кто руководит компанией":
                line["title"] = "Руководитель проекта и руководитель юрлица"
                line["sources"] = [dict(src) for src in line["sources"]]
                for src in line["sources"]:
                    if src.get("url") and src["url"] == check.get("registry"):
                        src["quote"] = " ".join(
                            x["role"] + " — " + x["name"]
                            for x in (data.get("officers") or {}).get(inn, [])
                        )[:360]
                line["text"] += " Презентация и реестр могут описывать разные организации группы."
    if key == "team":
        roles = [
            x
            for x in data.get("team_cards", [])
            if re.search(r"коммерч|продаж|производств|техническ", x["role"], re.I)
        ]
        if len(roles) >= 2:
            text = ". ".join(x["name"] + " — " + x["role"].lower() for x in roles[:4])
            partial(
                3,
                text
                + (
                    ". Эти роли относятся к дате презентации. Личные результаты по "
                    "контрактам и выпуску требуют сверки."
                ),
                [x["source"] for x in roles[:4]],
            )
    if key == "traction" and data.get("chart_totals") and len(ch["checks"]) >= 3:
        row = ch["checks"][2]
        if "зафиксированы как факт" in row["text"]:
            row["text"] = (
                "Объём отгрузок указан в презентации. Договоры и акты приёмки нужно "
                "запросить у команды."
            )
    if key == "problem":
        for other in (data.get("claim_check") or {}).get("items", []):
            refs = [x for x in other.get("refs", []) if x.get("file")]
            if refs and re.search("потенциальные заказчики", other.get("claim", ""), re.I):
                partial(1, other["claim"], refs)
                break
    if key == "market" and ch.get("alternatives"):
        if re.search("единственн|монопол", ch["verdict"], re.I):
            ch["verdict"] = ""
        if "market" in computed:
            ref = computed["market"]["sources"]
            if len(ch["checks"]) >= 5 and ch["checks"][4]["missing"]:
                partial(
                    5,
                    "Для проверки динамики нужен фактический размер рынка за последний год "
                    "прогноза в тех же границах.",
                    ref,
                )
        if len(ch["checks"]) >= 7:
            x = ch["alternatives"][0]
            lhs, rhs = x["pairs"]["product"]
            partial(
                7,
                f"Вариант для сопоставления — {x['name']}. {x['text'].rstrip('.')}. Для "
                "оценки замены нужны спецификации двух предложений.",
                [lhs, rhs],
            )
    if key == "product":
        study = next(
            (x for x in ch["lines"] if x["title"].startswith("Что сообщает публикация")), None
        )
        if study:
            ch["gap"] = (
                "Полный протокол, условия эксплуатации и результаты по каждой версии изделия."
            )
            if len(ch["checks"]) >= 3 and ch["checks"][2]["missing"]:
                partial(
                    3,
                    study["text"].split(". По данным испытаний")[0].rstrip(".") + ".",
                    study["sources"],
                )
    if key == "solution":
        if test := computed.get("solution"):
            partial(
                2,
                test["text"].split(". ")[0]
                + ". Это сравнение групп внутри опыта, а не сопоставление предложений поставщиков.",
                test["sources"],
            )
        if price := computed.get("business"):
            partial(
                6,
                "Разница в цене покупки даёт лишь часть затрат. Отдельно нужны стоимость "
                "внедрения и потери при переходе.",
                price["sources"],
            )
    if key == "finance":
        if re.search("ценово[её] преимущество", ch["verdict"], re.I):
            ch["verdict"] = ""
        if "market" in computed and "finance" in computed:
            partial(
                3,
                "План продаж указан в тоннах. Выручка юрлица приведена в рублях. Для сверки "
                "нужны отгрузки за тот же год по тому же продукту.",
                computed["market"]["sources"] + computed["finance"]["sources"],
            )
    if key == "traction":
        for x in data.get("chart_totals") or []:
            if x["label"].lower() not in ("отгрузки", "поставки"):
                continue
            ref = x["source"]
            if "«" in ref["quote"] and "»" in ref["quote"]:
                partial(1, ref["quote"].rstrip(".") + ". Источник — материалы команды.", [ref])
            if "–" in x["period"]:
                partial(
                    5,
                    f"За {x['period']} годы указан общий объём. Чтобы отличить повторные "
                    "заказы от поставок по одному договору, нужны номера и даты заказов.",
                    [ref],
                )
            break
    if key == "deal" and "deal" in computed:
        if (data.get("recipient") or {}).get("state") != "named":
            unknown(1)
        if ch["checks"] and ch["checks"][-1].get("missing"):
            partial(
                8,
                "Если оплачивать сразу все направления, задержка одного из них свяжет "
                "капитал фонда. Для каждого этапа стоит задать лимит расходов и условие "
                "продолжения.",
                computed["deal"]["sources"],
            )
    for row in ch["checks"]:
        if row.get("missing"):
            continue
        row["text"] = re.sub(r";\s+([а-яё])", lambda m: ". " + m[1].upper(), row["text"])


async def interpret(client, data, memo, record, progress):
    from copy import deepcopy

    copy = deepcopy(memo)
    if not attach(data, copy, record):
        raise ValueError("unbound source set")
    candidates = {}
    tests = {}
    for ch in copy["chapters"]:
        key = ch["id"]
        rows = [
            x
            for x in ch["lines"] + ch["checks"]
            if x.get("sources") and not x.get("missing") and not x.get("topic")
        ]
        if not rows:
            continue
        progress("Проверяем значение для сделки · " + ch["title"])
        payload = dict(
            section=RULES["topics"][key], observations={i: r["text"] for i, r in enumerate(rows, 1)}
        )
        out = await dp.ask(
            client,
            "scenario." + key,
            "interpret",
            payload,
            d.fields(text=d.STRING, refs=dict(IDS, maxItems=2)),
            355,
        )
        text = out.get("text")
        if (
            not isinstance(text, str)
            or not text.startswith(("Проверьте ", "Сравните ", "Запросите ", "Уточните "))
            or len(text) > 350
            or not text.endswith(".")
        ):
            continue
        if (
            MISLEADING.search(text)
            or UNSAFE.search(text)
            or re.search(
                r"\d|[а-яё][a-z]|[a-z][а-яё]|[\[\]<>]|[;:]|(?:https?://)|[\u3400-\u9fff]", text
            )
        ):
            continue
        refs = out.get("refs")
        if not isinstance(refs, list) or not 1 <= len(refs) <= 2:
            continue
        matched = [dp.select(rows, i) for i in refs]
        if not all(matched):
            continue
        given = [dict(quote=r["text"]) for r in matched]
        if not dp.text_ok(text, given):
            continue
        sources = []
        for row in matched:
            for src in row["sources"]:
                if src not in sources:
                    sources.append(src)
        tests[key] = [ch["title"], text, [r["text"] for r in matched]]
        candidates[key] = dict(title="Проверка перед решением", text=text, sources=sources)
    insights = {}
    for i in range(0, len(tests), 3):
        group = {k: tests[k] for k in list(tests)[i : i + 3]}
        passed = await dp.ask(
            client,
            f"scenarios.{i}",
            "validate_interpret",
            group,
            d.fields(**dict.fromkeys(group, {"type": "boolean"})),
            240,
        )
        insights.update({k: candidates[k] for k in group if passed.get(k) is True})
    record = dict(record, insights=insights)
    record.pop("seal")
    return dict(record, seal=fingerprint(record))
