"""Сверка прав до SQL и защита идентификаторов (задание Б B2/B3; K4).

Без базы: проверяются чистые функции. Отдельно от tests/privacy по указанию
Astra. Запуск: pytest -q tests/knowledge/test_rights.py
"""

from __future__ import annotations

import ast
import inspect
from uuid import uuid4

import pytest
from fastapi import HTTPException

from osint_agent.knowledge.access import PUBLIC_WORKSPACE, Principal
from osint_agent.knowledge.pg_repository import KnowledgePgRepository
from osint_agent.knowledge.rights import effective_rights, is_service_role

NONE_RIGHTS = (None, None, None)
FUND_A = [PUBLIC_WORKSPACE, "ws-a"]  # фонд обычного пользователя + открытое пространство


def test_only_explicit_service_role_is_unrestricted():
    assert effective_rights(is_service=True, allowed_workspaces=None) == NONE_RIGHTS
    assert (
        effective_rights(
            is_service=True,
            allowed_workspaces=None,
            allowed_deals=None,
            allowed_stages=None,
        )
        == NONE_RIGHTS
    )


def test_missing_or_none_rights_are_empty_for_regular_user():
    """Отсутствующее право (нет поля, None) — пустой набор, а не «без ограничения»."""
    spaces = ["ws-a"]
    assert effective_rights(is_service=False, allowed_workspaces=spaces) == (FUND_A, [], [])
    assert effective_rights(
        is_service=False,
        allowed_workspaces=spaces,
        allowed_deals=None,
        allowed_stages=None,
    ) == (FUND_A, [], [])


def test_truthy_but_not_true_service_flag_is_not_service():
    """«Почти служебная» роль (строка, число) остаётся обычным пользователем."""
    for flag in ("yes", "True", 1, [True], None):
        rights = effective_rights(
            is_service=flag,
            allowed_workspaces=["ws-a"],
            allowed_deals=None,
            allowed_stages=None,
        )
        assert rights == (FUND_A, [], []), flag


def test_no_workspaces_means_no_access_for_regular_user():
    for spaces in (None, [], frozenset(), ["", "  "]):
        assert effective_rights(is_service=False, allowed_workspaces=spaces) == ([], [], [])


def test_rights_are_sorted_deduplicated_and_without_blanks():
    rights = effective_rights(
        is_service=False,
        allowed_workspaces={"b", "a", "b", " "},
        allowed_deals=["d2", "d1", "d2", ""],
        allowed_stages=frozenset({"review"}),
    )
    assert rights == (["a", "b", PUBLIC_WORKSPACE], ["d1", "d2"], ["review"])


def test_principal_defaults_grant_no_deal_material():
    """Права фонда по умолчанию не дают материалов сделки: наборы пусты."""
    fund_only = Principal(name="analyst", allowed_workspaces=frozenset({"ws-a"}))
    assert fund_only.rights() == (FUND_A, [], [])
    assert Principal(
        name="analyst",
        allowed_workspaces=frozenset({"ws-a"}),
        allowed_deals=None,
        allowed_stages=None,
    ).rights() == (FUND_A, [], [])
    service = Principal(name="service", allowed_workspaces=None, is_service=True)
    assert service.rights() == NONE_RIGHTS


def test_public_workspace_needs_at_least_one_fund():
    """Открытое пространство — только вместе с фондом: без прав не разрешено
    ничего, включая public (K4: неизвестные права — отказать полностью)."""
    for spaces in (None, [], frozenset(), ["", "  "]):
        assert effective_rights(is_service=False, allowed_workspaces=spaces) == ([], [], [])
    assert effective_rights(is_service=False, allowed_workspaces=["public"]) == (["public"], [], [])


def test_workspace_selector_follows_effective_rights():
    """repro Astra (раунд 4): у Principal(is_service=False, allowed_workspaces=None)
    rights() закрывал доступ, а can_use и workspace_filter разрешали частный
    фонд. Проверки ведут себя так же, как права для SQL: без фондов не разрешено
    ни одно пространство; запрошенное — отказ 403, а не «какой угодно»."""
    for spaces in (None, frozenset(), frozenset({"", " "})):
        user = Principal(name="no-funds", allowed_workspaces=spaces, is_service=False)
        assert user.rights() == ([], [], [])
        assert not user.can_use("private-example")
        assert not user.can_use(PUBLIC_WORKSPACE)
        assert not user.can_use(None) and not user.can_use("")
        for requested in ("private-example", PUBLIC_WORKSPACE, None, ""):
            with pytest.raises(HTTPException) as denied:
                user.workspace_filter(requested)
            assert denied.value.status_code == 403
            assert "private-example" not in str(denied.value.detail)


def test_can_use_iff_space_in_sql_rights():
    """Единое правило: проверка «можно ли пространство» и набор для SQL-фильтров
    не расходятся ни для одного пространства."""
    people = [
        Principal(name="funds", allowed_workspaces=frozenset({"ws-a", "ws-b"})),
        Principal(name="one", allowed_workspaces=frozenset({"ws-a"}), allowed_deals=None),
        Principal(name="none", allowed_workspaces=None),
        Principal(name="empty", allowed_workspaces=frozenset()),
        Principal(name="public-only", allowed_workspaces=frozenset({"public"})),
    ]
    for user in people:
        spaces = user.rights()[0]
        for ws in ("ws-a", "ws-b", "public", "private-example", "", None):
            assert user.can_use(ws) == (ws in spaces), (user.name, ws)
        # Неуказанное пространство — первый частный фонд; если его нет —
        # отказ (без прав) либо public (когда разрешён только он).
        private = [ws for ws in spaces if ws != PUBLIC_WORKSPACE]
        if private:
            assert user.resolve_workspace(None) == private[0]
        elif spaces:
            assert user.resolve_workspace(None) == PUBLIC_WORKSPACE
        else:
            with pytest.raises(HTTPException):
                user.resolve_workspace(None)
    service = Principal(name="service", allowed_workspaces=None, is_service=True)
    assert service.rights() == NONE_RIGHTS
    assert all(service.can_use(ws) for ws in ("ws-a", "public", "private-example", "", None))
    assert service.resolve_workspace("other") == "other" and service.resolve_workspace(None) is None


def test_strict_service_flag_in_every_check():
    """«Почти служебная» роль (строка, число, список) — обычный пользователь:
    ни одна проверка не даёт ей неограниченного доступа."""
    for flag in ("yes", "True", 1, [True], None):
        no_rights = Principal(name="fake", allowed_workspaces=None, is_service=flag)
        assert not no_rights.is_unrestricted and not is_service_role(flag)
        assert no_rights.rights() == ([], [], [])
        assert not no_rights.can_use("any-ws")
        with pytest.raises(HTTPException):
            no_rights.workspace_filter("any-ws")
        fund = Principal(name="fake", allowed_workspaces=frozenset({"ws-a"}), is_service=flag)
        assert fund.rights() == (FUND_A, [], [])
        assert fund.can_use("ws-a") and not fund.can_use("ws-b")
        with pytest.raises(HTTPException):
            fund.resolve_workspace("ws-b")
    assert Principal(name="service", is_service=True).is_unrestricted
    assert not Principal(name="user", is_service=False).is_unrestricted


def test_deal_rights_sql_has_no_empty_in():
    rights = KnowledgePgRepository._deal_rights_sql
    assert rights("d", allowed_deals=None, allowed_stages=None) == ("", [])
    closed = " AND d.deal_id IS NULL"
    for deals, stages in (
        ([], None),
        (None, []),
        ([], []),
        (["d1"], []),
        ([], ["review"]),
        ([""], ["review"]),
        (["d1"], [""]),
        (None, [""]),
    ):
        sql, args = rights("d", allowed_deals=deals, allowed_stages=stages)
        assert (sql, args) == (closed, []), (deals, stages)
    sql, args = rights("d", allowed_deals=["d1", "d2"], allowed_stages=["review"])
    assert "IN ()" not in sql and args == ["d1", "d2", "review"]
    assert "(d.deal_id IS NULL OR d.deal_id IN (%s,%s))" in sql
    assert "dl.current_stage IN (%s)" in sql
    sql, args = rights("documents", allowed_deals=["d1"], allowed_stages=None)
    assert args == ["d1"] and "current_stage" not in sql
    sql, args = rights("d", allowed_deals=None, allowed_stages=["review"])
    assert "IN (%s,%s)" not in sql and args == ["review"] and "d.deal_id IS NULL OR" in sql


def test_non_uuid_identifiers_never_reach_sql():
    """Чужой и неверный идентификатор равнозначны «не найдено», без ошибки базы."""
    for bad in ("synthetic-unavailable", "", None, "not-a-uuid", 12345, "../../etc/passwd"):
        assert KnowledgePgRepository._uuid_or_none(bad) is None, bad
    valid = str(uuid4())
    assert KnowledgePgRepository._uuid_or_none(valid) == valid
    assert KnowledgePgRepository._uuid_or_none(valid.upper()) == valid
    # Ограничение по выбранным документам: пустой выбор не даёт запроса.
    assert KnowledgePgRepository._document_scope_sql("d", None) == ("", [])
    for empty in ([], ["not-a-uuid", ""]):
        assert KnowledgePgRepository._document_scope_sql("d", empty) is None
    sql, args = KnowledgePgRepository._document_scope_sql("d", [valid, valid.upper(), "not-a-uuid"])
    assert sql == " AND d.id IN (%s)" and args == [valid]


def test_repository_class_defines_each_method_once():
    """Повторное определение метода в классе молча перекрывает исходное
    (так было с get_document_by_origin в попытке 2): не должно повториться."""
    tree = ast.parse(inspect.getsource(KnowledgePgRepository))
    class_node = next(node for node in tree.body if isinstance(node, ast.ClassDef))
    names = [
        node.name
        for node in class_node.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    assert len(names) == len(set(names)), sorted({n for n in names if names.count(n) > 1})
    assert "get_history_document_by_origin" in names
