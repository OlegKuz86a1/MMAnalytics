"""Public entrance for the MMA workbench. Run one dispatcher under systemd."""
import asyncio
import contextlib
import os
import time
from pathlib import Path

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from access import PROJECTS, Store
from portal_settings import domain
from workers import CapacityError, HERE, Pool

COOKIE = "__Host-mma"
WRITES = {"POST", "PUT", "DELETE", "PATCH"}
BASE = "/api/v1/pitchdeck/"
MAX_BODY = 62 * 1024**2


def error(status, text):
    return JSONResponse({"detail": text}, status_code=status)


def create(base=None, front=None, clock=time.time):
    trusted_origin = "https://" + domain()
    base = base or Path(os.environ["PORTAL_DATA"])
    front = front or HERE / "front"
    sessions = Store(base, clock)
    pool = Pool(sessions)
    hashes = asyncio.Semaphore(2)

    async def cleaner():
        while True:
            try:
                await pool.reap()
            except OSError:
                # A failed directory deletion remains in SQLite and is retried.
                print("Workspace cleanup needs retry", flush=True)
            await asyncio.sleep(30)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(cleaner())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            await pool.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None,
                  redirect_slashes=False)
    app.state.pool = pool
    app.state.sessions = sessions

    @app.middleware("http")
    async def gate(request, call_next):
        origin = request.headers.get("origin")
        site = request.headers.get("sec-fetch-site", "")
        if (origin not in (None, trusted_origin) or
                (site not in ("", "same-origin", "none") and request.url.path != "/") or
                (request.method in WRITES and origin != trusted_origin)):
            return error(403, "Откройте приложение с основного адреса.")
        limit = 2048 if request.url.path.startswith("/access/") else MAX_BODY
        if request.method in WRITES:
            length = request.headers.get("content-length", "0")
            if ("transfer-encoding" in request.headers or not length.isdecimal()
                    or len(length) > 10 or int(length) > limit):
                return error(413, "Проверьте размер запроса.")
        request.state.client = request.headers.get("x-mma-client", "local")
        request.state.token = request.cookies.get(COOKIE, "")
        request.state.session = sessions.lookup(request.state.token)
        response = await call_next(request)
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.api_route("/", methods=["GET", "HEAD"])
    async def home():
        html = (front / "index.html").read_text().replace("<html ", '<html data-portal="1" ', 1)
        return HTMLResponse(html)

    app.mount("/assets", StaticFiles(directory=front / "assets"), name="assets")

    def info(row):
        return dict(mode="member" if row["owner"] else "demo", name=row["owner"],
                    expires=row["deadline"], ttl=max(1,int(row["deadline"]-clock())), tag=row["tag"],
                    remaining=None if row["owner"] else PROJECTS - row["uploads"])

    @app.get("/access/session")
    async def session(request: Request):
        row = request.state.session
        return info(row) if row else {"mode": "anonymous"}

    def login(request, name=None):
        token, deadline = sessions.issue(name)
        sessions.logout(request.state.token)
        response = JSONResponse(info(sessions.lookup(token)))
        response.set_cookie(COOKIE, token, max_age=deadline-int(clock()), path="/",
                            secure=True, httponly=True, samesite="lax")
        return response

    @app.post("/access/demo")
    async def demo(request: Request):
        if request.state.session:
            return info(request.state.session)
        if not sessions.allow("join", request.state.client, 12, 3600):
            return error(429, "Слишком много новых демосессий. Повторите через час.")
        return login(request)

    @app.post("/access/login")
    async def sign_in(request: Request):
        if not sessions.allow("login", request.state.client, 10, 300):
            return error(429, "Много попыток входа. Повторите через пять минут.")
        try:
            payload = await request.json()
            name, password = payload["name"], payload["password"]
            if not isinstance(name, str) or not isinstance(password, str):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return error(400, "Введите логин и пароль.")
        async with hashes:
            if not await asyncio.to_thread(sessions.verify, name, password):
                return error(401, "Проверьте логин и пароль.")
        return login(request, name)

    @app.post("/access/logout")
    async def logout(request: Request):
        sessions.logout(request.state.token)
        response = Response(status_code=204)
        response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax")
        return response

    @app.api_route("/api/{rest:path}", methods=["GET", "HEAD", *WRITES])
    async def api(request: Request, rest: str):
        path = "/api/" + rest
        if ((path != "/api/v2/research" and not path.startswith((BASE, "/api/v2/research/"))) or
                any(s in (".", "..", "") for s in rest.split("/")) or
                any(c in path for c in ("\\", "?", "#", "%", "\0"))):
            return error(404, "Раздел недоступен.")
        row = request.state.session
        if not row:
            return error(401, "Срок входа истёк. Войдите снова.")
        tag = request.headers.get("x-mma-session")
        if (request.method in WRITES or tag is not None) and tag != row["tag"]:
            return error(409, "Вы сменили рабочее пространство. Обновите страницу.")
        guest = row["owner"] is None
        new_project = request.method == "POST" and path in (BASE+"projects", BASE+"analyses")
        if guest and request.method in WRITES:
            if not sessions.allow("write", row["id"], 80, 3600):
                return error(429, "Лимит действий в демо исчерпан. Повторите через час.")
            if path.endswith(("/auto", "/verify", "/report", "/rivals", "/comparison",
                              "/independent/start", "/memo")):
                if not sessions.allow("research", row["id"], 6, 86400):
                    return error(429, "Лимит повторных исследований в демо исчерпан.")
            if new_project:
                if not sessions.reserve(row["id"]):
                    return error(429, "В демо можно проверить два своих проекта за 24 часа.")
                if not sessions.allow("start", request.state.client, 10, 86400):
                    sessions.refund(row["id"])
                    return error(429, "Дневной лимит запусков исчерпан.")
        headers = {key: value for key, value in request.headers.items()
                   if key in {"content-type", "content-length", "accept", "range"}}
        if request.method not in WRITES:
            headers.pop("content-length", None)
        url = httpx.URL(path=path, query=request.scope["query_string"])
        reserved = guest and new_project
        try:
            async with pool.lease(row) as client:
                # No replay of a write on timeout; the worker may already have scheduled it.
                content = request.stream() if int(headers.get("content-length", 0)) else None
                reserved = False
                result = await client.request(request.method, url, headers=headers, content=content)
                if guest and new_project and result.is_error:
                    sessions.refund(row["id"])
                if row["deadline"] <= clock() or not sessions.lookup(request.state.token):
                    return error(401, "Срок входа истёк.")
                if result.is_redirect:
                    return error(404, "Адрес недоступен.")
                out = {k: v for k, v in result.headers.items()
                       if k in {"content-type", "content-disposition", "content-range", "accept-ranges"}}
                return Response(result.content, status_code=result.status_code, headers=out)
        except (CapacityError, OSError, httpx.HTTPError):
            return error(503, "Рабочее пространство пока недоступно. Повторите через минуту.")
        finally:
            if reserved:
                sessions.refund(row["id"])

    return app
