import os
from fastapi import FastAPI, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.database.session import engine, Base, SessionLocal, ensure_schema_columns, get_db
from backend.app.services.department_service import seed_default_departments
import backend.app.models  # Register all models
from backend.app.models.complaint import Complaint
from backend.app.models.resolution import Resolution
from backend.app.models.feedback import Feedback

from backend.app.api.auth import router as auth_router
from backend.app.api.complaints import router as complaints_router
from backend.app.api.officer import router as officer_router
from backend.app.api.admin import router as admin_router
from backend.app.api.ai import router as ai_router
from backend.app.api.departments import router as departments_router
from backend.app.api.uploads import router as uploads_router
from backend.app.api.notifications import router as notifications_router
from backend.app.api.incidents import router as incidents_router

# Initialize database schema and safe migrations
Base.metadata.create_all(bind=engine)
ensure_schema_columns()

# Seed default departments on start
db = SessionLocal()
try:
    seed_default_departments(db)
finally:
    db.close()

app = FastAPI(
    title="NagrikAI API",
    description="NagrikAI – Your Voice. Your City. Our Responsibility. Intelligent Civic Grievance Management Platform",
    version="2.0.0"
)

# CORS configuration (restricted to explicit trusted origins)
_raw_origins = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173"
)
ALLOWED_ORIGINS = [o.strip() for o in _raw_origins.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)

# Mount uploads static folder
uploads_dir = os.path.join(os.path.dirname(__file__), "..", "..", "uploads")
os.makedirs(uploads_dir, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=uploads_dir), name="uploads")

# Include Routers
app.include_router(auth_router, prefix="/api")
app.include_router(complaints_router, prefix="/api")
app.include_router(officer_router, prefix="/api")
app.include_router(admin_router, prefix="/api")
app.include_router(ai_router, prefix="/api")
app.include_router(departments_router, prefix="/api")
app.include_router(uploads_router, prefix="/api")
app.include_router(notifications_router, prefix="/api")
app.include_router(incidents_router, prefix="/api")

@app.get("/api/health")
def health_check():
    return {
        "status": "healthy",
        "platform": "NagrikAI",
        "tagline": "Your Voice. Your City. Our Responsibility.",
        "version": "2.0.0"
    }

@app.get("/api/public/stats")
def get_public_platform_stats(db: Session = Depends(get_db)):
    """Non-sensitive aggregate public metrics for the landing page."""
    total = db.query(Complaint).filter(Complaint.is_flagged_spam == False).count()
    resolved = db.query(Complaint).filter(Complaint.status == "RESOLVED", Complaint.is_flagged_spam == False).count()
    avg_res = db.query(func.avg(Resolution.actual_resolution_days)).scalar()
    avg_res_val = round(float(avg_res), 1) if avg_res is not None else 0.0

    resolved_rows = db.query(Resolution).all()
    if resolved_rows:
        compliant = sum(
            1 for r in resolved_rows
            if r.actual_resolution_days is not None and r.complaint and r.actual_resolution_days <= (r.complaint.predicted_resolution_days or 3.0)
        )
        sla_rate = round((compliant / len(resolved_rows)) * 100.0, 1)
    else:
        sla_rate = 0.0

    feedback_rows = db.query(Feedback).all()
    if feedback_rows:
        satisfied = sum(1 for fb in feedback_rows if fb.is_satisfied or fb.rating >= 4)
        satisfaction_rate = round((satisfied / len(feedback_rows)) * 100.0)
    else:
        satisfaction_rate = 0

    return {
        "total_complaints": total,
        "resolved_complaints": resolved,
        "avg_resolution_days": avg_res_val,
        "sla_compliance_rate": sla_rate,
        "satisfaction_rate": satisfaction_rate,
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.app.main:app", host="0.0.0.0", port=8000, reload=True)
