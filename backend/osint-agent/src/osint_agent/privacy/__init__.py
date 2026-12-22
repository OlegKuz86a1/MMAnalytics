"""Защита чувствительных сведений (spec/08_PRIVACY.md, задача B0).

Граница проходит на сервере: классификация полей, замена значений
ролями, хранение соответствий и контроль выдачи. Ядро пакета не зависит
от FastAPI, чтобы его мог подключить research.collector агента А.
"""

from osint_agent.privacy.models import (  # noqa: F401
    Actor,
    Attachment,
    AuthScope,
    Decision,
    FieldClass,
    Inputs,
    PolicyVersion,
    PreparedPayload,
    ProviderRoute,
    ResourceVersion,
    SensitiveSpan,
)

__all__ = [
    "Actor",
    "Attachment",
    "AuthScope",
    "Decision",
    "FieldClass",
    "Inputs",
    "PolicyVersion",
    "PreparedPayload",
    "ProviderRoute",
    "ResourceVersion",
    "SensitiveSpan",
]
