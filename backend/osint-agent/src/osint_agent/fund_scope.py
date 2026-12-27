"""One immutable fund per request and its child tasks. Never switch process settings."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from .pitchdeck.repository import PitchDeckRepository


@dataclass(frozen=True)
class Scope:
    fund_id: str
    repository: PitchDeckRepository
    organization: str
    role: str
    admin: bool


current: ContextVar[Scope | None] = ContextVar("mma_fund", default=None)


@contextmanager
def activate(scope: Scope):
    token = current.set(scope)
    try:
        yield
    finally:
        current.reset(token)
