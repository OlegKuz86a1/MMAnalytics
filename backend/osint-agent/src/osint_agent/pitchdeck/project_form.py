"""Versioned methodology. Only local trusted configuration can override the default policy."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from string import Formatter

from ..editorial import writers
from .documents import load

MISSING = "Недостаточно информации."
ROOT = Path(__file__).with_name("methodology")
FORM_CONFIG = json.loads((ROOT / "form.json").read_text())
FORM = FORM_CONFIG["sections"]
PRIORITY = FORM_CONFIG["retry"]
PUBLIC = set(FORM_CONFIG["external"])
QUESTIONS = {key: q for section in FORM.values() for key, q in section.items()}
GROUPS = json.loads((ROOT / "groups.json").read_text())
DEFAULTS = json.loads((ROOT / "prompts.json").read_text())
REQUIRED_PROMPTS = (
    "focus",
    "title",
    "literal",
    "gaps",
    "read",
    "judge",
    "brief",
    "chat",
    "brief_review",
    "retry",
    "audit",
    *GROUPS,
)
FORMATS = {
    "extract": {"text", "note"},
    "verify": {"text", "fact"},
    "summary": {"intro", "facts", "flags"},
}


def fingerprint(data):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True)
class Method:
    prompts: dict[str, str]
    version: str
    before_editor: str = ""


def profile_path():
    return Path(
        os.getenv(
            "MMA_DOCUMENT_PROMPTS",
            os.path.join(os.getenv("PITCHDECK_DATA_DIR", "data/pitchdeck"), "methodology.json"),
        )
    )


def methodology(overrides=None):
    if overrides is None:
        overrides = load(profile_path(), {})
    if not isinstance(overrides, dict) or not overrides.keys() <= DEFAULTS.keys():
        raise ValueError("Неизвестный раздел методологии.")
    prompts = DEFAULTS | overrides
    if not (set(REQUIRED_PROMPTS) | FORMATS.keys()) <= prompts.keys():
        raise ValueError("Не хватает промптов.")
    keys = [key for group in GROUPS.values() for key in group]
    if set(keys) != QUESTIONS.keys() - PUBLIC or len(keys) != len(set(keys)):
        raise ValueError("Вопросы формы и группы методологии не согласованы.")
    brief = set(FORM_CONFIG["brief"])
    if (
        not FORM_CONFIG["criteria"].keys() <= QUESTIONS.keys()
        or not FORM_CONFIG["literal"].keys() <= set(keys)
        or not FORM_CONFIG["report_fallback"].keys() <= set(keys) - FORM_CONFIG["literal"].keys()
        or not set(FORM_CONFIG["report_fallback"].values()) <= brief
        or not FORM_CONFIG["brief_criteria"].keys() <= brief
        or not FORM_CONFIG["brief_fallback"].keys() <= brief
        or any(k not in keys for group in FORM_CONFIG["brief_fallback"].values() for k in group)
        or len(QUESTIONS) != sum(map(len, FORM.values()))
    ):
        raise ValueError("Неверные коды полей в форме.")
    if not set(PRIORITY) <= set(keys):
        raise ValueError("Неверные коды повторной проверки.")
    for key, text in prompts.items():
        if not isinstance(text, str) or not 10 <= len(text.strip()) <= 6000:
            raise ValueError(f"{key} — от 10 до 6 000 знаков.")
        if key in FORMATS:
            slots = set()
            for _, name, spec, conversion in Formatter().parse(text):
                if name is not None:
                    if spec or conversion:
                        raise ValueError("Недопустимый формат поля.")
                    slots.add(name)
            if slots != FORMATS[key]:
                raise ValueError("Проверьте поля шаблона " + key)
    before_editor = fingerprint([prompts, GROUPS, FORM_CONFIG])
    prompts = writers(prompts, "read", "summary")
    return Method(prompts, fingerprint([prompts, GROUPS, FORM_CONFIG]), before_editor)
