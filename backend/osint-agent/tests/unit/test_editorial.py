"""The application voice belongs to human-readable prose only."""

from osint_agent import editorial
from osint_agent.market.providers.yandex_llm import INTERPRETATION_SYSTEM
from osint_agent.pitchdeck import finance_reader, investment, investment_sections, project_form
from osint_agent.research import memo


def test_editorial_role_boundary():
    for prompt in (
        *[investment.PROMPTS[k] for k in ("write", "retry")],
        *[investment_sections.RULES[k] for k in ("instructions", "edit", "explain")],
        finance_reader.RULES["writer"],
        INTERPRETATION_SYSTEM,
        memo.AUTHOR,
        memo.DEEP_AUTHOR,
    ):
        assert prompt.startswith(editorial.STYLE)
        assert editorial.for_reader(prompt) == prompt
    for prompt in (
        investment.PROMPTS["judge"],
        investment_sections.RULES["audit"],
        investment_sections.RULES["select"],
        finance_reader.RULES["extract"],
        finance_reader.RULES["check"],
        memo.AUDITOR,
    ):
        assert editorial.STYLE not in prompt


def test_role_preserves_template_and_fund_policy(monkeypatch):
    override = {"read": "Сопоставь данные, отрази условия поставки."}
    first = project_form.methodology(override)
    assert first.prompts["read"] == editorial.STYLE + override["read"]
    raw = dict(intro="Название {2}", facts="50,1 млн ₽", flags="Риски")
    assert first.prompts["summary"].format(**raw) == (
        editorial.STYLE + project_form.DEFAULTS["summary"].format(**raw)
    )
    monkeypatch.setattr(editorial, "STYLE", "Другая редакция.\n")
    second = project_form.methodology(override)
    assert first.version != second.version
    for role in ("judge", "verify", "audit", "extract"):
        assert first.prompts[role] == second.prompts[role] == project_form.DEFAULTS[role]


def test_read_old_analysis_only_when_sources_and_controls_still_match(tmp_path):
    from osint_agent.pitchdeck import documents, project

    policy = project_form.methodology()
    docs = [dict(name="Анализ.pdf", sha="abc", pages=[])]
    report = {
        "methodology": policy.before_editor,
        "revision": project._revision(docs, None, policy.before_editor),
    }
    assert project.matches_snapshot(report, docs, None)
    assert not project.matches_snapshot(report, [dict(sha="other")], None)
    assert not project.matches_snapshot(report, docs, {"new": 1})
    assert not project.matches_snapshot(dict(report, methodology="invalid"), docs, None)
    assert project.revision(docs, None) != report["revision"]
    saved = investment_sections.cache_file(tmp_path, docs, archived=True)
    documents.store(saved, {"sections": [{"id": "product"}]})
    assert investment_sections.read(tmp_path, docs, archived=True)["sections"]
    assert investment_sections.read(tmp_path, docs) is None
    old = investment.checked_path(tmp_path, report, docs, archived=True)
    assert old != investment.checked_path(tmp_path, report, docs)
