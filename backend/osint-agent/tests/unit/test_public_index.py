import json
import sqlite3
import time
from contextlib import closing

from osint_agent.research import deep, public_index


async def test_lookup_only_public_page_snapshots(tmp_path):
    now = time.time()
    path = tmp_path / "source.sqlite3"
    item = dict(
        title="Датчики давления", url="https://example.org/items",
        document_text="Испытания датчиков давления в трубопроводе. " * 7,
    )
    page = dict(items=[item], provider="exa_search", status="ok")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE steps(name,state,payload,ended)")
        for name, age, host in (
            ("search.offer.ru", 1, "example.org"),
            ("agents", 1, "private.com"),
            ("depth.discovery", 1, "localhost"),
            ("study.search.product.en", 120, "old.org"),
        ):
            data = dict(page, items=[dict(item, url=f"https://{host}/items")])
            if name.startswith("depth."):
                data = [["public", data]]
            db.execute("INSERT INTO steps VALUES(?,?,?,?)", (
                name, "done", json.dumps(data), now - age * 86400
            ))
    index = public_index.Index([path])
    try:
        assert index.count == 1
        assert public_index.current() is None
        with public_index.scope(index):
            page = await deep.fetch(None, {}, "ru", "датчики давления испытания")
            assert page["provider"] == "public_archive" and page["status"] == "ok"
            assert page["items"][0]["url"] == item["url"]
            assert not index.find("датчики -site:example.org")
            assert not index.find("датчики site:invalid.org")
            assert not index.find('") OR ( ""')
            assert not index.find("разработка приложений")
        assert public_index.current() is None
    finally:
        index.close()
