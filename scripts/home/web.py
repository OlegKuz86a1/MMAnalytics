"""Private, same-origin home instance. Only listen on loopback behind SSH."""
from pathlib import Path
import os

from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, PlainTextResponse
from starlette.staticfiles import StaticFiles
from osint_agent.main import create_app

app = create_app()

front = Path(os.environ["MMA_STATIC_DIR"])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1","localhost"])

@app.middleware("http")
async def local_only(request,call_next):
    if (request.headers.get("origin") not in (None,str(request.base_url).rstrip("/"))
            or request.headers.get("sec-fetch-site") == "cross-site"):
        return PlainTextResponse("Forbidden",status_code=403)
    if request.url.path == "/":
        return FileResponse(front/"index.html",headers={"Cache-Control":"no-store"})
    return await call_next(request)

app.mount("/", StaticFiles(directory=front), name="frontend")

