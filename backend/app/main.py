
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.routers.auth import router as auth_router
from app.routers.hospitals import router as hospitals_router
from app.routers.referrals import router as referrals_router
from app.routers.notifications import router as notifications_router
from app.routers.departments import router as departments_router
from app.routers.encounters import router as encounters_router
from app.routers.service_request_config import router as service_request_config_router
from app.routers.service_requests import router as service_requests_router
from app.routers.medical_records import router as medical_records_router
from app.routers.clinical_modules import router as clinical_modules_router
from app.routers.finance import router as finance_router


app = FastAPI(
    title=settings.app_name,
    version="3.1.0",
    description=(
        "AleDoc secure backend foundation. "
        "Development prototype with department clinical modules and hospital finance; not approved for clinical deployment."
    ),
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(auth_router)
app.include_router(hospitals_router)
app.include_router(referrals_router)
app.include_router(notifications_router)
app.include_router(departments_router)
app.include_router(encounters_router)
app.include_router(service_request_config_router)
app.include_router(service_requests_router)
app.include_router(medical_records_router)
app.include_router(clinical_modules_router)
app.include_router(finance_router)


@app.get("/health", tags=["system"])
def health():
    return {
        "status": "ok",
        "service": "aledoc-api",
        "version": "3.1.0",
    }
