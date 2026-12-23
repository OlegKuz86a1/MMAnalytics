"""Private verification contracts. The writer cannot select a status or invent an URL."""

from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

EvidenceId = Annotated[int, Field(gt=0)]
Nonempty = Annotated[str, Field(min_length=1)]
Criterion = Literal["yes", "partial", "reject"]
CRITERIA = TypeAdapter(dict[str, Criterion])


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)


class Draft(Strict):
    text: Nonempty
    refs: list[EvidenceId] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def distinct(self):
        if len(set(self.refs)) != len(self.refs):
            raise ValueError("Duplicate evidence")
        return self


class Verdict(Strict):
    result: Literal["supported", "conflict", "unclear"]


class ReasonedVerdict(Verdict):
    reason: Nonempty


class Comparison(Strict):
    conflicts: list[EvidenceId] = Field(max_length=20)
    duplicates: list[EvidenceId] = Field(max_length=20)


class FinalCheck(Strict):
    conflicts: list[EvidenceId] = Field(max_length=16)
    overclaims: list[EvidenceId] = Field(max_length=16)


class EditorialDecision(Strict):
    # Zero is the chapter conclusion. Numbered questions and old rows start at one.
    accept: list[Annotated[int, Field(ge=0)]] = Field(max_length=5)
    discard: list[EvidenceId] = Field(max_length=14)


def editorial(value, candidates, old):
    try:
        decision = EditorialDecision.model_validate(value)
    except ValidationError:
        return None
    for indices, pool in ((decision.accept, candidates), (decision.discard, old)):
        if len(set(indices)) != len(indices) or any(n not in pool for n in indices):
            return None
    return decision


class Claim(Strict):
    team_claim: Nonempty
    source_ids: list[EvidenceId] = Field(min_length=1)
    verified_fact: Nonempty | None = None
    status: Literal["supported", "needs_check", "refuted", "insufficient_data"]

    @model_validator(mode="after")
    def separate_facts(self):
        if (self.status == "supported") != (self.verified_fact is not None):
            raise ValueError("Inconsistent verification status")
        return self


def registry_source(source):
    raw = source.get("url") or ""
    if not isinstance(source.get("quote"), str) or not source["quote"].strip():
        return False
    try:
        url = urlsplit(raw)
    except (TypeError, ValueError):
        return False
    if url.scheme != "https":
        return False
    if url.netloc == "bo.nalog.gov.ru":
        return bool(url.path.strip("/"))
    from .entities import valid_ogrn

    return (
        url.netloc == "checko.ru"
        and url.path.startswith("/company/")
        and valid_ogrn(url.path.removeprefix("/company/"))
    )


def claim_records(rows):
    """Only deterministic registry matches can supply a verified fact. Keep conflicts distinct."""
    result = []
    for row in rows:
        if row["kind"] != "claim" or not row["text"].strip():
            continue
        refs = row["sources"]
        if not any(s.get("file") and s.get("part") for s in refs):
            continue
        source = next((s for s in refs if registry_source(s)), None)
        status = {"partial": "needs_check", "conflict": "refuted"}.get(
            row["status"], "insufficient_data"
        )
        fact = None
        if row["status"] == "confirmed":
            # "confirmed" is set by claim_check.structured, never by free-text model output.
            if source:
                status, fact = "supported", source["quote"]
            else:
                status = "needs_check"
        result.append(
            Claim(
                team_claim=row["text"], verified_fact=fact, status=status, source_ids=[row["id"]]
            ).model_dump()
        )
    return result


def verdict(value, *, reason=False):
    try:
        cls = ReasonedVerdict if reason else Verdict
        return cls.model_validate(value).result
    except ValidationError:
        return "unavailable"


def criteria(value, group):
    try:
        votes = CRITERIA.validate_python(value, strict=True)
    except ValidationError:
        return {}
    return votes if votes.keys() == group.keys() else {}


def references(value, pool):
    try:
        row = Draft.model_validate(value)
    except ValidationError:
        return None
    return row if all(n in pool for n in row.refs) else None


def positions(cls, value, size):
    try:
        groups = cls.model_validate(value).model_dump()
    except ValidationError:
        return None
    if any(
        len(indices) != len(set(indices)) or any(n > size for n in indices)
        for indices in groups.values()
    ):
        return None
    return groups


class Quote(Strict):
    code: Nonempty
    source: EvidenceId
    quote: Nonempty


class Located(Strict):
    items: list[Quote] = Field(max_length=10)


def located(value):
    try:
        Located.model_validate(value)
        return True
    except ValidationError:
        return False


class Logic(Strict):
    result: Literal["ok", "absence", "consequence", "attribution"]
    fragment: str


class Scope(Logic):
    absence: str
    proof: str


class Pick(Strict):
    deck: EvidenceId
    other: int
    risk: str
    query: str


class Match(Strict):
    project: Nonempty
    publication: Nonempty
    text: Nonempty


def validated_batch(stage, value, keys):
    schema = {
        "critic": Pick,
        "writer": Draft,
        "compare": Match,
        "verifier": ReasonedVerdict,
        "logic": Logic,
        "scope": Scope,
    }[stage]
    if not isinstance(value, dict) or set(value) != set(keys):
        return False
    try:
        for item in value.values():
            schema.model_validate(item)
    except ValidationError:
        return False
    return True
