"""One report writer per project. The default profile has no cloud capability."""

import json
import os
import re
import stat
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import unquote_plus

from .privacy.classification import Classifier

LOCAL = "qwen4"
CLOUD = "gigachat-708b"
PROFILE = "analysis-profile.json"
_APPROVAL = {"model": CLOUD, "consent": "coded-observations-v1"}
_active = ContextVar("mma_writer", default=LOCAL)


def key():
    path = os.getenv("MMA_GIGACHAT_KEY_FILE")
    if not path or not Path(path).is_absolute():
        return ""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8") as file:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
                return ""
            for line in file.read(16384).splitlines():
                name, _, value = line.partition("=")
                if name.strip() == "CLOUDRU_API_KEY":
                    token = value.strip().strip("\"'")
                    return token if re.fullmatch(r"[!-~]{12,8192}", token) else ""
    except (OSError, ValueError):
        pass
    return ""


def relay_path():
    return os.getenv("MMA_GIGACHAT_SOCKET", "")


def enabled():
    from .research import search_routes

    return (
        os.getenv("MMA_DECK_AUTO", "1") == "1"
        and not any(
            os.getenv(k, "").lower() in {"1", "true", "yes", "on"}
            for k in ("MMA_DEMO_SPACE", "MMA_WORKSPACE_ENABLED")
        )
        and bool(os.getenv("MMA_DECK_CHECKO_API_KEY"))
        and search_routes.web(search_routes.credentials(os.getenv))
        and bool(relay_path() or key())
    )


async def available():
    if not enabled():
        return False
    if not relay_path():
        return True
    from .pitchdeck.giga_relay import exchange

    return (await exchange(None)).get("ready") is True


def approve(folder):
    from .pitchdeck.documents import store

    store(folder / PROFILE, _APPROVAL)


def selected(folder):
    path = folder / PROFILE
    if not path.exists():
        return LOCAL
    if path.is_symlink() or json.loads(path.read_text(encoding="utf-8")) != _APPROVAL:
        raise ValueError("Повреждены настройки модели проекта.")
    return CLOUD


def cloud():
    return _active.get() == CLOUD


@contextmanager
def scope(folder):
    from .research import search_routes

    token = _active.set(selected(folder))
    try:
        with search_routes.scope(folder):
            yield
    finally:
        _active.reset(token)


# Defence in depth for public searches. Cloud generation uses only a closed vocabulary.
_contact = re.compile(
    r"@|(?:\d[\s().-]*){7}|\b(?:ип|фио|телефон|e-?mail|директор|учредитель)\b|"
    r"\b[а-яa-z]+(?:ович|евич|овна|евна|ична|инична)\b|\b[а-яa-z]\.\s*[а-яa-z]\.|"
    r"\b(?:t\.me|wa\.me|vk\.com|linkedin\.com)/",
    re.I,
)
_names = re.compile(r"\b[A-ZА-ЯЁ][a-zа-яё]{2,}\s+[A-ZА-ЯЁ][a-zа-яё]{2,}\s+[A-ZА-ЯЁ][a-zа-яё]{2,}\b")


def blocked_query(query, *, always=False):
    if not always and not cloud():
        return False
    text = unquote_plus(unquote_plus(query))
    if _contact.search(text) or _names.search(text) or Classifier().classify(text).spans:
        return True
    # Inflection alone is not a surname. For example, «датчиков давления» is a product.
    from .pitchdeck.entities import _has_tag

    try:
        words = re.findall(r"[а-яё]{2,}", text.casefold())
        if any(_has_tag(w, "Name") for w in words):
            return True
        return any(
            _has_tag(w, "Surn") and w.endswith(("ов", "ев", "ин", "ова", "ева", "ина"))
            for w in words
        )
    except ImportError:
        return True
