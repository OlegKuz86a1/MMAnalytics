"""Private stdio adapter for one published project edition. No provider credentials needed."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from uuid import UUID

import httpx
from pydantic import Field

from .proof_tools import Results, Strict, Tools

ROLES = ("researcher", "analyst", "critic", "writer", "verifier")
VIEWS = {
    "documents.read": ("deck", "Выдержки из документов проекта с номерами страниц"),
    "registry.company": ("registry", "Реквизиты проверенной организации и источник"),
    "registry.finances": ("accounts", "Годовые показатели проверенной организации"),
    "market.sources": ("market", "Отраслевые публикации из отчёта"),
}


class Filter(Strict):
    query: str = Field(default="", max_length=180)
    limit: int = Field(default=6, ge=1, le=24)


@dataclass(frozen=True)
class Scope:
    project: UUID
    version: int
    role: str

    def __post_init__(self):
        if not isinstance(self.project, UUID) or self.version < 1 or self.role not in ROLES:
            raise ValueError("Invalid project scope")

    def definitions(self):
        tools = Tools([]).list_tools(self.role)
        if any(t["name"] == "evidence.search" for t in tools):
            tools += [
                dict(
                    name=name,
                    description=label,
                    inputSchema=Filter.model_json_schema(),
                    outputSchema=Results.model_json_schema(),
                    annotations={"readOnlyHint": True},
                )
                for name, (_, label) in VIEWS.items()
            ]
        return tools

    async def call(self, client, name, arguments):
        if name not in {t["name"] for t in self.definitions()}:
            raise PermissionError("tool denied")
        publications = name == "market.sources"
        if name in VIEWS:
            args = Filter.model_validate(arguments)
            arguments = dict(**args.model_dump(), kind=VIEWS[name][0])
            name = "evidence.search"
        # Revalidate the attachment set for every call, even in a long-lived session.
        response = await client.get(
            f"/api/v1/pitchdeck/projects/{self.project}/knowledge", params={"version": self.version}
        )
        response.raise_for_status()
        data = response.json()
        if data.get("version") != self.version:
            raise ValueError("edition changed")
        rows = data["evidence"]
        if publications:
            rows = [
                r
                for r in rows
                if r["kind"] == "market" or (r["kind"] == "web" and r["status"] == "publication")
            ]
            arguments["kind"] = "any"
        return {"items": Tools(rows).call(self.role, name, arguments)}


async def serve(scope):
    from mcp import types
    from mcp.server.lowlevel import Server
    from mcp.server.stdio import stdio_server

    server = Server("mma-project-evidence")

    @server.list_tools()
    async def tools():
        return [types.Tool(**d) for d in scope.definitions()]

    @server.call_tool()
    async def call(name, arguments):
        try:
            return await scope.call(client, name, arguments)
        except (ValueError, KeyError, PermissionError, httpx.HTTPError):
            raise ValueError("Инструмент, версия или параметры недоступны.") from None

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:15176", trust_env=False, follow_redirects=False, timeout=15
    ) as client:
        async with stdio_server() as (reader, writer):
            await server.run(reader, writer, server.create_initialization_options())


if __name__ == "__main__":
    import asyncio

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=UUID)
    parser.add_argument("--version", required=True, type=int)
    parser.add_argument("--role", required=True, choices=ROLES)
    asyncio.run(serve(Scope(**vars(parser.parse_args()))))
