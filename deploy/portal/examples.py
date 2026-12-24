"""Create three fictional, fully local projects with their own source documents."""
import io
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from docx import Document

from osint_agent.pitchdeck import documents, project
from osint_agent.pitchdeck.models import DeckAnalysis, Slide
from osint_agent.pitchdeck.project_form import methodology
from osint_agent.pitchdeck.repository import PitchDeckRepository

TOPICS = [
    ("product", "Продукт и задача покупателя", 10),
    ("market", "Доступный рынок", 10),
    ("competition", "Конкуренты и замена продукта", 10),
    ("technology", "Технология и защита", 10),
    ("traction", "Покупатели и продажи", 20),
    ("business", "Экономика поставки", 15),
    ("team", "Команда и ответственность", 10),
    ("round", "Деньги и план развития", 10),
    ("liquidity", "Выход инвестора", 5),
]
NOTICE = "Учебный пример. Компания, покупатели, суммы и результаты испытаний вымышлены."


def build(repo, case):
    doc = Document()
    name = case["name"] + " (учебный проект).docx"
    doc.add_heading(case["name"], 0)
    doc.add_paragraph(NOTICE)
    slides, chapters, factors, fields = [], [], [], []

    def refs(*indices):
        return [dict(file=name, part=n, place=f"Раздел {n}") for n in indices]

    def card(text, n, **kwargs):
        return dict(text=text, sources=refs(n), **kwargs)

    for n, ((key, title, weight), row) in enumerate(zip(TOPICS, case["rows"], strict=True), 1):
        score, fact, reading, question = row
        heading = f"{n}. {title}"
        doc.add_heading(heading, 1)
        doc.add_paragraph(fact)
        slides.append(Slide(number=n, text=f"{heading}\n{fact}"))
        fields.append(dict(id=key, question=title, note="", answers=[
            dict(**refs(n)[0], quote=fact, text=fact)
        ]))
        chapters.append(dict(
            id=key, title=title, score=score,
            lines=[card(fact, n, title="Данные проекта"), card(reading, n, title="Вывод аналитика")],
            checks=[], gap="", verdict="", question=question,
        ))
        factors.append(dict(title=title, score=score, weight=weight, why=reading, sources=refs(n)))
    raw = io.BytesIO()
    doc.save(raw)
    aid = repo.create(name, ".docx", raw.getvalue())
    repo.set_progress(aid, len(slides), len(slides))
    repo.set_done(aid, DeckAnalysis(filename=name, slide_count=len(slides), slides=slides,
                                    model="Учебный пример", input_mode="text"))
    docs = documents.documents(repo, repo.get(aid))
    total = round(sum(f["score"] * f["weight"] for f in factors) / 100, 2)
    risks = [card(text, n, title=title, action=action, level=level)
             for n, title, text, action, level in case["risks"]]
    memo = dict(
        review=NOTICE, companies=[], accounts=[], automatic=True,
        lead=dict(text=case["lead"], sources=refs(1, 5, 6, 8)),
        metrics=[dict(label=k, value=v, reference=ref, context=why, sources=refs(n))
                 for n, k, v, ref, why in case["metrics"]],
        strengths=[card(case["rows"][n-1][2], n, title=TOPICS[n-1][1]) for n in case["strong"]],
        weaknesses=[card(r["text"], n[0], title=r["title"]) for r, n in zip(risks, case["risks"])],
        method="Каждый раздел получает до 10 баллов. Итог равен сумме баллов с учётом веса каждого раздела.",
        chapters=chapters, total=total, factors=factors, demand=None, business=case["rows"][5][0],
        business_basis=case["rows"][5][2], outcome=case["outcome"], decision=case["decision"],
        risks=risks, gates=[dict(title=r["title"], status="Открыто", text=r["action"],
                                sources=r["sources"]) for r in risks],
        questions=[card(case["rows"][n-1][3], n) for n in (5, 6, 8)],
    )
    report = dict(sample=True, version=1, name=name, date=datetime.now(timezone.utc).isoformat(),
                  methodology=methodology().version, revision=project.revision(docs, None),
                  files=documents.manifest(docs), page_images=[], source_notes=[],
                  sections=[dict(title="Материалы проекта", fields=fields)],
                  investment=dict(title=case["name"], memo=memo))
    for filename in ["summary.json", "summary-v1.json"]:
        documents.store(repo.folder(aid) / filename, report)


def seed(root):
    # A user can delete any example. Never recreate it on a worker restart.
    if (root / "pitchdeck.db").exists():
        return
    staging = root.with_name("initial")
    if staging.exists():
        shutil.rmtree(staging)
    repo = PitchDeckRepository(staging)
    for case in json.loads(Path(__file__).with_name("examples.json").read_text()):
        build(repo, case)
    staging.replace(root)
