from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import router
from app.config import settings
from app.logging_config import configure_logging


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield


configure_logging(settings.log_level)
app = FastAPI(title="ViralClub AI", lifespan=lifespan)
app.include_router(router)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}
