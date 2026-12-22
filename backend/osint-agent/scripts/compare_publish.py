"""Publish paired review snapshots. No inference and no changes to existing projects."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from osint_agent.pitchdeck import claim_check, project, project_export
from osint_agent.pitchdeck import documents as d
from osint_agent.pitchdeck import verification as v
from osint_agent.pitchdeck.ingest import read_deck
from osint_agent.pitchdeck.repository import DeckAnalysis, PitchDeckRepository

LABELS = {"qwen4": "Qwen4", "gpt-6.3-astra": "Astra 6.3"}


def read(path):
    return json.loads(path.read_text())


def rename(obj, name):
    if isinstance(obj, dict):
        return {k: rename(value, name) for k, value in obj.items()}
    if isinstance(obj, list):
        return [rename(value, name) for value in obj]
    return name if obj == "deck.pdf" else obj


def bind(row, pool, name):
    out = dict(row)
    sources = []
    for i in out.pop("refs"):
        ref = pool[str(i)].copy()
        if ref.get("part"):
            ref["file"] = name
        elif not project.link(ref.get("url")):
            raise ValueError("Invalid source")
        sources.append(ref)
    if not sources:
        raise ValueError("Missing evidence")
    out["sources"] = sources
    return out


def assemble(root, pdf):
    review = read(root / "review.json")
    shared = read(root / "shared.json")
    pool = read(root / "pool.json")
    sha = hashlib.sha256(pdf.read_bytes()).hexdigest()
    if sha != shared["doc"]["sha"] or sha != shared["visuals"]["sha"] or review["sha"] != sha:
        raise ValueError("Source file changed")
    material = {k: [value["place"], value["quote"]] for k, value in pool.items()}
    digest = hashlib.sha256(json.dumps(material, ensure_ascii=False).encode()).hexdigest()
    if digest != review["sources_sha"]:
        raise ValueError("Evidence changed")
    out = root / "publish"
    out.mkdir(mode=0o700, exist_ok=True)
    metrics = []
    bundle = {}
    for model, label in LABELS.items():
        title = review["title"] + " — " + label
        name = title + ".pdf"
        arm = root / model
        assessment = read(arm / "assessment.json")
        stats = read(arm / "read_stats.json")
        report = rename(read(arm / "draft.json"), name)
        if (
            stats["sha"] != sha
            or assessment["sources_sha"] != digest
            or assessment["model"] != model
        ):
            raise ValueError("Experiment mismatch")
        if report["methodology"] != project.methodology().version:
            raise ValueError("Form changed")
        result = rename(read(arm / "result.json")["result"], name)
        if [x["text"] for x in result["slides"]] != [p["text"] for p in shared["doc"]["pages"]]:
            raise ValueError("Slide mismatch")
        for slide in result["slides"]:
            slide["has_image"] = True
        result = DeckAnalysis.model_validate(result).model_dump(mode="json")
        registry = read(root / "experiment" / "registry.json")
        registry["digest"] = v.digest(result)
        registry["alerts"] = [registry["binding"]]
        fields = {f["id"]: f for s in report["sections"] for f in s["fields"]}
        answered = sum(bool(f["answers"]) for f in fields.values())
        metrics.append(
            [
                label,
                f"{answered} из {len(fields)}",
                f"{stats['seconds']:.0f} с",
                f"{assessment['seconds']:.0f} с",
                len(assessment["claims"]),
            ]
        )
        for item in review["additions"]:
            source = pool[str(item["ref"])]
            fields[item["field"]]["answers"].append(
                dict(source, public=True, text=item.get("text", source["quote"]))
            )
        audit = review[model]
        if (
            audit["assessment_sha"]
            != hashlib.sha256((arm / "assessment.json").read_bytes()).hexdigest()
        ):
            raise ValueError("Review does not match model output")
        for key, note in audit.get("notes", {}).items():
            fields[key]["note"] = note
        visuals = [
            dict(
                part=int(n),
                panels=page.get("panels", []),
                tables=page["tables"],
                sources=[dict(file=name, place=f"Открыть слайд {n}", part=int(n))],
            )
            for n, page in sorted(shared["visuals"]["pages"].items(), key=lambda x: int(x[0]))
        ]
        comparison = dict(
            model=model,
            label=label,
            title=title,
            metrics=metrics,
            method=review["method"],
            note=review["note"],
            visuals=visuals,
            sources_sha=digest,
            sha=sha,
            audit=[bind(row, pool, name) for row in audit["audit"] + review["audit"]],
        )
        for key in ["memo", "rivals"]:
            comparison[key] = [bind(row, pool, name) for row in assessment[key]]
            for index, remark in audit.get(key, {}).items():
                row = comparison[key][int(index)]
                row["review"] = remark["text"]
                if "category" in remark:
                    row["original_category"] = row["category"]
                    row["category"] = remark["category"]
        items = []
        for i, row in enumerate(assessment["claims"]):
            extra = audit.get("claims", {}).get(str(i), {})
            status = extra.get("status", row["status"])
            items.append(
                dict(
                    status=status,
                    label=claim_check.LABELS[status],
                    claim=row["claim"],
                    reason=extra.get("reason", row["explanation"]),
                    original=row,
                    question=extra.get("notice", ""),
                    refs=bind(row, pool, name)["sources"],
                )
            )
        report.update(
            comparison=comparison,
            date=datetime.now(timezone.utc).isoformat(),
            claim_check=dict(
                items=items,
                labels=claim_check.LABELS,
                pages=len({s["url"] for s in pool.values() if s.get("url")}),
                note="Оценки после сверки. Изменения статусов отмечены рядом с выводами.",
            ),
            source_notes=review["source_notes"],
            page_images=[p["number"] for p in result["slides"]],
            revision=project.revision([shared["doc"]], registry),
        )
        bundle[model] = dict(report=report, verification=registry, result=result)
    for model, item in bundle.items():
        (root / (model + ".docx")).write_bytes(project_export.export(item["report"]))
        d.store(out / (model + ".json"), item)
    (out / "deck.pdf").write_bytes(pdf.read_bytes())
    print(metrics)


def install(root, storage):
    data = {model: read(root / (model + ".json")) for model in LABELS}
    pdf = root / "deck.pdf"
    content = pdf.read_bytes()
    slides = read_deck(pdf)
    sha = hashlib.sha256(content).hexdigest()
    for model, item in data.items():
        report = item["report"]
        comparison = report["comparison"]
        result = DeckAnalysis.model_validate(item["result"])
        if (
            comparison["model"] != model
            or sha != comparison["sha"]
            or report["files"][0]["sha"] != sha
            or report["methodology"] != project.methodology().version
            or report["revision"] != project.revision(report["files"], item["verification"])
            or v.digest(result.model_dump(mode="json")) != item["verification"]["digest"]
            or result.slide_count != len(slides)
            or not all(s.image_png for s in slides)
        ):
            raise ValueError("Invalid snapshot")
        project_export.export(report)
    repo = PitchDeckRepository(Path(storage))
    journal = root / "published.json"
    ids = d.load(journal, {})
    for model, item in data.items():
        if model not in ids:
            ids[model] = repo.create(item["report"]["name"], ".pdf", content)
            d.store(journal, ids)
    for model, item in data.items():
        aid = ids[model]
        folder = repo.folder(aid)
        if (folder / "summary.json").exists():
            if read(folder / "summary.json")["comparison"]["sha"] != sha:
                raise ValueError("Existing report changed")
            continue
        peer = next(k for k in LABELS if k != model)
        report = item["report"]
        report["comparison"].update(peerId=ids[peer], peerLabel=LABELS[peer])
        repo.set_progress(aid, 0, len(slides))
        for slide in slides:
            repo.slide_path(aid, slide.number).write_bytes(slide.image_png)
        v.write_bound(folder, item["verification"])
        repo.set_done(aid, DeckAnalysis.model_validate(item["result"]))
        repo.job(aid, "partial", "Сравнение моделей. Сверьте заявителя и платные внедрения.")
        project.save_report(folder, report)
    return ids
