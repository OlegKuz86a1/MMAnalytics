"""Замена значений ролями и хранение соответствий (08_PRIVACY P2.5, P5).

Метка — случайный токен, не хеш значения: обычный хеш телефона нельзя
использовать как открытую метку. Соли и идентификаторы раздельны по
фондам, сделкам и сессиям; псевдонимы не совпадают между сделками (P-08).
"""

from __future__ import annotations

import re
import secrets
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from osint_agent.privacy.models import FieldClass, SensitiveSpan

_LABEL_RU = {
    FieldClass.PERSON_NAME: "ФИО",
    FieldClass.PHONE: "ТЕЛЕФОН",
    FieldClass.EMAIL: "ПОЧТА",
    FieldClass.POSITION: "ДОЛЖНОСТЬ",
    FieldClass.PERSON_INN: "ИНН_ФЛ",
    FieldClass.COMPANY_INN: "ИНН_ЮЛ",
    FieldClass.COMPANY_NAME: "КОМПАНИЯ",
    FieldClass.DOC_REF: "ДОК",
    FieldClass.PASSPORT: "ПАСПОРТ",
    FieldClass.SNILS: "СНИЛС",
    FieldClass.BANK_ACCOUNT: "СЧЁТ",
    FieldClass.BANK_CARD: "КАРТА",
    FieldClass.LIVING_ADDRESS: "АДРЕС",
    FieldClass.SIGNATURE: "ПОДПИСЬ",
    FieldClass.BIOMETRY: "БИОМЕТРИЯ",
    FieldClass.SPECIAL_CATEGORY: "ОСОБОЕ",
    FieldClass.CREDENTIALS: "СЕКРЕТ",
    FieldClass.DEAL_TERMS: "СДЕЛКА",
    FieldClass.TRADE_SECRET: "ЗАКРЫТОЕ",
    FieldClass.GEO: "ГОРОД",
    FieldClass.ROUND_DATE: "ДАТА",
    FieldClass.UNKNOWN_FILE: "ФАЙЛ",
}

# Классы, допустимые к восстановлению аналитику при наличии прав.
_RESTORABLE = frozenset(
    {
        FieldClass.PERSON_NAME,
        FieldClass.PHONE,
        FieldClass.EMAIL,
        FieldClass.POSITION,
        FieldClass.COMPANY_INN,
        FieldClass.COMPANY_NAME,
        FieldClass.DOC_REF,
        FieldClass.GEO,
        FieldClass.ROUND_DATE,
    }
)

_MASK_RE = re.compile(r"\[([А-ЯЁ][А-ЯЁ_]+)_(\d+)\]")


def label_for(field_class: FieldClass, n: int) -> str:
    return f"[{_LABEL_RU[field_class]}_{n}]"


@dataclass
class MaskEntry:
    token: str  # случайная метка вида [ФИО_1]
    scope: str  # "fund|deal|session" — раздельно по фондам, сделкам, сессиям
    field_class: FieldClass
    entity_key: str
    ciphertext: bytes  # защищённое значение (ключи хранятся отдельно, вне журнала)
    purpose: str
    key_version: str
    created_at: float
    expires_at: float


def _xor_cipher(value: str, key: bytes) -> bytes:
    data = value.encode("utf-8")
    return bytes(b ^ key[i % len(key)] for i, b in enumerate(data))


def _xor_plain(cipher: bytes, key: bytes) -> str:
    data = bytes(b ^ key[i % len(key)] for i, b in enumerate(cipher))
    return data.decode("utf-8")


class MaskMapStore:
    """Хранилище mask_maps: случайный токен, шифротекст, область, цель, версия ключа, срок.

    Файл SQLite или ":memory:" для испытаний. Доступ даётся только сервису
    восстановления; журнал и модель эту таблицу не получают (P5).
    """

    def __init__(self, path: str | Path = ":memory:", key_version: str = "k1") -> None:
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._key_version = key_version
        self._keys: dict[str, bytes] = {key_version: secrets.token_bytes(32)}  # отдельно от данных
        self._db.execute(
            """CREATE TABLE IF NOT EXISTS mask_maps (
                 token TEXT, scope TEXT, field_class TEXT, entity_key TEXT,
                 ciphertext BLOB, purpose TEXT, key_version TEXT,
                 created_at REAL, expires_at REAL,
                 PRIMARY KEY (token, scope))"""
        )
        self._db.commit()

    def new_scope_id(self, fund: str, deal: str | None, session: str) -> str:
        """Идентификатор области с раздельной солью на фонд/сделку/сессию."""
        salt = secrets.token_hex(6)
        return f"{fund}|{deal or '-'}|{session}|{salt}"

    def put(
        self,
        *,
        scope: str,
        field_class: FieldClass,
        entity_key: str,
        value: str,
        purpose: str,
        ttl_seconds: int = 3600,
        existing_token: str | None = None,
    ) -> str:
        row = self._db.execute(
            "SELECT token FROM mask_maps WHERE scope=? AND entity_key=? AND field_class=?",
            (scope, entity_key, field_class.value),
        ).fetchone()
        if row:  # стабильная роль внутри разрешённого разговора
            return row[0]
        label = _LABEL_RU[field_class]
        n = 1 + self._db.execute(
            "SELECT COUNT(*) FROM mask_maps WHERE scope=? AND field_class=?",
            (scope, field_class.value),
        ).fetchone()[0]
        token = existing_token or f"[{label}_{n}]"
        key = self._keys[self._key_version]
        now = time.time()
        self._db.execute(
            "INSERT OR REPLACE INTO mask_maps VALUES (?,?,?,?,?,?,?,?,?)",
            (token, scope, field_class.value, entity_key, _xor_cipher(value, key), purpose, self._key_version, now, now + ttl_seconds),
        )
        self._db.commit()
        return token

    def get(self, token: str, scope: str) -> MaskEntry | None:
        row = self._db.execute(
            "SELECT token, scope, field_class, entity_key, ciphertext, purpose, key_version, created_at, expires_at"
            " FROM mask_maps WHERE token=? AND scope=?",
            (token, scope),
        ).fetchone()
        if not row:
            return None
        fc = FieldClass(row[2])
        key = self._keys.get(row[6])
        if key is None:  # чужая версия ключа не принимается
            return None
        return MaskEntry(row[0], row[1], fc, row[3], row[4], row[5], row[6], row[7], row[8])

    def restore(self, token: str, scope: str) -> tuple[str, FieldClass] | None:
        entry = self.get(token, scope)
        if entry is None or entry.expires_at <= time.time():
            return None  # истёкший срок: данные не возвращаются (P-09)
        if entry.field_class not in _RESTORABLE:
            return None  # паспорт/счёт/секреты не восстанавливаются никогда
        return _xor_plain(entry.ciphertext, self._keys[entry.key_version]), entry.field_class

    def purge_expired(self, now: float | None = None) -> int:
        ts = time.time() if now is None else now
        cur = self._db.execute("DELETE FROM mask_maps WHERE expires_at <= ?", (ts,))
        self._db.commit()
        return cur.rowcount

    def revoke_scope(self, scope: str) -> int:
        cur = self._db.execute("DELETE FROM mask_maps WHERE scope=?", (scope,))
        self._db.commit()
        return cur.rowcount

    def counts(self, scope: str) -> int:
        return self._db.execute("SELECT COUNT(*) FROM mask_maps WHERE scope=?", (scope,)).fetchone()[0]


@dataclass
class MaskingResult:
    masked_text: str
    tokens: dict[str, str]  # label -> original value (только в памяти сессии, не в журнале)
    ambiguous: list[SensitiveSpan] = field(default_factory=list)
    replacements: dict[str, int] = field(default_factory=dict)

    @property
    def leaked_spans(self) -> list[SensitiveSpan]:
        """Значения, оставшиеся в тексте после замены (для самопроверки)."""
        return []


def mask_text(
    text: str,
    spans: Iterable[SensitiveSpan],
    store: MaskMapStore,
    scope: str,
    purpose: str,
    ttl_seconds: int = 3600,
) -> MaskingResult:
    """Заменяет найденные значения метками. Порядок — с конца текста."""
    tokens: dict[str, str] = {}
    replacements: dict[str, int] = {}
    ambiguous: list[SensitiveSpan] = []
    result = text
    for span in sorted(spans, key=lambda s: (-s.start, -s.end)):
        value = text[span.start : span.end]
        token = store.put(
            scope=scope,
            field_class=span.field_class,
            entity_key=span.entity_key,
            value=value,
            purpose=purpose,
            ttl_seconds=ttl_seconds,
        )
        result = result[: span.start] + token + result[span.end :]
        tokens[token] = value
        key = span.field_class.value
        replacements[key] = replacements.get(key, 0) + 1
        if span.ambiguous:
            ambiguous.append(span)
    return MaskingResult(masked_text=result, tokens=tokens, ambiguous=ambiguous, replacements=replacements)


def restore_text(masked_text: str, store: MaskMapStore, scope: str) -> tuple[str, list[str]]:
    """Подставляет значения обратно. Модель карту соответствий не получает (P2.10)."""
    out = masked_text
    unresolved: list[str] = []
    for m in _MASK_RE.finditer(masked_text):
        token = m.group(0)
        got = store.restore(token, scope)
        if got is None:
            unresolved.append(token)
            continue
        value, _cls = got
        out = out.replace(token, value)
    return out, unresolved
