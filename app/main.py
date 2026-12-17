from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from psycopg_pool import ConnectionPool

from app.auth import (
    CredentialStore,
    Principal,
    require_feed_principal,
    require_reader_principal,
)
from app.config import Settings, load_settings
from app.db import create_pool
from app.models import AnswerRequest, AnswerResponse, EventRequest, EventResponse
from app.service import (
    ConflictError,
    UnsupportedQuestionError,
    answer_question,
    ingest_event,
)

logger = logging.getLogger(__name__)


def create_app(
    *,
    settings: Settings | None = None,
    pool: ConnectionPool | None = None,
    credential_store: CredentialStore | None = None,
) -> FastAPI:
    resolved_settings = settings or load_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        logging.basicConfig(
            level=getattr(logging, resolved_settings.log_level, logging.INFO),
            format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        )
        owns_pool = pool is None
        active_pool = pool
        if active_pool is None:
            if not resolved_settings.database_url:
                raise RuntimeError("DATABASE_URL must be configured")
            active_pool = create_pool(
                resolved_settings.database_url,
                min_size=resolved_settings.db_pool_min_size,
                max_size=resolved_settings.db_pool_max_size,
            )

        active_store = credential_store or CredentialStore.from_settings(
            json_str=resolved_settings.auth_credentials_json,
            file_path=resolved_settings.auth_credentials_file,
        )

        app.state.pool = active_pool
        app.state.credential_store = active_store
        app.state.settings = resolved_settings
        try:
            yield
        finally:
            if owns_pool and active_pool is not None:
                active_pool.close()

    app = FastAPI(
        title="Synq Procurement Payment Terms Service",
        version="0.1.0",
        lifespan=lifespan,
    )

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    def readyz(request: Request) -> JSONResponse:
        db_pool: ConnectionPool = request.app.state.pool
        try:
            with db_pool.connection() as conn:
                with conn.transaction():
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            SELECT version
                            FROM schema_migrations
                            ORDER BY version DESC
                            LIMIT 1
                            """
                        )
                        row = cur.fetchone()
        except Exception as exc:
            logger.warning("Readiness check failed: %s", type(exc).__name__)
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "not_ready", "error": type(exc).__name__},
            )

        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "status": "ready",
                "database": "ok",
                "latest_migration": row[0] if row else None,
            },
        )

    @app.post("/events", response_model=EventResponse, status_code=status.HTTP_200_OK)
    def post_events(
        event: EventRequest,
        request: Request,
        principal: Principal = Depends(require_feed_principal),
    ) -> EventResponse:
        db_pool: ConnectionPool = request.app.state.pool
        try:
            with db_pool.connection() as conn:
                result = ingest_event(
                    conn,
                    company_id=principal.company_id,
                    event=event,
                )
        except ConflictError as exc:
            logger.info(
                "Event conflict company=%s identity=%s event_id=%s document_id=%s revision=%s",
                principal.company_id,
                principal.identity,
                event.event_id,
                event.document_id,
                event.revision,
            )
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=str(exc),
            ) from exc

        logger.info(
            "Event processed company=%s identity=%s event_id=%s document_id=%s revision=%s outcome=%s",
            principal.company_id,
            principal.identity,
            result.event_id,
            result.document_id,
            result.revision,
            result.status,
        )
        return result

    @app.post("/answers", response_model=AnswerResponse, status_code=status.HTTP_200_OK)
    def post_answers(
        query: AnswerRequest,
        request: Request,
        principal: Principal = Depends(require_reader_principal),
    ) -> AnswerResponse:
        db_pool: ConnectionPool = request.app.state.pool
        if principal.visibility is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Reader visibility is not configured",
            )
        try:
            with db_pool.connection() as conn:
                result = answer_question(
                    conn,
                    company_id=principal.company_id,
                    reader_visibility=principal.visibility,
                    query=query,
                )
        except UnsupportedQuestionError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        logger.info(
            "Question answered company=%s identity=%s visibility=%s status=%s citations=%d",
            principal.company_id,
            principal.identity,
            principal.visibility,
            result.status,
            len(result.citations),
        )
        return result

    return app


def get_app() -> FastAPI:
    return create_app()


app = create_app()
