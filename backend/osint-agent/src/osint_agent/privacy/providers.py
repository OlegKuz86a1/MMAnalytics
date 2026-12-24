"""Тестовые получатели локальной и облачной модели (08_PRIVACY P6, B0).

Внешние вызовы в испытаниях перехватываются до сети: получатель
фиксирует фактически сериализованный запрос — заголовки, адрес и тело.
Тестовые значения синтетические и уникальные.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class CapturedRequest:
    provider_id: str
    endpoint: str
    headers: dict[str, str]
    body: dict[str, Any]
    raw_body: str

    def contains(self, needle: str) -> bool:
        """Есть ли значение в фактическом запросе после сериализации."""
        return needle in self.raw_body


@dataclass
class CapturingProvider:
    """Имитация поставщика. Утечка контрольной строки блокирует сдачу,
    поэтому класс умеет находить маркеры во всём фактическом запросе."""

    provider_id: str
    endpoint: str
    api_key_env: str = ""  # ключи клиенту не выдаются; имитация читает «секрет» из окружения шлюза
    response: str = "OK: синтетический ответ поставщика"
    fail_with: BaseException | None = None
    captured: list[CapturedRequest] = field(default_factory=list)
    _api_key: str = "synthetic-gw-key-000"

    def transport(self) -> Any:
        """Транспорт для gateway.send(): вызывается вместо сетевой функции."""

        def _send(payload: dict[str, Any]) -> str:
            if self.fail_with is not None:
                # Имитация SDK: исключение содержит тело запроса (P-07 проверяет журналы).
                raise self.fail_with
            headers = {"Authorization": f"Bearer {self._api_key}", "X-Provider": self.provider_id}
            raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
            self.captured.append(
                CapturedRequest(
                    provider_id=self.provider_id,
                    endpoint=self.endpoint,
                    headers=dict(headers),
                    body=json.loads(raw),
                    raw_body=raw + "\n" + self.endpoint + "\n" + json.dumps(headers),
                )
            )
            return self.response

        return _send

    def calls(self) -> int:
        return len(self.captured)

    def find_leak(self, control_strings: list[str]) -> list[str]:
        """Контрольные строки, попавшие к получателю (заголовки, адрес, тело)."""
        found: list[str] = []
        for cap in self.captured:
            for c in control_strings:
                if c and c in cap.raw_body and c not in found:
                    found.append(c)
        return found


def local_provider_stub(response: str = "OK: локальная модель") -> CapturingProvider:
    return CapturingProvider(
        provider_id="local-main",
        endpoint="http://127.0.0.1:8092/v1/generate",
        response=response,
    )


def cloud_provider_stub(response: str = "OK: облачная модель") -> CapturingProvider:
    return CapturingProvider(
        provider_id="cloud-public",
        endpoint="https://api.example-cloud.ru/v1/generate",
        response=response,
    )
