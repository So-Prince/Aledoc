from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.database import Base, engine
from app import models  # noqa: F401 - registers model metadata
from app.routers.auth import router as auth_router

app = FastAPI(
    title=settings.app_name,
    version="2.0.0",
    description="AleDoc secure backend foundation. Development prototype; not yet approved for clinical deployment.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(auth_router)


@app.on_event("startup")
def create_development_tables():
    # Temporary bootstrap for local development only.
    # Replace with Alembic migrations before a shared/pilot deployment.
    Base.metadata.create_all(bind=engine)


@app.get("/health", tags=["system"])
def health():
    return {"status": "ok", "service": "aledoc-api", "version": "2.0.0"}
