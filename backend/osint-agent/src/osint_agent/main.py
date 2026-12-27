"""FastAPI application entry point."""

import asyncio
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from osint_agent import event_log
from osint_agent.api.companies import router as companies_router
from osint_agent.api.counterparties import router as counterparties_router
from osint_agent.api.deals import router as deals_router
from osint_agent.api.documents import router as documents_router
from osint_agent.api.graph import router as graph_router
from osint_agent.api.knowledge import router as knowledge_router
from osint_agent.api.market import router as market_router
from osint_agent.api.materials import router as materials_router
from osint_agent.api.persons import router as persons_router
from osint_agent.api.pitchdeck import router as pitchdeck_router
from osint_agent.api.research import router as research_router
from osint_agent.api.workspace import router as workspace_router
from osint_agent.config import settings
from osint_agent.utils import get_logger, setup_logging
from osint_agent.utils.cache import cache

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Application lifespan: startup and shutdown."""
    # Startup
    setup_logging(settings.log_level, settings.log_format)
    logger.info("starting", app=settings.app_name, env=settings.app_env)

    # Export .env keys into os.environ so Yandex/OpenAlex providers can see them
    try:
        from osint_agent.knowledge.env import apply_knowledge_env
        applied = apply_knowledge_env()
        logger.info("knowledge_env_applied", keys=sorted(applied.keys()))
    except Exception as e:  # noqa: BLE001
        logger.warning("knowledge_env_failed", error=str(e))

    # Connect to Redis
    try:
        await cache.connect()
        logger.info("redis_connected")
    except Exception as e:
        logger.warning("redis_connection_failed", error=str(e))

    from osint_agent.api.pitchdeck import resume_checks, resume_reports

    writer = app.state.audit_writer
    processing = getattr(app.state, "processing", None)
    if writer:
        writer.start()
    try:
        with event_log.recovery(writer):
            if processing is not None:
                processing.start()
            else:
                funds = getattr(app.state, "funds", None)
                if funds is None or funds.admin:
                    resume_checks()
                    if not app.state.standalone_registry:
                        resume_reports()
                if funds:
                    funds.resume()
        yield
    finally:
        if processing is not None:
            await processing.close()
        if writer:
            await asyncio.to_thread(writer.close)
        await cache.disconnect()
        logger.info("shutdown")


def create_app(*, legacy=False, audit_dsn=None, audit_key=None) -> FastAPI:
    """The workspace uses company registries only from a startup document session."""
    app = FastAPI(
        title="OSINT Agent",
        description="OSINT Agent for MacroMind Analytics — automated Pre-Due Diligence",
        version="0.3.0",
        lifespan=lifespan,
    )

    # CORS — allow frontend dev server
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:5174",
            "http://localhost:5173",
            "http://localhost:3000",
            "http://127.0.0.1:5174",
            "http://127.0.0.1:5173",
            "http://127.0.0.1:3000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    dsn = audit_dsn or os.getenv("MMA_AUDIT_DATABASE_URL")
    app.state.audit_writer = event_log.EventWriter(dsn) if dsn else None
    if dsn:
        app.add_middleware(event_log.AuditMiddleware, writer=app.state.audit_writer, key=audit_key)
    app.state.standalone_registry = legacy
    if legacy:
        app.include_router(graph_router)
        app.include_router(counterparties_router)
        app.include_router(persons_router)
        app.include_router(companies_router)
    private = [pitchdeck_router]
    app.state.funds = None
    if not legacy:
        private.append(deals_router)
        if os.getenv("MMA_DOCUMENTS_D1_ROOT") or os.getenv("MMA_DOCUMENTS_PRIVATE_ROOT"):
            from osint_agent.api import committee, quarter_reports, sample_forms

            private.extend([quarter_reports.router, sample_forms.router, committee.router])
    # Register static deal routes before the generic /projects/{key} lookup.
    private.extend([workspace_router, documents_router, materials_router, research_router])
    if not legacy and os.getenv("MMA_FUND_DIRECTORY"):
        from osint_agent.api import organization, transfers

        app.state.funds = organization.configured()
        transfers.initialize(app.state.funds)
        app.add_middleware(transfers.WriteGate, directory=app.state.funds)
        app.include_router(organization.router)
        app.include_router(transfers.router)
        for router in private:
            app.include_router(
                router, prefix="/funds/{fund_id}", dependencies=[Depends(organization.select)]
            )
    # Existing unassigned documents and integrations remain owner-only.
    if app.state.funds is None or app.state.funds.admin:
        app.include_router(market_router)
        app.include_router(knowledge_router)
        for router in private:
            app.include_router(router)
    app.add_api_route("/health", health, methods=["GET"])
    app.add_api_route("/", root, methods=["GET"])
    return app


async def health():
    """Health check endpoint."""
    return {"status": "ok", "service": "osint-agent"}


async def root():
    """Root endpoint."""
    return {
        "service": "osint-agent",
        "version": "0.1.0",
        "docs": "/docs",
    }


# Compatibility entry point for the original development UI on port 5174.
app = create_app(legacy=True)
# @app.post("/api/v1/osint/check")
# async def start_check(request: OSINTRequest):
#     ...


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "osint_agent.main:app",
        host="0.0.0.0",
        port=settings.app_port,
        reload=settings.app_debug,
    )
