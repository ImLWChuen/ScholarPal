from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.endpoints.admin_reviews import router as admin_reviews_router
from app.api.v1.endpoints.admin_sources import router as admin_sources_router
from app.api.v1.endpoints.applications import router as applications_router
from app.api.v1.endpoints.auth import router as auth_router
from app.api.v1.endpoints.chat import router as chat_router
from app.api.v1.endpoints.comparisons import router as comparisons_router
from app.api.v1.endpoints.eligibility import router as eligibility_router
from app.api.v1.endpoints.health import router as health_router
from app.api.v1.endpoints.ingestion import admin_retrievals_router
from app.api.v1.endpoints.ingestion import router as ingestion_router
from app.api.v1.endpoints.internal_scheduler import router as internal_scheduler_router
from app.api.v1.endpoints.interviews import router as interviews_router
from app.api.v1.endpoints.notifications import router as notifications_router
from app.api.v1.endpoints.offers import router as offers_router
from app.api.v1.endpoints.profile_changes import router as profile_changes_router
from app.api.v1.endpoints.profiles import router as profiles_router
from app.api.v1.endpoints.reminders import router as reminders_router
from app.api.v1.endpoints.reports import router as reports_router
from app.api.v1.endpoints.scholarships import router as scholarships_router
from app.api.v1.endpoints.tasks import router as tasks_router

api_router = APIRouter()
api_router.include_router(health_router, prefix="", tags=["Health"])
api_router.include_router(auth_router, prefix="/auth", tags=["Authentication"])
api_router.include_router(profiles_router, prefix="/profiles", tags=["Profiles"])
api_router.include_router(profiles_router, prefix="/profile", tags=["Profiles"])
api_router.include_router(scholarships_router, prefix="/scholarships", tags=["Scholarships"])
api_router.include_router(eligibility_router, prefix="/eligibility", tags=["Eligibility"])
api_router.include_router(chat_router, prefix="/chat", tags=["Chat"])
api_router.include_router(
    profile_changes_router,
    prefix="/eligibility/profile-changes",
    tags=["Profile Change Proposals"],
)
api_router.include_router(applications_router, prefix="/applications", tags=["Applications"])
api_router.include_router(tasks_router, prefix="/tasks", tags=["Tasks"])
api_router.include_router(interviews_router, prefix="/interviews", tags=["Interviews"])
api_router.include_router(offers_router, prefix="/offers", tags=["Offers"])
api_router.include_router(comparisons_router, prefix="/comparisons", tags=["Comparisons"])
api_router.include_router(notifications_router, prefix="/notifications", tags=["Notifications"])
api_router.include_router(reminders_router, prefix="/reminders", tags=["Reminders"])
api_router.include_router(reports_router, prefix="/reports", tags=["Support Reports"])
api_router.include_router(ingestion_router, prefix="/ingestion", tags=["Ingestion"])
api_router.include_router(
    internal_scheduler_router, prefix="/internal/scheduler", tags=["Internal Scheduler"]
)
api_router.include_router(admin_reviews_router, prefix="/admin/reviews", tags=["Admin Reviews"])
api_router.include_router(admin_sources_router, prefix="/admin/sources", tags=["Admin Sources"])
api_router.include_router(
    admin_retrievals_router, prefix="/admin/retrievals", tags=["Admin Retrievals"]
)
