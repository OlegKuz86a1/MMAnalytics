from io import BytesIO

import pytest
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT

from osint_agent.pitchdeck.evidence_review import highlights
from osint_agent.pitchdeck.project_export import export
from osint_agent.pitchdeck.reader import passages


def document(name, text):
    return dict(name=name, pages=[dict(number=1, text=text, ocr=False)])


def claim(doc):
    fragment = next(passages(doc))
    return dict(fragment, text=fragment["quote"])


primary = document("Проект.pdf", "Испытания прошли 2 образца.")
extra = document("Риски.pptx", "Возможна задержка поставки.")
comparison = dict(
    kind="plan",
    title="Продажи",
    deck="План 5 млн рублей",
    external="Отчётность 4 млн рублей",
    note="Отклонение от плана само по себе не означает ошибку.",
    slides=[1],
    links=[dict(label="Источник", url="https://example.org/accounting")],
)


def test_current_attachments_only_and_no_unattributed_claims():
    a, b = claim(primary), claim(extra)
    grouped = dict(
        tests=[a],
        near=[a],
        prototype=[a],
        techrisk=[b],
        money=[b],
        cases=[dict(b, public=True)],
        acts=[dict(a, part=2)],
    )
    tech, risk = highlights(grouped, [primary, extra], None)
    assert tech["kind"] == "technology" and tech["note"]
    assert risk["kind"] == "risk" and risk["sources"][0]["file"] == extra["name"]
    assert tech["sources"][0]["quote"] == a["quote"]
    assert highlights(grouped, [primary], None) == [tech]
    for patch in [dict(text="Испытания прошли 200 образцов"), dict(quote="Чужой текст")]:
        assert not highlights({"tests": [dict(a, **patch)]}, [primary], None)


@pytest.mark.parametrize(
    "change",
    [
        dict(kind="match"),
        dict(slides=[2]),
        dict(links=[]),
        dict(slides=[]),
        dict(links=[dict(url="javascript:alert(1)")]),
        dict(links=[dict(url="https://example.org/?token=test")]),
    ],
)
def test_no_comparison_without_both_sources(change):
    assert not highlights({}, [primary], dict(rows=[dict(comparison, **change)]))


def test_external_link_and_plan_label_preserved_in_word():
    result = highlights({}, [primary], dict(rows=[comparison, comparison], checked="2026-12-17"))
    assert len(result) == 1
    row = result[0]
    assert row["kind"] == "comparison"
    assert row["sources"][0]["file"] == primary["name"]
    assert row["sources"][0]["part"] == 1
    assert row["sources"][1]["place"] == "2026-12-17"
    report = dict(
        name=primary["name"],
        version=1,
        date="2026-12-17T00:00:00Z",
        sections=[],
        files=[],
        appendix=[],
    )
    old = Document(BytesIO(export(report)))
    assert not any(comparison["deck"] in p.text for p in old.paragraphs)
    doc = Document(BytesIO(export(dict(report, highlights=result))))
    text = "\n".join(p.text for p in doc.paragraphs)
    assert all(comparison[k] in text for k in ("deck", "external", "note"))
    assert "стр. 1" in text
    assert [r.target_ref for r in doc.part.rels.values() if r.reltype == RT.HYPERLINK] == [
        comparison["links"][0]["url"]
    ]
