from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth_routes import router as auth_router
from app.api.website_routes import router as website_router
from app.config import settings
from app.db import Base, engine

@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Development convenience. Production uses Alembic migrations.
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(title="SKY API", version="0.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)
app.include_router(auth_router)
app.include_router(website_router)


@app.get("/api/health")
def health():
    return {"status": "ok"}
