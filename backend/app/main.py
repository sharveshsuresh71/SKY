from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth_routes import router as auth_router
from app.api.org_routes import router as org_router
from app.api.website_routes import router as website_router
from app.api.assistant_routes import router as assistant_router
from app.config import settings


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Schema is managed by Alembic (`alembic upgrade head`), not created at startup.
    yield


app = FastAPI(title="SKY API", version="0.3.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)
app.include_router(auth_router)
app.include_router(website_router)
app.include_router(assistant_router)
app.include_router(org_router)


@app.get("/api/health")
def health():
    return {"status": "ok"}
