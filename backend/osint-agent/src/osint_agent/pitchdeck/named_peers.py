"""A deck suggests candidates locally. Reuse names from public vendor pages only."""

import re

from . import discovery as d


def public_token(item, token):
    # Search for a literal, non-numeric mark. A presentation cannot introduce a query term.
    title = item.get("title") or item.get("place") or ""
    url = d.source_url(item.get("url") or "")
    if not url or d.BAD.search(title):
        return ""
    label = d.deep.publisher(url).split(".")[0]
    if label.casefold() in {token.casefold() + x for x in ("", "group", "inc", "tech", "global")}:
        return label[: len(token)]
    context = " ".join(
        (
            title,
            url.split("?")[0],
            (item.get("document_text") or "")[:17000],
            " ".join(item.get("quotes") or []),
            item.get("quote") or "",
        )
    )
    match = re.search(r"(?<!\w)" + re.escape(token) + r"(?!\w)", context, re.I)
    if match:
        return match[0]
    return ""


def anchors(labels, public, profile):
    result = {}
    for row in labels[:12]:
        for token in reversed(
            re.findall(r"(?<![\w-])[A-ZА-ЯЁ][A-Za-zА-Яа-яЁё]{4,29}(?![\w-])", row["name"])
        ):
            if d.BAD.search(token) or d.competitors.PRIVATE.search(token):
                continue
            for src in public:
                name = public_token(src, token)
                if name and not d.self_match(profile, src["url"], name):
                    result[row["name"]] = dict(mark=name, url=src["url"])
                    break
            if row["name"] in result:
                break
    return result


def survey(labels, marks, sites):
    output = []
    for row in labels:
        hit = marks.get(row["name"])
        refs = []
        if hit:
            for domain, quotes in sites.items():
                ref = next((x for x in quotes if public_token(x, hit["mark"])), None)
                if ref:
                    refs.append(dict(domain=domain, source=ref))
        output.append(dict(candidate=row, matched=refs[:3], searched=bool(hit)))
    return output


async def describe(client, named, sites, profile):
    """Check a vendor's own offering independently of its substitutability."""
    from . import peer_review as peers
    from . import underwriting as u

    offers = {}
    refs = {}
    for i, row in enumerate(named):
        key = str(i)
        words = re.findall(r"[A-Za-zА-Яа-яЁё]{5,}", row["candidate"]["name"])
        candidates = [
            ref
            for hit in row["matched"]
            if peers.supplier_url(hit["source"], profile)
            for ref in sites.get(hit["domain"], [])
            if (
                ref == hit["source"]
                or any(
                    re.search(r"(?<!\w)" + re.escape(w) + r"(?!\w)", ref["quote"], re.I)
                    for w in words
                )
            )
            and peers.supplier_url(ref, profile)
        ][:4]
        if not candidates:
            continue
        refs[key] = candidates
        offers[key] = dict(
            subject=row["candidate"]["name"],
            category=profile.get("ru", ""),
            passages={
                n: dict(website=d.deep.publisher(x["url"]), title=x.get("place"), quote=x["quote"])
                for n, x in enumerate(candidates, 1)
            },
        )
    if not offers:
        return
    form = peers.fields(source=peers.INT, text=peers.STRING)
    draft = await peers.ask(
        client,
        "named.descriptions",
        "offer",
        offers,
        peers.fields(**dict.fromkeys(offers, form)),
        1250,
    )
    tests = {}
    sources = {}
    for key in offers:
        obj = (draft or {}).get(key)
        if not isinstance(obj, dict):
            continue
        n = obj.get("source")
        if type(n) is not int or not 1 <= n <= len(refs[key]):
            continue
        ref = refs[key][n - 1]
        text = obj.get("text")
        if (
            not isinstance(text, str)
            or not 24 <= len(text) <= 265
            or d.BAD.search(text)
            or re.search(r"[0-9<>\[\]{}]|https?://", text, re.I)
            or not re.search("[а-яё]{4}", text)
            or not u.validates_names(text, ref["quote"])
            or any(
                w.casefold() not in ref["quote"].casefold()
                for w in re.findall("[A-Za-z]{3,}", text)
            )
        ):
            continue
        sources[key] = ref
        tests[key] = dict(subject=offers[key]["subject"], claim=text, quote=ref["quote"])
    if not tests:
        return
    gate = await peers.ask(
        client,
        "named.verified",
        "offer_check",
        tests,
        peers.fields(**dict.fromkeys(tests, {"type": "boolean"})),
        280,
    )
    for key, case in tests.items():
        if (gate or {}).get(key) is True:
            named[int(key)]["offering"] = dict(text=case["claim"], source=sources[key])
