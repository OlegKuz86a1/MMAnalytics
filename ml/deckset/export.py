"""Build a new local snapshot. No upload. Never use document paths from browser edits."""

import argparse
import json
import os
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path

from prepare import read, sha

TOKEN = re.compile(r"\w+(?:[-_]\w+)*|[^\w\s]")


def validated(record, page, db):
    if record["id"] != page["id"] or record["img_sha"] != page["img_sha"]:
        raise ValueError("Неверная версия слайда")
    text = record["text"]
    if not isinstance(text, str) or not isinstance(record["spans"], list):
        raise TypeError("Неверный формат разметки")
    # HTML textarea offsets count UTF-16 code units; Python slices count code points.
    offsets = {0: 0}
    units = 0
    for i, c in enumerate(text, 1):
        units += 2 if ord(c) > 0xFFFF else 1
        offsets[units] = i
    result = []
    for s in sorted(record["spans"], key=lambda s: s["start"]):
        if any(type(s[k]) is not int or s[k] not in offsets for k in ("start", "end")):
            raise ValueError("Ошибочные границы текста")
        a, b = offsets[s["start"]], offsets[s["end"]]
        if (
            a >= b
            or result
            and result[-1]["end"] > a
            or text[a:b] != s["text"]
            or not text[a:b].strip()
            or text[a:b].strip() != text[a:b]
        ):
            raise ValueError("Пересечение или неверное выделение")
        if (
            s["label"] not in db["labels"]
            or s["role"] not in db["roles"]
            or not re.fullmatch(r"[0-9]{0,3}", s["pair"])
        ):
            raise ValueError("Неизвестный тип, роль или номер связи")
        box = s["box"]
        if box is not None and (
            not isinstance(box, list)
            or len(box) != 4
            or any(type(x) is not int or not 0 <= x <= 1000 for x in box)
            or box[0] >= box[2]
            or box[1] >= box[3]
        ):
            raise ValueError("Рамка выходит за границы или имеет нулевой размер")
        result.append(
            {
                "text": text[a:b],
                "label": s["label"],
                "role": s["role"],
                "pair": s["pair"],
                "box": box,
                "start": a,
                "end": b,
            }
        )
    return result


def examples(text, spans, labels, window=160, max_width=12):
    tokens = list(TOKEN.finditer(text))
    starts = {m.start(): i for i, m in enumerate(tokens)}
    ends = {m.end(): i for i, m in enumerate(tokens)}
    ner = []
    for s in spans:
        if s["start"] not in starts or s["end"] not in ends:
            raise ValueError("Выделение захватывает часть слова")
        a, b = starts[s["start"]], ends[s["end"]]
        if b - a + 1 > min(window, max_width):
            raise ValueError(
                "Слишком длинное выделение для текущего ограничения GLiNER"
            )
        ner.append((a, b, s["label"]))
    at = 0
    while at < len(tokens):
        stop = min(at + window, len(tokens))
        for a, b, _ in ner:
            if a < stop <= b:
                stop = a
                break
        yield {
            "tokenized_text": [m[0] for m in tokens[at:stop]],
            "ner": [[a - at, b - at, label] for a, b, label in ner if at <= a < stop],
            "ner_labels": labels,
        }
        at = stop


def visual(image, spans, labels):
    prompt = (
        "<image>\nНайди на слайде видимые надписи следующих типов. "
        + ", ".join(labels)
        + ". Сохрани написание. Не додумывай юридическое название по бренду. "
        "Верни массив JSON с полями text, label, bbox_2d [слева, сверху, справа, снизу] "
        "в шкале 0–1000. Если надписей нет, верни []."
    )
    answer = [
        {"text": s["text"], "label": s["label"], "bbox_2d": s["box"]} for s in spans
    ]
    return {
        "image": image,
        "conversations": [
            {"from": "human", "value": prompt},
            {"from": "gpt", "value": json.dumps(answer, ensure_ascii=False)},
        ],
    }


def norm(text):
    return " ".join(text.casefold().split())


def export(root, review, dest, cloud=False):
    db = read(root / "drafts.json")
    correction = read(review)
    edits = correction["edits"]
    if correction["corpus"] != db["corpus"] or not set(edits).issubset(
        {p["id"] for p in db["slides"]}
    ):
        raise ValueError("Правки относятся к другой подборке")
    original = {d["id"]: d for d in db["docs"]}
    docs = {d["id"]: d for d in read(root / "manifest.json")}
    if docs.keys() != original.keys():
        raise ValueError("Состав изменился")
    groups = {}
    for k, d in docs.items():
        split = d["split"]
        group = norm(d["group"])
        if d["sha256"] != original[k]["sha256"] or split != original[k]["split"]:
            raise ValueError("Изменилась версия выборки. Пересоберите черновик.")
        if (
            not group
            or split not in ("train", "validation", "regression")
            or groups.setdefault(group, split) != split
        ):
            raise ValueError("Одна компания попала в разные части выборки")
    texts = defaultdict(set)
    images = defaultdict(set)
    for p in db["slides"]:
        split = docs[p["doc"]]["split"]
        images[p["img_sha"]].add(split)
        texts[norm(p["text"])].add(split)
        if p["id"] in edits and edits[p["id"]].get("reviewed") is True:
            texts[norm(edits[p["id"]]["text"])].add(split)
    rows = defaultdict(list)
    copies = {}
    counts = Counter()
    unique = set()
    for p in db["slides"]:
        e = edits.get(p["id"])
        if not e or e.get("reviewed") is not True:
            continue
        d = docs[p["doc"]]
        split = d["split"]
        if split == "regression" or p["duplicate"] or len(images[p["img_sha"]]) > 1:
            counts["excluded"] += 1
            continue
        if (
            d.get("export_allowed") is not True
            or cloud
            and d.get("cloud_allowed") is not True
        ):
            counts["no_permission"] += 1
            continue
        try:
            spans = validated(e, p, db)
            source = (root / p["image"]).resolve()
            if (
                not source.is_relative_to((root / "raw").resolve())
                or sha(source) != p["img_sha"]
            ):
                raise ValueError("Изменилось изображение")
            text = norm(e["text"])
            if text and len(texts[text]) == 1 and text not in unique:
                rows[split + ".gliner"].extend(examples(e["text"], spans, db["labels"]))
                unique.add(text)
            else:
                counts["skipped_text"] += 1
            if all(s["box"] is not None for s in spans):
                name = "images/" + p["id"] + ".jpg"
                rows[split + ".qwen"].append(visual(name, spans, db["labels"]))
                copies[name] = source
            else:
                counts["missing_boxes"] += 1
            counts["accepted"] += 1
        except (ValueError, TypeError, KeyError) as err:
            raise ValueError(f"{p['id']} · {err}") from err
    if not rows:
        return counts
    dest.mkdir(mode=0o700, parents=False, exist_ok=False)
    if copies:
        (dest / "images").mkdir(mode=0o700)
    for name, src in copies.items():
        shutil.copyfile(src, dest / name)
    for key, items in rows.items():
        with (dest / (key + ".jsonl")).open("x", encoding="utf-8") as f:
            for item in items:
                print(json.dumps(item, ensure_ascii=False), file=f)
        counts[key] = len(items)
    return counts


if __name__ == "__main__":
    os.umask(0o077)
    ap = argparse.ArgumentParser()
    ap.add_argument("root", type=Path)
    ap.add_argument("review", type=Path)
    ap.add_argument("dest", type=Path)
    ap.add_argument(
        "--cloud",
        action="store_true",
        help="Дополнительно проверить разрешение для облака. Только локальные файлы.",
    )
    a = ap.parse_args()
    result = export(a.root, a.review, a.dest, a.cloud)
    print(dict(result))
    if not result["accepted"]:
        print("Нет проверенных и разрешённых слайдов для выгрузки.")
