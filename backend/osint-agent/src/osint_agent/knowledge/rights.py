"""Сверка прав актёра до фильтров SQL (задание Б B2/B3; K4).

Модуль без FastAPI: его используют и ядро диалога, и маршруты, и Principal.

Единое правило для всех проверок доступа (замечание Astra, раунд 4: rights()
закрывал доступ, а can_use и workspace_filter разрешали частный фонд):
- «None» в ответе — «без ограничения», его получает только явная служебная
  роль (is_service is True); строка, число и прочие «истинные» значения
  служебной ролью не считаются;
- у обычного пользователя разрешены ровно перечисленные непустые
  пространства; отсутствующее право — нет поля или None — это пустой набор,
  то есть не разрешено ничего, включая открытое пространство;
- открытое пространство public доступно обычному пользователю только вместе
  с хотя бы одним фондом;
- материалы сделок закрыты без явного разрешения сделки и этапа.
"""

from __future__ import annotations

from collections.abc import Iterable

SqlRights = tuple["list[str] | None", "list[str] | None", "list[str] | None"]

PUBLIC_WORKSPACE = "public"  # открытое пространство: только несекретные материалы


def is_service_role(is_service: object) -> bool:
    """Служебная роль — только явный True."""
    return is_service is True


def identifiers(values: Iterable[str] | None) -> list[str]:
    """Отсортированные непустые идентификаторы: пустые и пробельные не права."""
    return sorted({v for v in (values or ()) if isinstance(v, str) and v.strip()})


def effective_rights(
    *,
    is_service: object,
    allowed_workspaces: Iterable[str] | None,
    allowed_deals: Iterable[str] | None = None,
    allowed_stages: Iterable[str] | None = None,
) -> SqlRights:
    """Rights for SQL filters: (workspaces, deals, stages).

    Единственный источник прав для SQL-фильтров и для проверок «можно ли
    пространство»: доступ обычного пользователя к пространству ровно тогда,
    когда пространство входит в первый элемент ответа (K4: «если неизвестны
    права, отказать полностью»).
    """
    if is_service_role(is_service):
        return None, None, None
    spaces = identifiers(allowed_workspaces)
    if spaces:
        spaces = sorted({*spaces, PUBLIC_WORKSPACE})
    return (
        spaces,
        identifiers(allowed_deals),
        identifiers(allowed_stages),
    )
