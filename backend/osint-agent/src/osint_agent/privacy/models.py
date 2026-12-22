"""Типы ядра защиты данных. Только stdlib — без FastAPI и Pydantic.

Актёр (Actor) строится сервером из сессии; пользователь и модель не могут
назначить себе роль или разрешить отправку наружу (08_PRIVACY P2.1).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping


class FieldClass(str, Enum):
    """Классы полей по матрице P1 приложения 08."""

    PERSON_NAME = "person_name"          # ФИО, инициалы
    PHONE = "phone"                       # контакты
    EMAIL = "email"
    POSITION = "position"                 # должность
    PERSON_INN = "person_inn"             # ИНН физлица или ИП (12 знаков)
    COMPANY_INN = "company_inn"           # ИНН юрлица (10 знаков)
    COMPANY_NAME = "company_name"         # название компании — отдельный тип (P1)
    DOC_REF = "doc_ref"                   # номер документа / закрытой сделки
    PASSPORT = "passport"                 # номер паспорта
    SNILS = "snils"
    BANK_ACCOUNT = "bank_account"         # счёт физлица
    BANK_CARD = "bank_card"
    LIVING_ADDRESS = "living_address"     # адрес проживания
    SIGNATURE = "signature"               # подпись
    BIOMETRY = "biometry"                 # фото лица, биометрические шаблоны
    SPECIAL_CATEGORY = "special_category"  # особые категории, здоровье
    CREDENTIALS = "credentials"           # пароли, ключи, токены, строки подключения
    DEAL_TERMS = "deal_terms"             # условия сделки, транши, платежи, голоса
    TRADE_SECRET = "trade_secret"         # неопубликованная технология, рецептура
    GEO = "geo"                           # город/регион (квазиидентификатор)
    ROUND_DATE = "round_date"             # дата раунда (квазиидентификатор)
    UNKNOWN_FILE = "unknown_file"         # повреждённый или нечитаемый файл

    @property
    def is_identity(self) -> bool:
        """Персональные сведения, подлежащие обязательной замене."""
        return self in _IDENTITY_CLASSES

    @property
    def is_forbidden_external(self) -> bool:
        """Ни в каком виде не покидает контур (матрица P1, колонка «внешняя модель»)."""
        return self in _FORBIDDEN_EXTERNAL

    @property
    def is_out_of_pilot(self) -> bool:
        """Вне пилота даже внутри фонда: закрытая ручная проверка."""
        return self in _OUT_OF_PILOT


# P1: «ФИО, контакты, должность, авторство, ИНН физлица» — метки по ролям.
_IDENTITY_CLASSES = frozenset(
    {
        FieldClass.PERSON_NAME,
        FieldClass.PHONE,
        FieldClass.EMAIL,
        FieldClass.POSITION,
        FieldClass.PERSON_INN,
    }
)

# P1: удаление из любого исходящего пакета без исключений.
_FORBIDDEN_EXTERNAL = frozenset(
    {
        FieldClass.PASSPORT,
        FieldClass.SNILS,
        FieldClass.BANK_ACCOUNT,
        FieldClass.BANK_CARD,
        FieldClass.LIVING_ADDRESS,
        FieldClass.SIGNATURE,
        FieldClass.BIOMETRY,
        FieldClass.SPECIAL_CATEGORY,
        FieldClass.CREDENTIALS,
        FieldClass.PERSON_INN,
        FieldClass.DEAL_TERMS,
        FieldClass.TRADE_SECRET,
        FieldClass.UNKNOWN_FILE,
    }
)

_OUT_OF_PILOT = frozenset(
    {FieldClass.BIOMETRY, FieldClass.SPECIAL_CATEGORY, FieldClass.UNKNOWN_FILE}
)


@dataclass(frozen=True)
class SensitiveSpan:
    """Найденный фрагмент текста с классом и ключом сущности."""

    start: int
    end: int
    value: str
    field_class: FieldClass
    entity_key: str  # ключ человека/сущности внутри области; люди с разными ключами не склеиваются
    confidence: float = 1.0
    ambiguous: bool = False  # неоднозначное упоминание — не объединять (P2.5)


@dataclass(frozen=True)
class Actor:
    """Участник от сервера. Полномочия назначает только сервер."""

    name: str
    fund: str  # рабочее пространство фонда
    clearance: int = 1  # 0=public, 1=internal, 2=confidential, 3=restricted
    deals: frozenset[str] = frozenset()  # назначенные сделки
    purposes: frozenset[str] = frozenset()  # разрешённые цели
    disabled: bool = False  # отзыв доступа (P-05)

    def can(self, classification_rank: int, deal_id: str | None) -> bool:
        if self.disabled:
            return False
        if classification_rank > self.clearance:
            return False
        if deal_id and deal_id not in self.deals:
            return False
        return True


CLASSIFICATION_RANK = {"public": 0, "internal": 1, "confidential": 2, "restricted": 3}


@dataclass(frozen=True)
class ResourceVersion:
    """Версия ресурса, к которой запрашивается доступ."""

    workspace_id: str
    version_id: str
    classification: str = "internal"
    deal_id: str | None = None
    snapshot_id: str | None = None
    document_ids: tuple[str, ...] = ()

    @property
    def classification_rank(self) -> int:
        return CLASSIFICATION_RANK.get(self.classification, 3)


@dataclass(frozen=True)
class AuthScope:
    """Проверенная область доступа — результат authorize()."""

    actor: str
    workspace_id: str
    deal_id: str | None
    version_id: str
    max_classification: str
    actions: frozenset[str]


@dataclass(frozen=True)
class Attachment:
    """Вложение. Непрочитанное вложение запрещено до проверки форматов (B0).

    channels — распознанные содержательные каналы файла: видимый текст,
    заметки, встроенные объекты, метаданные. Значение канала попадает в
    пакет только если attachment.verified и канал перечислен.
    """

    name: str
    mime_type: str
    verified: bool
    channels: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Inputs:
    """Части будущего пакета модели (P2.6 — проверить каждую часть)."""

    question: str = ""
    history: tuple[tuple[str, str], ...] = ()  # (роль, текст)
    citations: tuple[str, ...] = ()
    system_instructions: str = ""
    tool_results: tuple[str, ...] = ()
    attachments: tuple[Attachment, ...] = ()
    minimal_fields: Mapping[str, str] | None = None  # только для реестровых целей


@dataclass(frozen=True)
class ProviderRoute:
    """Зарегистрированный маршрут. Один поставщик = одно правило (P0)."""

    provider_id: str
    kind: str  # "local" | "external"
    endpoint: str
    model: str
    allowed_purposes: frozenset[str] = frozenset()
    approved: bool = True
    notes: str = ""


@dataclass(frozen=True)
class PolicyVersion:
    policy_id: str
    version: str


@dataclass(frozen=True)
class Decision:
    """Итог серверного решения (P2.7)."""

    outcome: str  # allow_minimal | allow_masked | local_only | needs_review | deny
    reason: str
    policy: PolicyVersion
    provider_id: str | None = None
    field_counts: dict[str, int] = field(default_factory=dict)
    detail: str = ""

    @property
    def allowed(self) -> bool:
        return self.outcome in ("allow_minimal", "allow_masked", "local_only")


@dataclass(frozen=True)
class PreparedPayload:
    """Результат prepare_payload(): решение, пакет, ссылка на карту, версия политики."""

    decision: Decision
    payload: dict[str, Any] | None
    mask_map_ref: str | None
    policy: PolicyVersion

    @property
    def outcome(self) -> str:
        return self.decision.outcome
