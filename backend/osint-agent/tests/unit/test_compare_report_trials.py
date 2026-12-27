import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest

from scripts import compare_report_trials as comparison


def folder(path, contents):
    path.mkdir()
    with closing(sqlite3.connect(path / "pitchdeck.db")) as db, db:
        db.execute("CREATE TABLE analyses(id,created_at)")
        for n, pdf in enumerate(contents):
            key = str(uuid4())
            (path / key).mkdir()
            (path / key / "deck.pdf").write_bytes(pdf)
            db.execute("INSERT INTO analyses VALUES (?,?)", (key, n))
    return path


def test_identical_contents_required(tmp_path):
    a = folder(tmp_path / "a", [b"a", b"b"])
    b = folder(tmp_path / "b", [b"b", b"a"])
    assert comparison.cases(a).keys() == comparison.cases(b).keys()
    assert not list(comparison.compare_runs(a, b, partial=True))
    with pytest.raises(ValueError, match="Different"):
        list(comparison.compare_runs(a, folder(tmp_path / "c", [b"c"])))
    with pytest.raises(ValueError, match="Ambiguous"):
        comparison.cases(folder(tmp_path / "d", [b"a", b"a"]))


def test_equal_totals_do_not_mask_losses(monkeypatch):
    monkeypatch.setattr(comparison.bench, "gates", lambda pair: {})
    old = dict(answered={("team", "roles")}, fields={"a"}, registry_id="123")
    new = dict(answered={("team", "plan")}, fields={"b"}, registry_id="456")
    delta = comparison.difference(({}, old), ({}, new), 12)
    assert not delta["coverage"]["same_identity"]
    assert delta["lost"] == [("team", "roles")] and delta["gained"] == [("team", "plan")]
    assert delta["lost_fields"] == ["a"] and delta["gained_fields"] == ["b"]
    assert "123" not in str(delta) and "456" not in str(delta)


def test_purchases_compared_by_record_and_not_disclosed():
    before = ["contract-1", "contract-1", "contract-2"]
    after = ["contract-2", "contract-3"]
    result = comparison.overlap(before, after)
    assert result == dict(before=2, after=2, common=1, same=False)
    assert comparison.overlap(before, list(reversed(before)))["same"] is True
    assert comparison.overlap(before, [])["same"] is False
    assert comparison.overlap([], [])["same"] is None
    assert comparison.overlap(None, after)["same"] is None
    assert comparison.overlap([None], after)["same"] is None


def test_same_number_of_facts_is_not_retention():
    from scripts.check_fact_continuity import delta

    fact = dict(item=dict(text="Уникальная цитата", status="ok", sources=[1]), bindings=["old"])
    before = dict.fromkeys("abcde", fact)
    after = dict(a=fact, b=dict(fact, bindings=["new"]),
                 c=dict(fact, item=dict(fact["item"], text="Новая цитата")), f=fact, g=fact)
    report = delta(({}, before, before), ({}, dict(after, d={}), after))
    assert report["verified"] == dict(identical=1, changed_evidence=1, changed_answer=1,
                                      missing=1, other_answer=1)
    assert report["new_verified"] == 2
    assert "цитата" not in str(report)
