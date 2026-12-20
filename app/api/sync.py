"""Authenticated, bounded scheduled collection; never invoked by a public card read."""

import asyncio
from hashlib import sha256
from hmac import compare_digest

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.settings import ProviderId
from scripts.sync_once import sync

router = APIRouter()
COLLECTION_LOCK = 73824101


@router.get("/api/internal/sync")
async def scheduled_sync(request: Request):
    settings = request.app.state.settings
    secret = settings.cron_secret
    provided = request.headers.get("authorization", "")
    if (
        secret is None
        or not secret.get_secret_value()
        or not compare_digest(
            sha256(provided.encode()).digest(),
            sha256(("Bearer " + secret.get_secret_value()).encode()).digest(),
        )
    ):
        raise HTTPException(401, "Unauthorized")
    if settings.selected_provider == ProviderId.OPENTELEMETRY:
        return {"status": "event_driven"}
    engine = request.app.state.stats_service.engine
    if engine.dialect.name != "postgresql":
        raise HTTPException(503, "Scheduled collection requires PostgreSQL")
    try:
        # Transaction-scoped locks work with Neon's transaction-pooled connections.
        with engine.begin() as connection:
            if not connection.execute(
                text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": COLLECTION_LOCK}
            ).scalar_one():
                return JSONResponse(
                    {"status": "busy"}, status_code=409, headers={"Retry-After": "60"}
                )
            async with asyncio.timeout(240):
                status = await sync(force=False)
    except (SQLAlchemyError, TimeoutError):
        raise HTTPException(503, "Scheduled collection unavailable") from None
    return JSONResponse(
        {"status": "completed" if status == 0 else "partial" if status == 2 else "failed"},
        status_code=200 if status == 0 else 502 if status == 2 else 503,
    )
