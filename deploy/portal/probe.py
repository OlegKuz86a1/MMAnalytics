"""Check the staged route over SSH or the real TLS vhost. Never print login data."""
import argparse
import contextlib
import io
import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import httpx
from docx import Document

from portal_settings import domain as configured_domain, private_ip

domain = configured_domain()
origin = "https://" + domain
projects = "/api/v1/pitchdeck/projects"


@contextlib.contextmanager
def route(live):
    if live:
        endpoint = private_ip("MMA_EDGE_IP")
        resolve = socket.getaddrinfo
        socket.getaddrinfo = lambda host,*a,**kw: resolve(
            endpoint if host == domain else host, *a, **kw)
        try:
            yield None
        finally:
            socket.getaddrinfo = resolve
        return
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'edge.sock'
        cmd = ['ssh','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes',
               '-o','ExitOnForwardFailure=yes','-N','-L',str(path)+':127.0.0.1:18581',
               '--', os.environ.get('MMA_EDGE_SSH', 'mma-edge')]
        p = subprocess.Popen(cmd)
        try:
            for _ in range(70):
                if path.exists():
                    break
                assert p.poll() is None
                time.sleep(.15)
            assert path.exists()
            yield str(path)
        finally:
            p.terminate()
            p.wait(timeout=10)


def run(uds, credentials):
    def visitor():
        return httpx.Client(base_url=origin.replace("https:", "http:") if uds else origin,
            timeout=55, trust_env=False, headers={"Origin": origin},
            transport=httpx.HTTPTransport(uds=uds) if uds else None)

    def start(client, account=False):
        if account:
            password = credentials.read_text().split("Пароль   ", 1)[1].splitlines()[0]
            r = client.post("/access/login", json=dict(name="analyst",password=password))
        else:
            r = client.post("/access/demo", json={})
        assert r.status_code == 200, r.status_code
        assert all(x in r.headers["set-cookie"].lower() for x in ("httponly", "samesite=lax", "secure"))
        if uds:
            client.headers["cookie"] = "__Host-mma="+r.cookies["__Host-mma"]
        info = r.json()
        assert info["mode"] == ("member" if account else "demo")
        assert client.get("/access/session").json()["tag"] == info["tag"]
        client.headers["X-MMA-Session"] = info["tag"]
        return info

    with visitor() as a, visitor() as b, visitor() as c:
        home = a.get("/")
        assert home.status_code == 200 and 'data-portal="1"' in home.text
        assert "www-authenticate" not in home.headers
        assert a.get(projects).status_code == 401
        assert a.post("/access/demo", json={}, headers={"Origin": "https://invalid.example"}).status_code == 403
        assert a.post("/access/login",json=dict(name="analyst",password="invalid")).status_code == 401
        print("PASS entry, anonymous denial, origin and password check")
        start(c, True)
        assert c.get(projects).json() == []
        assert c.post("/access/logout",json={}).status_code == 204
        assert c.get(projects).status_code == 401
        print("PASS permanent account, no client projects, logout")
        assert 86390 < start(a)["ttl"] <= 86400
        start(b)
        other = b.get(projects).raise_for_status().json()
        rows = a.get(projects).raise_for_status().json()
        assert len(rows)==len(other)==3
        assert not {x["id"] for x in rows}.intersection(x["id"] for x in other)
        for row in rows:
            path = projects+"/"+row["id"]
            res = a.get(path).raise_for_status().json()
            assert res["report"]["sample"] and not res["stale"]
            assert len(res["report"]["investment"]["memo"]["chapters"])==9
            assert a.get(path+"/files/1").content[:2]==b"PK"
            assert a.get(path+"/docx?version=1").content[:2]==b"PK"
            assert b.get(path).status_code == 404
        print("PASS 3 distinct examples, 27 chapters, original files, Word exports")
        key = rows[0]["id"]
        assert b.get(projects+"/"+key+"/files/1").status_code==404
        route = "/api/v1/pitchdeck/analyses/"+key
        status = b.delete(route).status_code
        assert status==404, ("cross delete", status)
        assert a.delete(route).status_code==204
        assert len(a.get(projects).json())==2 and len(b.get(projects).json())==3
        print("PASS isolated file reads and deletions")
        doc = Document()
        doc.add_paragraph("Проверка загрузки проекта MMA")
        f = io.BytesIO()
        doc.save(f)
        r=a.post(projects+"/preview",files={"files":("test.docx",f.getvalue())})
        assert r.status_code==200 and "MMA" in r.text, r.status_code
        assert a.get("/api/v1/pitchdeck/status").json()["model_installed"]
        assert a.get("/api/v2/research/independent/options").json()["enabled"]
        assert a.get("/openapi.json").status_code==404
        for client in (a,b):
            assert client.post("/access/logout", json={}).status_code==204
            assert client.get(projects).status_code==401
        print("PASS DOCX upload, Qwen4 status, tools, revoked sessions")


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--live",action="store_true")
    parser.add_argument("credentials",type=Path)
    args=parser.parse_args()
    with route(args.live) as conn:
        run(conn,args.credentials)
