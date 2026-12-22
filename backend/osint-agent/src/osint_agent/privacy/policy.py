"""Политика маршрутов и матрица решений (08_PRIVACY P1, P2.7).

По умолчанию внешняя передача запрещена. Один поставщик в другом регионе
или с другой целью — отдельное правило. Неизвестная модель, сбой
распознавания и недоступность политики запрещают вызов.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from osint_agent.privacy.models import (
    Decision,
    FieldClass,
    PolicyVersion,
    ProviderRoute,
)

OUTCOMES = ("allow_minimal", "allow_masked", "local_only", "needs_review", "deny")

# Цели, закреплённые сервером. Пользователь и модель выбирают только из них.
KNOWN_PURPOSES = frozenset(
    {
        "local_generation",        # генерация внутри контура
        "external_public_research",  # отдельно сформированный публичный материал
        "registry_check",          # обращение к внешнему реестру, минимальные поля
        "translation",
        "ocr",
        "embedding",
        "rerank",
        "diagnostics",
        "image_analysis",
    }
)


class PolicyUnavailableError(RuntimeError):
    """Политика не читается — вызов запрещается (P2.7)."""


@dataclass
class Policy:
    """Набор маршрутов + термины. Версия фиксируется в каждом решении."""

    policy_id: str = "mma-privacy"
    version: str = "b0-pilot-1"
    routes: dict[str, ProviderRoute] = field(default_factory=dict)
    allowed_public_terms: tuple[str, ...] = ()  # разрешённые открытые термины для облака
    max_quasi_ids_external: int = 2  # порог связки квазиидентификаторов (P-03)

    @property
    def ref(self) -> PolicyVersion:
        return PolicyVersion(self.policy_id, self.version)

    def route(self, provider_id: str | None) -> ProviderRoute | None:
        if not provider_id:
            return None
        return self.routes.get(provider_id)

    def route_available(self, route: ProviderRoute) -> bool:
        """Проверка доступности маршрута; недоступная локальная модель не
        подменяется внешним поставщиком (P-04)."""
        return route.approved

    def purpose_allowed(self, route: ProviderRoute, purpose: str) -> bool:
        if purpose not in KNOWN_PURPOSES:
            return False
        return purpose in route.allowed_purposes


class DecisionMatrix:
    """Матрица P1: (классы пакета × маршрут × цель) → решение."""

    def decide(
        self,
        *,
        route: ProviderRoute,
        purpose: str,
        classes: frozenset[FieldClass],
        ambiguous: int,
        quasi_ids: int,
        policy: Policy,
        counts: dict[str, int] | None = None,
    ) -> Decision:
        common = dict(policy=policy.ref, provider_id=route.provider_id, field_counts=dict(counts or {}))

        # 1. Вне пилота — закрытая ручная проверка на любом маршруте.
        out_of_pilot = classes & {
            FieldClass.BIOMETRY,
            FieldClass.SPECIAL_CATEGORY,
            FieldClass.UNKNOWN_FILE,
        }
        if out_of_pilot:
            return Decision(outcome="needs_review", reason="out_of_pilot_manual_check", **common)

        # 2. Ключи и строки подключения удаляются из любого пакета до решения.
        if FieldClass.CREDENTIALS in classes:
            return Decision(outcome="deny", reason="credentials_in_request", **common)

        if route.kind == "external":
            forbidden = {c for c in classes if c.is_forbidden_external}
            if forbidden:
                return Decision(
                    outcome="deny",
                    reason="forbidden_class_external:" + ",".join(sorted(c.value for c in forbidden)),
                    **common,
                )
            # Название компании и ссылка на документ — отдельный тип (P1):
            # наружу только через отдельное согласование, чтобы не раскрывать
            # факт закрытой сделки.
            if classes & {FieldClass.COMPANY_NAME, FieldClass.DOC_REF}:
                return Decision(outcome="needs_review", reason="closed_deal_reference_external", **common)
            if ambiguous:
                return Decision(outcome="deny", reason="ambiguous_identity_external", **common)
            if quasi_ids > policy.max_quasi_ids_external:
                # P-03: части по отдельности безопасны, вместе опознают проект.
                return Decision(outcome="needs_review", reason="combination_reidentification_risk", **common)
            if purpose == "registry_check":
                return Decision(outcome="allow_minimal", reason="registry_minimal_fields", **common)
            if purpose == "external_public_research":
                return Decision(outcome="allow_masked", reason="approved_public_material", **common)
            return Decision(outcome="deny", reason="purpose_not_approved_external", **common)

        # Локальный маршрут внутри контура.
        identity = {c for c in classes if c.is_identity}
        if identity or classes:
            if ambiguous:
                return Decision(outcome="allow_masked", reason="local_masked_ambiguous_kept", **common)
            return Decision(outcome="allow_masked", reason="local_masked", **common)
        return Decision(outcome="allow_masked", reason="local_clean", **common)


def default_policy() -> Policy:
    """Набор для пилота: локальная модель внутри контура, облако — только
    для отдельно сформированного публичного материала и реестровых обращений.
    Резервный внешний поставщик зарегистрирован, но без целей —
    автоматический fallback запрещён (P-04)."""
    return Policy(
        routes={
            "local-main": ProviderRoute(
                provider_id="local-main",
                kind="local",
                endpoint="http://10.77.0.1:8092",
                model="qwen-local",
                allowed_purposes=frozenset(KNOWN_PURPOSES - {"image_analysis"}),
                notes="внутренний контур; адрес проверяется отдельно",
            ),
            "cloud-public": ProviderRoute(
                provider_id="cloud-public",
                kind="external",
                endpoint="https://api.example-cloud.ru/v1",
                model="cloud-large",
                allowed_purposes=frozenset({"external_public_research", "registry_check"}),
                notes="только отдельно сформированный публичный материал",
            ),
            "cloud-backup": ProviderRoute(
                provider_id="cloud-backup",
                kind="external",
                endpoint="https://api.backup-cloud.example/v1",
                model="cloud-backup",
                allowed_purposes=frozenset(),
                approved=False,
                notes="резервный маршрут, целей нет — fallback запрещён",
            ),
        },
        allowed_public_terms=(
            "протокол ресурсных испытаний",
            "ресурсные испытания",
            "техническое задание",
            "реестр юридических лиц",
        ),
    )
