"""Серверный шлюз: authorize, prepare_payload, restore_for_viewer (B0).

Единственная точка формирования исходящих пакетов. Клиенты не получают
ключей; поставщик получает только разрешённый пакет; ответ проверяется
до показа. Отзыв доступа во время генерации закрывает восстановление и
кеш результатов (P-05). Связка квазиидентификаторов проверяется по
исходному пакету до замены значений (P-03).
"""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from osint_agent.privacy.classification import ClassificationResult, Classifier
from osint_agent.privacy.journal import AuditJournal, DecisionEvent, safe_error
from osint_agent.privacy.masking import MaskMapStore, mask_text, restore_text
from osint_agent.privacy.models import (
    Actor,
    Attachment,
    AuthScope,
    Decision,
    FieldClass,
    Inputs,
    PolicyVersion,
    PreparedPayload,
    ResourceVersion,
    SensitiveSpan,
)
from osint_agent.privacy.policy import DecisionMatrix, Policy, PolicyUnavailableError


class AuthorizationDenied(PermissionError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class GatewayConfig:
    """Контекст классификации фонда: словари от владельца данных."""

    name_records: tuple = ()
    closed_terms: tuple[str, ...] = ()
    geo_terms: tuple[str, ...] = ()
    position_titles: tuple[str, ...] = ()
    company_terms: tuple[str, ...] = ()
    doc_refs: tuple[str, ...] = ()
    ttl_seconds: int = 3600


@dataclass
class _ResultCacheEntry:
    actor: str
    workspace_id: str
    deal_id: str | None
    version_id: str
    classification: str
    provider_id: str
    masked_response: str
    created_at: float


def _quasi_categories(classes: frozenset[FieldClass]) -> int:
    """Связка квазиидентификаторов по исходному пакету: город + должность +
    дата раунда; закрытый термин считается редкой технологией (P2.4, P-03)."""
    cats = classes & {FieldClass.GEO, FieldClass.POSITION, FieldClass.ROUND_DATE}
    if FieldClass.TRADE_SECRET in classes:
        cats = set(cats) | {FieldClass.TRADE_SECRET}
    return len(cats)


class PrivacyGateway:
    def __init__(
        self,
        policy: Policy | Callable[[], Policy],
        store: MaskMapStore,
        journal: AuditJournal | None = None,
        config: GatewayConfig | None = None,
    ) -> None:
        # policy может быть фабрикой: недоступность политики → запрет (P2.7).
        self._policy_source = policy
        self._store = store
        self._journal = journal or AuditJournal()
        self._config = config or GatewayConfig()
        self._matrix = DecisionMatrix()
        self._result_cache: dict[str, _ResultCacheEntry] = {}
        # Одноразовые планы сбора: plan_id -> привязка (участник, фонд,
        # получатель, цель, срок, sha256 текста). Потребление атомарно
        # (замечание Astra к B0, попытка 1).
        self._approved_collector_plans: dict[str, dict[str, Any]] = {}
        self._plan_lock = threading.Lock()

    # --- политика -------------------------------------------------------------------

    @property
    def policy(self) -> Policy:
        try:
            pol = self._policy_source() if callable(self._policy_source) else self._policy_source
        except Exception as exc:  # noqa: BLE001
            raise PolicyUnavailableError(safe_error(exc)) from exc
        if pol is None:
            raise PolicyUnavailableError("policy_not_loaded")
        return pol

    def classifier(self) -> Classifier:
        cfg = self._config
        return Classifier(
            name_records=cfg.name_records,
            closed_terms=cfg.closed_terms,
            geo_terms=cfg.geo_terms,
            position_titles=cfg.position_titles,
            company_terms=cfg.company_terms,
            doc_refs=cfg.doc_refs,
        )

    # --- authorize ------------------------------------------------------------------

    def authorize(self, actor: Actor, action: str, resource_version: ResourceVersion) -> AuthScope:
        """Возвращает проверенную область либо отказ. Переданные клиентом
        фонд или ID документа сами по себе доступ не дают (06_ACCEPTANCE)."""
        self.policy  # недоступная политика запрещает и авторизацию (P2.7)
        if action not in {"read", "mask", "restore", "chat", "export"}:
            raise AuthorizationDenied("unknown_action")
        if actor.disabled:
            raise AuthorizationDenied("actor_revoked")
        if actor.fund != resource_version.workspace_id:
            raise AuthorizationDenied("workspace_mismatch")
        if not actor.can(resource_version.classification_rank, resource_version.deal_id):
            if resource_version.deal_id and resource_version.deal_id not in actor.deals:
                raise AuthorizationDenied("deal_not_assigned")
            raise AuthorizationDenied("clearance_low")
        return AuthScope(
            actor=actor.name,
            workspace_id=resource_version.workspace_id,
            deal_id=resource_version.deal_id,
            version_id=resource_version.version_id,
            max_classification=resource_version.classification,
            actions=frozenset({action, "read"}),
        )

    # --- prepare_payload ------------------------------------------------------------

    def prepare_payload(
        self,
        actor: Actor,
        purpose: str,
        provider_id: str,
        inputs: Inputs,
        resource_version: ResourceVersion,
        task_id: str = "",
    ) -> PreparedPayload:
        task_id = task_id or f"task-{int(time.time() * 1000)}"

        def _deny(reason: str, code: str = "") -> PreparedPayload:
            dec = Decision(outcome="deny", reason=reason, policy=PolicyVersion("mma-privacy", "n/a"), provider_id=provider_id)
            self._journal.record(
                DecisionEvent(
                    ts=time.time(),
                    task_id=task_id,
                    actor=actor.name,
                    workspace_id=resource_version.workspace_id,
                    purpose=purpose,
                    provider_id=provider_id,
                    policy="n/a",
                    field_classes=[],
                    replacement_counts={},
                    outcome="deny",
                    reason=reason,
                    error_code=code,
                )
            )
            return PreparedPayload(decision=dec, payload=None, mask_map_ref=None, policy=PolicyVersion("mma-privacy", "n/a"))

        try:
            pol = self.policy
        except PolicyUnavailableError as exc:
            return _deny("policy_unavailable", str(exc))

        route = pol.route(provider_id)
        if route is None or not route.approved:
            return _deny("unknown_or_unapproved_provider")
        if not pol.purpose_allowed(route, purpose):
            return _deny("purpose_not_allowed_for_provider")
        if purpose not in actor.purposes:
            return _deny("purpose_not_granted_to_actor")

        try:
            self.authorize(actor, "chat", resource_version)
        except AuthorizationDenied as exc:
            return _deny(f"authorize_failed:{exc.reason}")

        scope_id = self._store.new_scope_id(actor.fund, resource_version.deal_id, task_id)
        cls = self.classifier()

        # 1. Непрочитанные вложения запрещены до проверки форматов (задание B0).
        for att in inputs.attachments:
            if not att.verified:
                return _deny("unverified_attachment")

        # 2. Минимальный реестровый пакет: только нужные поля конкретного метода (P1).
        if route.kind == "external" and purpose == "registry_check":
            minimal, decision = self._prepare_minimal(pol, route, inputs)
            self._journal.record(
                DecisionEvent(
                    ts=time.time(),
                    task_id=task_id,
                    actor=actor.name,
                    workspace_id=resource_version.workspace_id,
                    purpose=purpose,
                    provider_id=provider_id,
                    policy=pol.version,
                    field_classes=sorted(decision.field_counts),
                    replacement_counts={},
                    outcome=decision.outcome,
                    reason=decision.reason,
                )
            )
            return PreparedPayload(
                decision=decision,
                payload={"minimal_fields": minimal} if decision.outcome == "allow_minimal" else None,
                mask_map_ref=scope_id if decision.outcome == "allow_minimal" else None,
                policy=pol.ref,
            )

        # 3. Классифицировать каждую часть пакета (P2.6).
        parts: list[tuple[str, str]] = [("system", inputs.system_instructions)]
        for i, (role, text) in enumerate(inputs.history):
            parts.append((f"history:{i}", text))
        parts.append(("question", inputs.question))
        for i, cit in enumerate(inputs.citations):
            parts.append((f"citation:{i}", cit))
        for i, tr in enumerate(inputs.tool_results):
            parts.append((f"tool:{i}", tr))
        for i, att in enumerate(inputs.attachments):
            for ch, text in att.channels.items():
                parts.append((f"attachment:{i}:{ch}", text))

        all_spans: list[SensitiveSpan] = []
        ambiguous = 0
        total_counts: dict[str, int] = {}
        part_results: dict[str, ClassificationResult] = {}
        for name, text in parts:
            if not text:
                continue
            res = cls.classify(text)
            part_results[name] = res
            all_spans.extend(res.spans)
            ambiguous += res.ambiguous_mentions
            for k, v in res.field_counts.items():
                total_counts[k] = total_counts.get(k, 0) + v

        original_classes = frozenset(s.field_class for s in all_spans)
        quasi = _quasi_categories(original_classes)

        # 4. Заменить значения в каждой части, затем перепроверить объединённый пакет.
        masked_parts: list[tuple[str, str]] = []
        replacements: dict[str, int] = {}
        for name, text in parts:
            if not text:
                continue
            mr = mask_text(
                text,
                part_results[name].spans,
                self._store,
                scope_id,
                purpose,
                ttl_seconds=self._config.ttl_seconds,
            )
            masked_parts.append((name, mr.masked_text))
            for k, v in mr.replacements.items():
                replacements[k] = replacements.get(k, 0) + v

        combined = "\n".join(f"### {name}\n{text}" for name, text in masked_parts)
        leftover = [s for s in cls.classify(combined).spans if s.field_class.is_identity or s.field_class.is_forbidden_external]
        if leftover:
            return _deny("post_mask_leak_detected")

        decision = self._matrix.decide(
            route=route,
            purpose=purpose,
            classes=original_classes,
            ambiguous=ambiguous,
            quasi_ids=quasi,
            policy=pol,
            counts=total_counts,
        )

        payload: dict[str, Any] | None = None
        if decision.allowed:
            lookup = dict(masked_parts)
            payload = {
                "model": route.model,
                "purpose": purpose,
                "system": lookup.get("system", ""),
                "history": [
                    {"role": role, "text": lookup.get(f"history:{i}", "")}
                    for i, (role, _t) in enumerate(inputs.history)
                ],
                "question": lookup.get("question", ""),
                "citations": [lookup.get(f"citation:{i}", "") for i in range(len(inputs.citations))],
                "tool_results": [lookup.get(f"tool:{i}", "") for i in range(len(inputs.tool_results))],
                "attachments": [
                    {
                        "name": att.name,
                        "channels": {
                            ch: lookup.get(f"attachment:{i}:{ch}", "") for ch in att.channels
                        },
                    }
                    for i, att in enumerate(inputs.attachments)
                ],
            }

        self._journal.record(
            DecisionEvent(
                ts=time.time(),
                task_id=task_id,
                actor=actor.name,
                workspace_id=resource_version.workspace_id,
                purpose=purpose,
                provider_id=provider_id,
                policy=pol.version,
                field_classes=sorted(total_counts),
                replacement_counts=replacements,
                outcome=decision.outcome,
                reason=decision.reason,
            )
        )
        return PreparedPayload(decision=decision, payload=payload, mask_map_ref=scope_id, policy=pol.ref)

    def _prepare_minimal(
        self,
        pol: Policy,
        route: Any,
        inputs: Inputs,
    ) -> tuple[dict[str, str], Decision]:
        """Реестровое обращение: поля метода; ИНН физлица и прочие запретные классы → отказ."""
        fields = dict(inputs.minimal_fields or {})
        for key, value in fields.items():
            res = self.classifier().classify(str(value))
            classes = res.classes()
            if classes - {FieldClass.COMPANY_INN}:
                forbidden = sorted(c.value for c in classes - {FieldClass.COMPANY_INN})
                return {}, Decision(
                    outcome="deny",
                    reason="minimal_field_forbidden:" + ",".join(forbidden),
                    policy=pol.ref,
                    provider_id=route.provider_id,
                )
        if len(fields) > 6:
            return {}, Decision(outcome="deny", reason="minimal_fields_exceeded", policy=pol.ref, provider_id=route.provider_id)
        counts = {"company_inn": len(fields)}
        return fields, Decision(
            outcome="allow_minimal",
            reason="registry_minimal_fields",
            policy=pol.ref,
            provider_id=route.provider_id,
            field_counts=counts,
        )

    # --- отправка и ответ -------------------------------------------------------------

    def send(
        self,
        prepared: PreparedPayload,
        transport: Callable[[dict[str, Any]], str],
        actor: Actor | None = None,
        resource_version: ResourceVersion | None = None,
        task_id: str = "",
    ) -> str:
        """Отправка через шлюз. transport — единственный сетевой выход.
        Ответ считается данными; поток до проверки запрещён (P2.9)."""
        if not prepared.decision.allowed or prepared.payload is None:
            raise AuthorizationDenied(prepared.decision.reason)
        try:
            raw = transport(prepared.payload)
        except Exception as exc:  # noqa: BLE001
            # P-07: наружу и в журнал — только код ошибки, без тела запроса.
            self._journal.record(
                DecisionEvent(
                    ts=time.time(),
                    task_id=task_id or "send",
                    actor=actor.name if actor else "gateway",
                    workspace_id=resource_version.workspace_id if resource_version else "",
                    purpose=str(prepared.payload.get("purpose", "")),
                    provider_id=prepared.decision.provider_id,
                    policy=prepared.policy.version,
                    field_classes=[],
                    replacement_counts={},
                    outcome="error",
                    reason="provider_transport_error",
                    error_code=safe_error(exc),
                )
            )
            raise RuntimeError("provider_transport_error") from None

        leaked = self.classifier().classify(raw)
        leaked_identity = {c for c in leaked.classes() if c.is_identity or c is FieldClass.CREDENTIALS}
        route = self.policy.route(prepared.decision.provider_id or "")
        if leaked_identity and route is not None and route.kind == "external":
            # Ответ пришёл с раскрытыми значениями — до показа не пропускаем.
            raise RuntimeError("response_leak_blocked")

        if actor is not None and resource_version is not None:
            h = self._payload_hash(prepared)
            self._result_cache[h] = _ResultCacheEntry(
                actor=actor.name,
                workspace_id=resource_version.workspace_id,
                deal_id=resource_version.deal_id,
                version_id=resource_version.version_id,
                classification=resource_version.classification,
                provider_id=prepared.decision.provider_id or "",
                masked_response=raw,
                created_at=time.time(),
            )
        return raw

    @staticmethod
    def _payload_hash(prepared: PreparedPayload) -> str:
        blob = repr(sorted((prepared.payload or {}).items(), key=str))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]

    def cached_response(
        self,
        prepared: PreparedPayload,
        actor: Actor,
        resource_version: ResourceVersion,
    ) -> str | None:
        """Выдача результата из кеша только при действующих правах (P-05)."""
        h = self._payload_hash(prepared)
        entry = self._result_cache.get(h)
        if entry is None:
            return None
        stored_rv = ResourceVersion(
            workspace_id=entry.workspace_id,
            version_id=entry.version_id,
            classification=entry.classification,
            deal_id=entry.deal_id,
        )
        try:
            self.authorize(actor, "read", stored_rv)
        except AuthorizationDenied:
            self._result_cache.pop(h, None)
            return None
        return entry.masked_response

    def revoke_actor(self, actor_name: str) -> None:
        """Отзыв доступа: сброс кеша пользователя; карты сессий не восстанавливаются (P-05)."""
        for h in [k for k, v in self._result_cache.items() if v.actor == actor_name]:
            self._result_cache.pop(h, None)

    # --- восстановление ----------------------------------------------------------------

    def restore_for_viewer(
        self,
        actor: Actor,
        masked_text: str,
        mask_map_ref: str,
        resource_version: ResourceVersion,
    ) -> str:
        """Повторно проверяет права перед восстановлением (B0 контракт, P2.10)."""
        expected = f"{resource_version.workspace_id}|{resource_version.deal_id or '-'}|"
        if not mask_map_ref.startswith(expected):
            # Чужая карта (другой фонд или сделка) не принимается (P-08).
            raise AuthorizationDenied("foreign_mask_map")
        try:
            self.authorize(actor, "restore", resource_version)
        except AuthorizationDenied:
            if actor.disabled:
                self._store.revoke_scope(mask_map_ref)
            raise
        restored, unresolved = restore_text(masked_text, self._store, mask_map_ref)
        if unresolved:
            # Устаревшая карта: метки уже удалены — данные не показываем (P-09).
            raise AuthorizationDenied("mask_map_expired")
        return restored

    # --- план сбора для research.collector ------------------------------------------------

    def approve_collector_plan(
        self,
        plan_id: str,
        text: str,
        *,
        actor: Actor | None = None,
        provider_id: str | None = None,
        purpose: str | None = None,
        ttl_seconds: int = 3600,
    ) -> str:
        """Фиксирует одноразовый план: разрешена проверка именно этого текста
        именно этим участником, в этом фонде, у этого получателя и для этой
        цели — и только до истечения срока (замечание Astra к B0). Изменённый
        текст требует нового плана и новой проверки."""
        h = hashlib.sha256(text.encode("utf-8")).hexdigest()
        self._approved_collector_plans[plan_id] = {
            "text_hash": h,
            "actor": actor.name if actor is not None else None,
            "fund": actor.fund if actor is not None else None,
            "provider_id": provider_id,
            "purpose": purpose,
            "expires_at": time.time() + int(ttl_seconds),  # ttl<=0 — план истёк сразу
        }
        return h

    def check_collector_request(
        self,
        actor: Actor | None,
        plan_id: str,
        text: str,
        provider_id: str,
        purpose: str,
    ) -> Decision:
        """Функция допуска для research.collector агента А. Безусловного
        разрешения нет: проверяется действительность участника, его цель,
        привязка плана (участник, фонд, получатель, цель, срок, текст);
        план одноразовый и потребляется атомарно."""
        try:
            pol = self.policy
        except PolicyUnavailableError:
            return Decision(outcome="deny", reason="policy_unavailable", policy=PolicyVersion("mma-privacy", "n/a"))

        # 1. Действительность участника и его цели — до любых других проверок.
        if actor is None:
            return Decision(outcome="deny", reason="collector_actor_required", policy=pol.ref, provider_id=provider_id)
        if actor.disabled:
            return Decision(outcome="deny", reason="collector_actor_revoked", policy=pol.ref, provider_id=provider_id)
        if purpose not in actor.purposes:
            return Decision(outcome="deny", reason="collector_purpose_not_granted_to_actor", policy=pol.ref, provider_id=provider_id)

        route = pol.route(provider_id)
        if route is None or route.kind != "external" or not route.approved:
            return Decision(outcome="deny", reason="collector_provider_not_external_approved", policy=pol.ref, provider_id=provider_id)
        if not pol.purpose_allowed(route, purpose):
            return Decision(outcome="deny", reason="collector_purpose_not_allowed", policy=pol.ref, provider_id=provider_id)

        with self._plan_lock:
            plan = self._approved_collector_plans.get(plan_id)
            if plan is None:
                return Decision(outcome="deny", reason="collector_plan_missing", policy=pol.ref, provider_id=provider_id)
            actual = hashlib.sha256(text.encode("utf-8")).hexdigest()
            if actual != plan["text_hash"]:
                return Decision(outcome="deny", reason="collector_text_changed_new_plan_required", policy=pol.ref, provider_id=provider_id)
            # 2. Привязка плана: участник, фонд, получатель, цель, срок.
            if plan.get("actor") is None:
                # Незаполненный план нельзя потребить никем (fail-safe).
                return Decision(outcome="deny", reason="collector_plan_not_bound", policy=pol.ref, provider_id=provider_id)
            if plan["actor"] != actor.name or plan.get("fund") != actor.fund:
                return Decision(outcome="deny", reason="collector_plan_actor_mismatch", policy=pol.ref, provider_id=provider_id)
            if plan.get("provider_id") != provider_id or plan.get("purpose") != purpose:
                return Decision(outcome="deny", reason="collector_plan_target_mismatch", policy=pol.ref, provider_id=provider_id)
            if time.time() > plan["expires_at"]:
                self._approved_collector_plans.pop(plan_id, None)
                return Decision(outcome="deny", reason="collector_plan_expired", policy=pol.ref, provider_id=provider_id)
            # Одноразовость: план изымается под блокировкой — двойное
            # потребление (в том числе одновременное) невозможно.
            self._approved_collector_plans.pop(plan_id, None)

        res = self.classifier().classify(text)
        counts = res.field_counts
        if res.ambiguous_mentions:
            return Decision(outcome="deny", reason="collector_text_ambiguous_identity", policy=pol.ref, provider_id=provider_id, field_counts=counts)
        forbidden = {c for c in res.classes() if c.is_forbidden_external}
        if forbidden:
            return Decision(
                outcome="deny",
                reason="collector_forbidden_class:" + ",".join(sorted(c.value for c in forbidden)),
                policy=pol.ref,
                provider_id=provider_id,
                field_counts=counts,
            )
        if _quasi_categories(res.classes()) > pol.max_quasi_ids_external:
            return Decision(outcome="needs_review", reason="combination_reidentification_risk", policy=pol.ref, provider_id=provider_id, field_counts=counts)
        if res.classes():
            # Остались замаскированные метки или квазиидентификаторы — человек смотрит.
            return Decision(outcome="needs_review", reason="collector_manual_review_required", policy=pol.ref, provider_id=provider_id, field_counts=counts)
        # Чистый текст из утверждённого плана — разовое разрешение.
        self._approved_collector_plans.pop(plan_id, None)
        return Decision(outcome="allow_minimal", reason="collector_plan_one_shot", policy=pol.ref, provider_id=provider_id)

    # --- служебное ----------------------------------------------------------------------

    def journal(self) -> AuditJournal:
        return self._journal
