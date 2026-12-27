"""One explicit analyst decision per set of unambiguous answers from one source."""

import re
from collections import defaultdict

from . import form_answers, form_vision


def _annual(field, option, sources):
    """Only direct values with units, year and scenario on both sides. No estimates by a model."""
    from .form_fields import numeric

    if not (
        field.get("year")
        and field.get("scenario") in {"факт", "план"}
        and field.get("scale")
        and field["kind"] == "rub"
        and field["key"] in {"actual", "plan", "net_profit", "gross_profit", "ebitda"}
        and option.get("key") == field["key"]
        and field["year"] == option.get("year")
        and option.get("period_label")
        and option.get("scenario") == field["scenario"]
        and not option.get("model")
        and not option.get("visual")
        and sources[option["file_id"]].get("name", "").lower().endswith((".docx", ".xlsx"))
    ):
        return False
    try:
        return numeric(option.get("raw", ""), "rub") == field["value"]
    except ValueError:
        return False


def groups(state):
    if state["output"] or state.get("ai", {}).get("status") in {"reading", "checking"}:
        return []
    by_source = defaultdict(list)
    files = {f["id"]: f for f in state["files"]}
    annual = defaultdict(list)
    for field in state["fields"]:
        if (
            field["id"] not in state["issues"]
            or field.get("reason")
            or field["action"] != "fill"
            or field.get("required")
            or "previous" in field
            or len(field["options"]) != 1
        ):
            continue
        option = field["options"][0]
        if (
            not option.get("check")
            or not option.get("quote")
            or not option.get("place")
            or option.get("file_id") not in files
            or option["id"] != field["choice"]
            or not field["value"]
            or field["value"] != option["value"]
            or "скана" in option["place"]
            or "[СКРЫТО]" in option["value"]
        ):
            continue
        if _annual(field, option, files):
            annual[option["file_id"]].append(field["id"])
            continue
        if (
            re.search(r"\d|[%₽$€]", option["value"])
            or field["kind"] != "text"
            or field["key"]
            in {
                "project",
                "inn",
                "period",
                "goal",
                "updated",
                "version",
                "staff",
                "actual",
                "plan",
                "funding",
                "revenue",
                "tax",
                "корпоративный статус",
                "текущие инвесторы и требуемые инвестиции",
                "регуляторные ограничения сертификация",
            }
        ):
            continue
        if option.get("model") == "qwen4":
            if option.get("visual") or option.get("policy") not in {
                "forms-2",
                form_answers.VERSION,
            }:
                continue
            # A reference to a separate attachment needs its own review.
            if re.search(
                r"\b(?:приложени[ияею]|приложениях|отдельном файле)\b", option["quote"], re.I
            ):
                continue
            if not form_answers.supported(option["value"], option["quote"]):
                continue
        elif option.get("model") == "Qwen3-VL-4B":
            # Never group inferred chart readings, only verified adjacent cells.
            if not option.get("aligned") or option.get("policy") != form_vision.REV:
                continue
        else:
            continue
        by_source[option["file_id"]].append(field["id"])
    return [dict(file_id=k, fields=v) for k, v in by_source.items() if len(v) > 1] + [
        dict(file_id=k, fields=v, annual=True) for k, v in annual.items() if len(v) > 1
    ]
