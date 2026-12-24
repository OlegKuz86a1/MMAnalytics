"""Run with the backend venv. No network, accounts or real documents needed."""
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from access import DAY, Store, password_hash
from workers import Pool


@pytest.fixture
def store(tmp_path):
    salt = "10"*16
    conf = {"user": dict(salt=salt, hash=password_hash("fixture-only", salt))}
    (tmp_path/"accounts.json").write_text(json.dumps(conf))
    return Store(tmp_path, lambda: 1000)


def test_persistent_and_guest(store):
    assert not store.verify("missing", "fixture-only")
    assert not store.verify("user", "bad")
    assert store.verify("user", "fixture-only")
    t, _ = store.issue("user")
    owner = store.lookup(t)["id"]
    store.logout(t)
    assert not store.lookup(t)
    token, _ = store.issue("user")
    assert store.lookup(token)["id"] == owner
    guest, end = store.issue()
    assert end == 1000 + DAY
    other = store.issue()[0]
    assert len({owner, store.lookup(guest)["id"], store.lookup(other)["id"]}) == 3
    restart = Store(store.base, lambda: end - 1)
    assert restart.lookup(guest)["deadline"] == end
    assert not restart.lookup(token)
    assert restart.lookup(restart.issue("user")[0])["id"] == owner


def test_reap_only_expired_spaces(store):
    pool = Pool(store)
    token, end = store.issue()
    first = store.lookup(token)
    store.clock = lambda: end - 30
    second = store.lookup(store.issue()[0])
    member = store.lookup(store.issue("user")[0])
    paths = [pool.folder(s["id"]) for s in (first, second, member)]
    for p in paths:
        (p/"projects").mkdir(parents=True)
        (p/"projects"/"example").write_text("only test data")
    store.clock = lambda: end
    assert store.lookup(token) is None
    asyncio.run(pool.reap())
    assert not paths[0].exists()
    assert paths[1].exists() and paths[2].exists()
    with pytest.raises(ValueError):
        pool.folder("../outside")
    store.clock = lambda: end + DAY
    asyncio.run(pool.reap())
    assert not paths[1].exists() and paths[2].exists()


def test_no_oversubscription(store):
    space = store.lookup(store.issue()[0])["id"]
    with ThreadPoolExecutor(max_workers=8) as executor:
        assert sum(executor.map(store.reserve, [space]*8)) == 2
    store.refund(space)
    assert store.reserve(space) and not store.reserve(space)
    assert store.allow("new", "a", 1, 10)
    assert not store.allow("new", "a", 1, 10)
    assert store.allow("new", "b", 1, 10)
    store.clock = lambda: 1010
    assert store.allow("new", "a", 1, 10)


def test_private_link_settings(monkeypatch):
    from portal_settings import render_link

    monkeypatch.setenv("MMA_PORTAL_DOMAIN", "portal.example.org")
    monkeypatch.setenv("MMA_APP_IP", "10.99.0.10")
    monkeypatch.setenv("MMA_EDGE_LINK_IP", "10.99.0.11")
    config, unit = render_link()
    assert "listen 10.99.0.10:15182 ssl;" in config
    assert "allow 10.99.0.11;" in config and "deny all;" in config
    assert "ssl_verify_client on;" in config
    assert "proxy_set_header Host portal.example.org;" in config
    assert unit == "MMA_PORTAL_DOMAIN=portal.example.org\n"
    for host in ("host; allow all", "http://example.org", "foo..org", "*", "a.b\nallow all"):
        monkeypatch.setenv("MMA_PORTAL_DOMAIN", host)
        with pytest.raises(ValueError):
            render_link()
    monkeypatch.setenv("MMA_PORTAL_DOMAIN", "portal.example.org")
    for address in ("0.0.0.0", "127.0.0.1", "10.99.0.10", "203.0.113.1", "10.2.0.2;"):
        monkeypatch.setenv("MMA_EDGE_LINK_IP", address)
        with pytest.raises(ValueError):
            render_link()
    monkeypatch.delenv("MMA_EDGE_LINK_IP")
    with pytest.raises(KeyError):
        render_link()


def test_write_origin_is_not_taken_from_host(store, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from portal import create

    monkeypatch.setenv("MMA_PORTAL_DOMAIN", "portal.example.org")
    (tmp_path / "assets").mkdir()
    with TestClient(create(base=store.base, front=tmp_path)) as client:
        for origin in ("", "https://untrusted.example.org", "http://portal.example.org"):
            response = client.post("/access/logout", headers={"origin": origin, "host": "untrusted.example.org"})
            assert response.status_code == 403
        assert client.post("/access/logout", headers={"origin": "https://portal.example.org"}).is_success
