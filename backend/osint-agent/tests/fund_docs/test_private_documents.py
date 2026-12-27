from types import SimpleNamespace

from osint_agent.api import deals
from osint_agent.fund_docs import calc_bridge


def test_private_workspace_is_explicit(monkeypatch, tmp_path):
    monkeypatch.delenv("MMA_DOCUMENTS_D1_ROOT", raising=False)
    monkeypatch.delenv("MMA_DOCUMENTS_PRIVATE_ROOT", raising=False)
    monkeypatch.setattr(deals.pitchdeck, "get_repository", lambda: SimpleNamespace(root=tmp_path))
    assert not deals.documents_enabled()
    for path in [tmp_path.parent, ".", tmp_path / "missing"]:
        monkeypatch.setenv("MMA_DOCUMENTS_PRIVATE_ROOT", str(path))
        assert not deals.documents_enabled()
    monkeypatch.setenv("MMA_DOCUMENTS_PRIVATE_ROOT", str(tmp_path))
    assert deals.documents_enabled()


def test_calc_container_is_isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("MMA_CALC_ENGINE", "docker")
    args = calc_bridge.command(tmp_path / "input.xlsx")
    assert {"--network=none", "--read-only", "--cap-drop=ALL", "--pull=never"} <= set(args)
    mounts = [arg for arg in args if arg.startswith("type=bind")]
    assert len(mounts) == 2 and all(m.endswith(",readonly") for m in mounts)


def test_large_source_is_bounded_and_needs_review():
    from io import BytesIO

    from openpyxl import Workbook

    from osint_agent.fund_docs import form_fields as ff

    book = Workbook()
    for i in range(10):
        book.create_sheet(f"Sheet_{i}")
    for sheet in book:
        sheet.append(["Ставка налога на прибыль", "%", 0.1, 0.2])
        sheet["C1"].number_format = sheet["D1"].number_format = "0%"
        sheet["A201"] = "Цель модели"
        sheet["B201"] = "Beyond window"
    book.worksheets[0]["A2"] = 'Проект "Чужой"'
    book.worksheets[1].sheet_state = "hidden"
    raw = BytesIO()
    book.save(raw)
    file = dict(id="file", name="data.xlsx", data=raw.getvalue())
    record = ff.collect(file, "Проект")
    opts = ff.candidates(
        dict(key="tax", kind="percent", source="any"), [file], {"file": record}, "Проект"
    )
    assert len(opts) == 18
    assert {float(o["value"]) for o in opts} == {10, 20}
    assert all(o["check"] for o in opts)
    assert len(record["items"]) == 18 and len(record["warnings"]) == 2
