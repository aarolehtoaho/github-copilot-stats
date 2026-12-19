from fastapi import APIRouter, Request

router = APIRouter()


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(request: Request) -> dict[str, object]:
    settings = request.app.state.settings
    public_config = getattr(request.app.state, "public_config", None)
    selected_provider = settings.data_provider.value
    return {
        "status": "ready",
        "provider": selected_provider,
        "database_configured": bool(settings.database_url),
        "public_config_loaded": public_config is not None,
    }
