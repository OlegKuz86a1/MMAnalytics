"""Private ASGI worker. Only the dispatcher can reach the filesystem socket."""
import os
from pathlib import Path

from starlette.responses import Response

from osint_agent.api import documents, pitchdeck, research
from osint_agent.main import create_app

if os.environ["MMA_DEMO_SPACE"] == "1":
    from examples import seed

    seed(Path(os.environ["PITCHDECK_DATA_DIR"]))

backend = create_app()


async def app(scope, receive, send):
    if scope["type"] == "http":
        if scope["path"] == "/internal/idle":
            busy = bool(documents.busy or pitchdeck._tasks or research.tasks)
            return await Response(status_code=409 if busy else 204)(scope, receive, send)
        # Uvicorn reports None for a Unix-domain peer; this worker has no TCP listener.
        if scope.get("client") is None:
            scope = {**scope, "client": ("127.0.0.1", 0)}
    await backend(scope, receive, send)
