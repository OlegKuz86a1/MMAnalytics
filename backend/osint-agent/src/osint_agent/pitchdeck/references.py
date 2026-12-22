"""Public references checked by an analyst. Never send slide contents to a registry."""

import json
from datetime import date
from pathlib import Path

from pydantic import BaseModel, HttpUrl, ValidationError

from osint_agent.connectors.egrul import validate_inn
from osint_agent.pitchdeck.entities import valid_ogrn


class Reference(BaseModel):
    company: str
    inn: str
    url: HttpUrl
    source: str
    checked_on: date


def attach_references(entities: list[dict], path: Path) -> None:
    numbers = [item for item in entities if item.get("kind") == "ogrn"]
    if not numbers:
        return
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        index = {}
    for item in numbers:
        value = item["text"]
        item["checksum_valid"] = valid_ogrn(value)
        if not item["checksum_valid"] or not isinstance(index, dict) or value not in index:
            continue
        try:
            ref = Reference.model_validate(index[value])
        except ValidationError:
            continue
        if ref.url.scheme == "https" and validate_inn(ref.inn):
            item["reference"] = ref.model_dump(mode="json")
