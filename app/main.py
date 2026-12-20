from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from sqlalchemy import create_engine

from app.api.routes import router
from app.api.service import StatsService
from app.config.loader import load_public_config
from app.config.schema import AppConfig, DataSourceConfig, RootConfig
from app.providers.opentelemetry.receiver import router as telemetry_router
from app.providers.organisation.provider import OrganisationProvider
from app.providers.registry import create_provider_registry
from app.settings import load_settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    app.state.settings = settings

    if settings.config_path.exists():
        public_config = load_public_config(settings.config_path)
    else:
        public_config = RootConfig(
            app=AppConfig(username=settings.username),
            data_source=DataSourceConfig(provider=settings.selected_provider),
        )
    public_config.app.username = settings.username
    public_config.data_source.provider = settings.selected_provider
    app.state.public_config = public_config
    app.state.public_config_loaded = settings.config_path.exists()
    provider = create_provider_registry(
        public_config.data_source.personal_billing,
        public_config.data_source.organisation,
        public_config.data_source.opentelemetry,
    ).create(settings)
    engine = create_engine(settings.database_url, connect_args={"check_same_thread": False})
    app.state.provider = provider
    identity = {"username": settings.username.casefold()}
    if isinstance(provider, OrganisationProvider):
        identity.update(scope=provider.scope, target=provider.target.casefold())
    app.state.stats_service = StatsService(
        engine, settings, public_config, provider.get_capabilities(), identity
    )
    try:
        yield
    finally:
        app.state.stats_service.close()
        engine.dispose()
        await provider.aclose()


def create_app() -> FastAPI:
    application = FastAPI(
        title="Copilot Stats",
        version="0.2.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    @application.middleware("http")
    async def security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; sandbox"
        )
        return response

    application.include_router(router)
    application.include_router(telemetry_router)
    return application


app = create_app()
