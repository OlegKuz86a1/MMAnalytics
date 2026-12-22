from pathlib import Path

import pytest

from scripts.astra_visuals import describe, tables
from scripts.compare_publish import bind
from scripts.compare_read import freeze


def test_table_headers_preserve_competitor_attribution():
    class Page:
        def extract_tables(self):
            return [
                [[None, "A", "B"], ["Цена", "250", "380"]],
                [["", "A", None], ["Цена", "15", "10"]],
            ]

    assert describe({"tables": tables(Page())}) == "Цена — A = 250; B = 380"


def test_reject_unrelated_visuals(tmp_path: Path):
    file = tmp_path / "file.pdf"
    file.write_bytes(b"placeholder")
    with pytest.raises(ValueError, match="Slide image mismatch"):
        freeze(file, {"sha": "mismatch"}, [], tmp_path / "out.json")


def test_review_links_belong_to_each_report():
    pool = {"4": {"part": 4, "quote": "original", "place": "Слайд 4"}}
    for model in ["A", "B"]:
        assert bind({"refs": [4]}, pool, model)["sources"][0]["file"] == model
    assert "file" not in pool["4"]
    with pytest.raises(ValueError):
        bind({"refs": [4]}, {"4": {"url": "javascript:test"}}, "A")
    with pytest.raises(ValueError):
        bind({"refs": []}, pool, "A")
