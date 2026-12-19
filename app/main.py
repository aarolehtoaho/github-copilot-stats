from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.routes import router
from app.config.loader import load_public_config
from app.settings import load_settings


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = load_settings()
    app.state.settings = settings

    if settings.config_path.exists():
        public_config = load_public_config(settings.config_path)
        app.state.public_config = public_config

    yield


app = FastAPI(
    title="Copilot Stats",
    version="0.2.0",
    lifespan=lifespan,
)
app.include_router(router)
