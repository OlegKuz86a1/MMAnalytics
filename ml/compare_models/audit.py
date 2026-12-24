"""Private, local cross-checks. The file contains counts and evidence IDs only."""

from __future__ import annotations

import re
from collections import Counter

from natasha import Doc, NewsEmbedding, NewsNERTagger, Segmenter
from osint_agent.privacy.classification import Classifier

from .packs import DATA, OUTPUT, load_packets, read, write
from .privacy import WORD, normalize
from .score import sources


def audit():
    version, packets = load_packets()
    docs = read(DATA / "drafts.json")["docs"]
    reference = read(OUTPUT / "local" / (version + ".json"))
    ner = NewsNERTagger(NewsEmbedding())
    segmenter = Segmenter()
    classifier = Classifier()
    flags = []
    counts = Counter()
    for i, packet in packets.items():
        name = docs[int(i) - 1]
        local_numbers = set(reference[i]["inn_by_card"].values())
        rows = sources(packet)
        for k, txt in rows.items():
            counts[k[0]] += 1
            if any(
                span.field_class.is_identity or span.field_class.is_forbidden_external
                for span in classifier.classify(txt).spans
            ):
                flags.append([i, k, "правила защиты MMA"])
            if (
                any(n in txt for n in local_numbers)
                or name["files"][0] in txt
                or re.search(
                    r"@|(?:^|\W)(?:\+7|8)[ (.-]*\d{3}[ .)-]*\d{3}[ .-]*\d{2}[ .-]*\d{2}\b",
                    txt,
                )
            ):
                flags.append([i, k, "контакт"])
        clean = re.sub(r"\b[XTDRP]\d+\b", " ", "\n".join(rows.values()))
        doc = Doc(clean)
        doc.segment(segmenter)
        doc.tag_ner(ner)
        if any(s.type == "PER" for s in doc.spans):
            flags.append([i, "*", "возможное имя"])
        # Flag additional personal-name patterns even when the second NER misses them.
        words = set(WORD.findall(normalize(clean).lower()))
        if any(
            t.endswith(("ович", "овна", "евна", "евич", "ских", "цких")) for t in words
        ):
            flags.append([i, "*", "возможное отчество или фамилия"])
    explicit = sum(bool(v["explicit"]) for v in reference.values())
    active = sum(v["active"] for v in reference.values())
    if active != 20 or explicit != 2:
        raise ValueError("Разметка контрольных организаций изменилась")
    write(
        OUTPUT / "audit.json",
        {
            "version": version,
            "flags": flags,
            "sources": dict(counts),
            "active": active,
            "explicit": explicit,
        },
    )
    if flags:
        raise ValueError("Остались замечания. См. закрытый файл audit.json")
    return counts
