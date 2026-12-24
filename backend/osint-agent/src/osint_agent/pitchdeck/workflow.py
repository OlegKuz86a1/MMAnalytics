"""One project per upload. An on-disk intent survives a stopped web process."""
from .documents import load, store

COMPARING = "Повторно сопоставляю продукт, покупателей, географию и способ продаж"


def coverage(summary):
    fields = [f for s in (summary or {}).get("sections", []) for f in s["fields"]]
    return {"answered": sum(bool(f["answers"]) for f in fields), "total": len(fields)}


def request_report(folder, *, after_check=False):
    previous = load(folder / "summary.json", {})
    store(folder / "report-pending.json", {
        "version": previous.get("version", 0) + 1, "after_check": after_check,
    })
    store(folder / "project-error.json", "")


def pending(folder):
    target = load(folder / "report-pending.json", None)
    if not target:
        return False
    if load(folder / "summary.json", {}).get("version", 0) >= target["version"]:
        finish(folder)
        return False
    return target


def finish(folder):
    (folder / "report-pending.json").unlink(missing_ok=True)


def status(record, folder, busy="", verifying=False, summary=None):
    def stage(name, message):
        result = {"stage": name, "message": message}
        if name in ("reading", "checking"):
            from .identity_probe import preview

            if candidate := preview(folder):
                result["candidate"] = candidate
        if name in ("checking", "report"):
            from .checkpoints import status as journal
            step = journal(folder)
            if (
                step and step["state"] == "working"
                and step["version"] > (summary or {}).get("version", 0)
            ):
                result["progress"] = step
                if not busy:
                    result["message"] = step["label"]
        return result

    if record["status"] == "failed":
        return stage("failed", record.get("error_message") or "Документ не удалось прочитать.")
    if record["status"] != "done":
        done, total = record["done_slides"], record["total_slides"]
        label = f"Прочитано {done} из {total}" if total and done < total else "Извлекаю сведения"
        return stage("reading", label if total else "Готовлю документы")
    if busy == COMPARING or (busy or "").startswith("Конкуренты · "):
        return stage("checking", busy)
    check = record.get("verification_state")
    if verifying or check in ("pending", "checking"):
        return stage("checking", "Сверяю реквизиты, отчётность, рынок и конкурентов")
    if (folder / "report-pending.json").exists():
        return stage("report", busy or "Собираю отчёт по проекту")
    error = load(folder / "project-error.json", "")
    if error:
        return stage("failed", error)
    if warning := load(folder / "comparison-error.json", ""):
        return stage("review", warning)
    if check in ("review", "failed", "partial"):
        return stage("review", record.get("verification_message") or "Есть замечания к источникам")
    if summary and summary.get("sample"):
        return stage("done", "Учебный пример. Компания и исходные данные вымышлены.")
    if summary and not check:
        return stage("review", "Отчёт по документам. Внешняя сверка не проводилась.")
    if summary:
        overview = coverage(summary)
        if not overview["answered"]:
            return stage("review", "В документах нет ответов с подтверждённым источником.")
        return stage("done", f"Сведения по {overview['answered']} из {overview['total']} вопросов")
    return stage("idle", "Откройте вкладку «Отчёт», чтобы подготовить резюме.")
