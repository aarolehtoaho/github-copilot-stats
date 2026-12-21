from hashlib import sha256

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError

from app.api.schemas import PublicConfigResponse

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/config", response_model=PublicConfigResponse)
def public_config(request: Request, response: Response) -> PublicConfigResponse:
    response.headers["Cache-Control"] = "no-store"
    return PublicConfigResponse.model_validate(request.app.state.public_config)


@router.get("/ready")
def ready(request: Request):
    settings = request.app.state.settings
    selected_provider = settings.data_provider.value
    available = True
    collection = {}
    try:
        collection = request.app.state.stats_service.check_database()
    except (SQLAlchemyError, ValueError):
        available = False
    return JSONResponse(
        {
            "status": "ready" if available else "not_ready",
            "provider": selected_provider,
            "database_configured": bool(settings.database_url),
            "database_ready": available,
            "public_config_loaded": request.app.state.public_config_loaded,
            "collection": collection,
        },
        status_code=200 if available else 503,
    )


def public_response(request: Request, username: str, *, json: bool = False):
    settings = request.app.state.settings
    if username.casefold() != settings.github_username.casefold():
        raise HTTPException(404, "Not found")
    if json and not request.app.state.public_config.api.public_json.enabled:
        raise HTTPException(404, "Not found")
    try:
        stats, svg = request.app.state.stats_service.get()
    except (SQLAlchemyError, ValueError):
        raise HTTPException(503, "Statistics unavailable") from None
    body = stats.model_dump_json() if json else svg
    etag = '"' + sha256(body.encode()).hexdigest() + '"'
    headers = {"ETag": etag, "Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"}
    candidates = [
        value.strip().removeprefix("W/")
        for value in request.headers.get("if-none-match", "").split(",")
    ]
    if etag in candidates or "*" in candidates:
        return Response(status_code=304, headers=headers)
    return Response(
        body, media_type="application/json" if json else "image/svg+xml", headers=headers
    )


@router.get("/api/{username}")
def statistics(request: Request, username: str):
    return public_response(request, username, json=True)


@router.get("/{username}")
@router.get("/{username}.svg")
def card(request: Request, username: str):
    return public_response(request, username)
