"""Each project can pin a single search provider. Older projects use the server policy."""

import json
import os
from contextlib import contextmanager
from contextvars import ContextVar

PROVIDERS = ("exa", "tavily", "yandex")
FILE = "search-provider.json"
_active = ContextVar("mma_project_search", default=None)


def selected(folder):
    path = folder / FILE
    if path.is_symlink():
        raise ValueError("Повреждены настройки поиска проекта.")
    if not path.exists():
        return None
    choice = json.loads(path.read_text(encoding="utf-8"))
    if choice not in PROVIDERS:
        raise ValueError("Проверьте настройки поиска проекта.")
    return choice


@contextmanager
def scope(folder):
    token = _active.set(selected(folder))
    try:
        yield
    finally:
        _active.reset(token)


def configured(read):
    return {name: web(credentials(read, name)) for name in PROVIDERS}


def mode():
    name = _active.get() or os.getenv("MMA_DECK_SEARCH_PROVIDER", "auto").strip().lower()
    if name != "auto" and name not in PROVIDERS:
        raise ValueError("Invalid MMA_DECK_SEARCH_PROVIDER")
    return name


def credentials(read, provider=None):
    selected = provider or mode()
    keys = {"EXA_API_KEY": "", "TAVILY_API_KEY": ""}
    for vendor in PROVIDERS:
        if selected != vendor and not (selected == "auto" and vendor != "yandex"):
            continue
        name = vendor.upper() + "_API_KEY"
        keys[name] = read("MMA_DECK_" + name) or ""
    if selected == "yandex":
        keys["YANDEX_FOLDER_ID"] = read("MMA_DECK_YANDEX_FOLDER_ID") or ""
    return keys


def yandex(keys):
    return bool(keys.get("YANDEX_API_KEY") and keys.get("YANDEX_FOLDER_ID"))


def web(keys):
    return bool(yandex(keys) or keys.get("EXA_API_KEY") or keys.get("TAVILY_API_KEY"))


def international(keys):
    return bool(
        yandex(keys)
        or keys.get("EXA_API_KEY")
        or (mode() == "tavily" and keys.get("TAVILY_API_KEY"))
    )


def corporate(keys):
    """Preserve Exa-only identity probes in auto. Single-provider runs use their chosen source."""
    if yandex(keys):
        return {k: keys[k] for k in ("YANDEX_API_KEY", "YANDEX_FOLDER_ID")}
    if keys.get("EXA_API_KEY"):
        return {"EXA_API_KEY": keys["EXA_API_KEY"]}
    if mode() == "tavily" and keys.get("TAVILY_API_KEY"):
        return {"TAVILY_API_KEY": keys["TAVILY_API_KEY"]}
    return {}
