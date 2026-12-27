"""Independent comparisons need both the project material and an external source."""

from ..editorial import for_reader
from . import review_parallel
from . import underwriting as u
from .discovery import fields


async def compare(client, studies, data, rows):
    from . import chapter_research as ch

    pools = {}
    for key in studies["chapters"]:
        pool = ch.sources(key, data, rows, studies["search"])
        from . import report_schedule

        if report_schedule.stable() and "comparison" in ch.approved(
            key, pool, studies["chapters"][key]
        ):
            continue
        primary = [i for i, x in pool.items() if x["kind"] == "deck"][:3]
        other = [i for i, x in pool.items() if x["kind"] != "deck"]
        other.sort(key=lambda i: pool[i]["status"] != "publication")
        if primary and other:
            pools[key] = {i: pool[i] for i in [*primary, *other[:5]]}

    async def batch(start):
        group = list(pools)[start : start + 3]
        tasks = {
            k: dict(
                question=ch.TOPICS[k]["compare"],
                sources={i: ch.quote(r) for i, r in pools[k].items()},
            )
            for k in group
        }
        prompt = for_reader(ch.RULES["benchmark"]) + "\n" + u.pack(tasks)
        draft = await u.safe(
            u.query, client, prompt, fields(**dict.fromkeys(group, ch.ENTRY)), 1200
        )
        if not isinstance(draft, dict):
            return
        tests = {}
        for k in group:
            line = ch.validate(draft.get(k), pools[k])
            if not line or len(line["refs"]) != 2:
                continue
            pair = [pools[k][i] for i in line["refs"]]
            if sum(x["kind"] == "deck" for x in pair) != 1:
                continue
            tests[k] = dict(
                question=tasks[k]["question"],
                text=line["text"],
                sources=[ch.quote(x) for x in pair],
            )
        verdicts = {}
        if tests:
            verdicts = await u.safe(
                u.query,
                client,
                ch.RULES["contrast_check"] + "\n" + u.pack(tests),
                fields(**dict.fromkeys(tests, {"type": "boolean"})),
                200,
            )
        for k in tests:
            pool = ch.sources(k, data, rows, studies["search"])
            studies["chapters"][k]["contrast"] = dict(
                ids=list(pool),
                draft={"comparison": draft[k]},
                accepted={"comparison": isinstance(verdicts, dict) and verdicts.get(k) is True},
            )

    await review_parallel.independent(range(0, len(pools), 3), batch)


async def conclusions(client, studies, data, rows):
    """Keep authoring separate from approval and never ask the writer for its own score."""
    from . import chapter_research as ch

    tasks = {}
    for k, item in studies["chapters"].items():
        section = data["underwriting"]["sections"].get(k)
        if not section:
            continue
        pool = ch.sources(k, data, rows, studies["search"])
        direct = {(x.get("file"), x.get("part")) for x in section["sources"] if x.get("part")}
        ids = [
            i
            for i, r in pool.items()
            if r["kind"] == "deck"
            and any((s.get("file"), s.get("part")) in direct for s in r["sources"])
        ][:1]
        if not ids:
            continue
        second = next((i for i, r in pool.items() if i not in ids and r["kind"] == "deck"), None)
        if second:
            ids.append(second)
        tasks[k] = dict(
            question=ch.TOPICS[k]["task"], excerpts={i: pool[i]["text"][:1450] for i in ids}
        )

    async def batch(start):
        group = {k: tasks[k] for k in list(tasks)[start : start + 3]}
        out = await u.safe(
            u.query,
            client,
            for_reader(ch.RULES["investor"]) + "\n" + u.pack(group),
            fields(**dict.fromkeys(group, ch.STRING)),
            960,
        )
        if not isinstance(out, dict):
            return
        drafts = {}
        for k, t in group.items():
            text = out.get(k)
            if not isinstance(text, str) or not text:
                continue
            pool = ch.sources(k, data, rows, studies["search"])
            draft = ch.validate(dict(text=text, refs=list(t["excerpts"])), pool)
            if draft:
                drafts[k] = dict(t, text=text)
        if not drafts:
            return
        verdict = await u.safe(
            u.query,
            client,
            ch.RULES["edit_check"] + "\n" + u.pack(drafts),
            fields(**dict.fromkeys(drafts, {"type": "boolean"})),
            200,
        )
        for k, x in drafts.items():
            pool = ch.sources(k, data, rows, studies["search"])
            text = x["text"]
            studies["chapters"][k]["conclusion"] = dict(
                ids=list(pool),
                draft={"position": dict(text=text, refs=list(x["excerpts"]))},
                accepted={"position": isinstance(verdict, dict) and verdict.get(k) is True},
            )

    await review_parallel.independent(range(0, len(tasks), 3), batch)


async def context(client, studies, data, rows):
    """Retry a missed comparison as a methodological question, never a project validation."""
    from . import chapter_research as ch

    tasks = {}
    pools = {}
    for k, out in studies["chapters"].items():
        pool = ch.sources(k, data, rows, studies["search"])
        if "comparison" in ch.approved(k, pool, out):
            continue
        selected = next((i for i, x in pool.items() if x["kind"] == "deck"), None)
        refs = {
            i: x["text"]
            for i, x in pool.items()
            if x["kind"] == "web" and x["status"] == "publication"
        }
        if selected and refs:
            tasks[k] = dict(
                question=ch.TOPICS[k]["compare"],
                deck=pool[selected]["text"][:1100],
                publications=refs,
            )
            pools[k] = (selected, pool)

    async def batch(start):
        group = {k: tasks[k] for k in list(tasks)[start : start + 3]}
        schema = fields(**{k: fields(source=ch.INT, text=ch.STRING) for k in group})
        draft = await u.safe(
            u.query, client, for_reader(ch.RULES["peer"]) + "\n" + u.pack(group), schema, 840
        )
        if not isinstance(draft, dict):
            return
        tests = {}
        for k, t in group.items():
            raw = draft.get(k)
            if not isinstance(raw, dict):
                continue
            idx = raw.get("source")
            if type(idx) is not int or idx not in t["publications"]:
                continue
            selected, pool = pools[k]
            line = ch.validate(dict(text=raw.get("text"), refs=[selected, idx]), pool)
            if line:
                tests[k] = dict(
                    question=t["question"],
                    deck=t["deck"],
                    article=t["publications"][idx],
                    text=line["text"],
                )
        if not tests:
            return
        verdict = await u.safe(
            u.query,
            client,
            ch.RULES["peer_check"] + "\n" + u.pack(tests),
            fields(**dict.fromkeys(tests, {"type": "boolean"})),
            220,
        )
        for k, t in tests.items():
            selected, pool = pools[k]
            studies["chapters"][k]["context"] = dict(
                ids=list(pool),
                draft={"comparison": dict(text=t["text"], refs=[selected, draft[k]["source"]])},
                accepted={"comparison": isinstance(verdict, dict) and verdict.get(k) is True},
            )

    await review_parallel.independent(range(0, len(tasks), 3), batch)
