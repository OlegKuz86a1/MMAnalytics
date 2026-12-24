"""Only synthetic examples. No documents, models or network."""

import json

import pytest

from export import examples, export, validated
from prepare import save, sha


def fake(root):
    (root / "raw").mkdir()
    file = root / "raw" / "1.jpg"
    file.write_bytes(b"synthetic-image")
    doc = {
        "id": "project",
        "group": "one",
        "sha256": "sample",
        "export_allowed": False,
        "split": "train",
    }
    p = {
        "id": "project-001",
        "doc": "project",
        "img_sha": sha(file),
        "image": "raw/1.jpg",
        "text": "😀 пример",
        "duplicate": False,
    }
    span = {
        "start": 3,
        "end": 9,
        "text": "пример",
        "box": [50, 100, 320, 180],
        "label": "бренд",
        "role": "не указана",
        "pair": "",
    }
    db = {
        "docs": [doc],
        "corpus": "abc",
        "slides": [p],
        "labels": ["бренд"],
        "roles": ["не указана"],
    }
    save(root / "drafts.json", db)
    save(root / "manifest.json", [doc])
    e = {**p, "spans": [span], "reviewed": True}
    return db, doc, {"corpus": "abc", "edits": {p["id"]: e}}


def run(root, review, cloud=False):
    save(root / "review.json", review)
    return export(root, root / "review.json", root / "examples", cloud=cloud)


def test_permissions_and_approval(tmp_path):
    _db, doc, review = fake(tmp_path)
    assert run(tmp_path, review)["no_permission"] == 1
    doc["export_allowed"] = True
    save(tmp_path / "manifest.json", [doc])
    assert run(tmp_path, review, True)["no_permission"] == 1
    row = review["edits"]["project-001"]
    row["reviewed"] = False
    assert not run(tmp_path, review)
    assert not (tmp_path / "examples").exists()
    row["reviewed"] = True
    row["image"] = "../../not-used"
    counts = run(tmp_path, review)
    assert counts["train.gliner"] == counts["train.qwen"] == 1
    dest = tmp_path / "examples"
    assert json.loads((dest / "train.gliner.jsonl").read_text())["ner"] == [
        [1, 1, "бренд"]
    ]
    image = json.loads((dest / "train.qwen.jsonl").read_text())["image"]
    assert (dest / image).read_bytes() == b"synthetic-image"


@pytest.mark.parametrize(
    "item",
    [
        {"start": 1},
        {"end": 5},
        {"text": "подмена"},
        {"box": [0, 0, 1, 1002]},
        {"role": "нет роли"},
        {"pair": "a"},
    ],
)
def test_bad_annotation(tmp_path, item):
    db, _, review = fake(tmp_path)
    row = review["edits"]["project-001"]
    row["spans"][0].update(item)
    with pytest.raises(ValueError):
        validated(row, db["slides"][0], db)


def test_negative_and_missing_box(tmp_path):
    _, doc, review = fake(tmp_path)
    doc.update(export_allowed=True, cloud_allowed=True)
    save(tmp_path / "manifest.json", [doc])
    review["edits"]["project-001"]["spans"][0]["box"] = None
    result = run(tmp_path, review, True)
    assert (
        result["train.gliner"] == result["missing_boxes"] == 1
        and not result["train.qwen"]
    )
    assert next(iter(examples("слова без сущностей", [], ["бренд"])))["ner"] == []


def test_window_no_split():
    rows = list(
        examples(
            "раз два три четыре",
            [{"start": 4, "end": 11, "label": "бренд"}],
            ["бренд"],
            window=2,
        )
    )
    assert rows[1]["tokenized_text"] == ["два", "три"]
    assert rows[1]["ner"] == [[0, 1, "бренд"]]


def test_groups_and_holdout(tmp_path):
    db, doc, review = fake(tmp_path)
    doc.update(export_allowed=True, split="regression")
    save(tmp_path / "manifest.json", [doc])
    save(tmp_path / "drafts.json", db)
    assert run(tmp_path, review)["excluded"] == 1
    db["docs"].append({**doc, "id": "second", "split": "train"})
    save(tmp_path / "manifest.json", db["docs"])
    save(tmp_path / "drafts.json", db)
    with pytest.raises(ValueError, match="разные части"):
        run(tmp_path, review)


def test_changed_image(tmp_path):
    _, doc, review = fake(tmp_path)
    doc.update(export_allowed=True)
    save(tmp_path / "manifest.json", [doc])
    (tmp_path / "raw" / "1.jpg").write_bytes(b"changed")
    with pytest.raises(ValueError, match="изображение"):
        run(tmp_path, review)
