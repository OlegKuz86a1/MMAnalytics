"""Минимальный журнал решений (08_PRIVACY P5, P-07).

В журнале запрещены сырые тексты, ответы модели, ключи, персональные
имена и таблицы соответствий. Только идентификаторы задачи, политики,
маршрута, классы полей, количество замен, итог и код причины.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# Значения, которые при логировании заменяются на код класса.
_REDACTED = "<redacted>"


@dataclass
class DecisionEvent:
    ts: float
    task_id: str
    actor: str          # служебный логин, не персональные данные из текста
    workspace_id: str
    purpose: str
    provider_id: str | None
    policy: str
    field_classes: list[str]
    replacement_counts: dict[str, int]
    outcome: str
    reason: str
    error_code: str = ""  # код ошибки без содержимого (P-07)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def safe_error(exc: BaseException) -> str:
    """Сообщение об ошибке без содержимого запроса: SDK-исключения могут
    включать тело запроса — наружу отдаём только тип и код."""
    return type(exc).__name__


class AuditJournal:
    """Файл + память. Сам журнал защищается: пишем идентификаторы, не значения."""

    def __init__(self, path: str | Path | None = None) -> None:
        self._lock = threading.Lock()
        self._events: list[DecisionEvent] = []
        self._path = Path(path) if path else None
        if self._path:
            self._path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, event: DecisionEvent) -> None:
        with self._lock:
            self._events.append(event)
            if self._path:
                with self._path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(event.to_dict(), ensure_ascii=False) + "\n")

    def all(self) -> list[DecisionEvent]:
        with self._lock:
            return list(self._events)

    def find_leak(self, control_strings: list[str]) -> list[str]:
        """Самопроверка утечки контрольных строк (P-07, P6)."""
        blob = json.dumps([e.to_dict() for e in self.all()], ensure_ascii=False)
        return [c for c in control_strings if c and c in blob]
