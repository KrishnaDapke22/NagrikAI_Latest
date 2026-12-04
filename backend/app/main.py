import os
from fastapi import FastAPI, Depends, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func
from sqlalchemy.orm import Session

from backend.app.database.session import engine, Base, SessionLocal, ensure_schema_columns, get_db, PROJECT_ROOT
from backend.app.services.department_service import seed_default_departments
from backend.app.services.storage_service import storage_service
from backend.app.auth.security import hash_password
import backend.app.models  # Register all models
from backend.app.models.user import User
from backend.app.models.department import Department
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

# Seed default departments and baseline demo users (only if empty) on start
db = SessionLocal()
try:
    seed_default_departments(db)
    if db.query(User).count() == 0:
        dept_map = {d.name: d.id for d in db.query(Department).all()}
        default_users = [
            {"name": "Aarav Sharma (Citizen)", "email": "citizen@nagrikai.gov", "role": "CITIZEN", "password_hash": hash_password("citizen123"), "phone": "+91 98220 12345", "protect_identity_default": False, "department_id": None},
            {"name": "Priya Deshmukh (Officer)", "email": "officer@nagrikai.gov", "role": "OFFICER", "password_hash": hash_password("officer123"), "phone": "+91 98220 54321", "protect_identity_default": False, "department_id": dept_map.get("Electrical Department")},
            {"name": "Rajesh Kulkarni (Admin)", "email": "admin@nagrikai.gov", "role": "ADMIN", "password_hash": hash_password("admin123"), "phone": "+91 98220 99999", "protect_identity_default": False, "department_id": None},
            {"name": "Sunita Verma (Water Officer)", "email": "water.officer@nagrikai.gov", "role": "OFFICER", "password_hash": hash_password("officer123"), "phone": "+91 98220 33333", "protect_identity_default": False, "department_id": dept_map.get("Water Department")},
            {"name": "Vikas Patil (Road Officer)", "email": "road.officer@nagrikai.gov", "role": "OFFICER", "password_hash": hash_password("officer123"), "phone": "+91 98220 44444", "protect_identity_default": False, "department_id": dept_map.get("Road Maintenance")},
        ]
        for u_data in default_users:
            db.add(User(**u_data))
        db.commit()
finally:
    db.close()

app = FastAPI(
    title="NagrikAI API",
    description="NagrikAI – Your Voice. Your City. Our Responsibility. Intelligent Civic Grievance Management Platform",
    version="2.0.0"
)

# CORS configuration (restricted to explicit trusted origins, plus deployed APP_URL/SITE_URL)
_raw_origins = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:3000,http://127.0.0.1:3000,http://localhost:5173,http://127.0.0.1:5173"
)
_origin_candidates = [o.strip().rstrip("/") for o in _raw_origins.split(",") if o.strip() and o.strip() != "*"]
for _env_origin in (os.getenv("APP_URL"), os.getenv("SITE_URL")):
    if _env_origin:
        _clean = _env_origin.strip().rstrip("/")
        if _clean and _clean != "*" and _clean not in _origin_candidates:
            _origin_candidates.append(_clean)
ALLOWED_ORIGINS = _origin_candidates

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept"],
)

@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response

@app.get("/uploads/{filename}")
def serve_uploaded_media(filename: str):
    """Stream uploaded media or annotated YOLO outputs from S3 storage or local uploads fallback."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename or filename.startswith("."):
        raise HTTPException(status_code=400, detail="Invalid media filename.")
    result = storage_service.get_bytes(filename)
    if result is None:
        raise HTTPException(status_code=404, detail="Media file not found.")
    data, media_type = result
    return Response(
        content=data,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=86400"},
    )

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

# Serve built Vite SPA when frontend/dist exists (single-container production deployment)
FRONTEND_DIST_DIR = os.path.realpath(os.path.join(PROJECT_ROOT, "frontend", "dist"))
FRONTEND_ASSETS_DIR = os.path.join(FRONTEND_DIST_DIR, "assets")
if os.path.isdir(FRONTEND_ASSETS_DIR):
    app.mount("/assets", StaticFiles(directory=FRONTEND_ASSETS_DIR), name="spa-assets")

if os.path.isfile(os.path.join(FRONTEND_DIST_DIR, "index.html")):
    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        clean = (full_path or "").lstrip("/")
        if clean.startswith("api/") or clean == "api" or clean.startswith("uploads/") or clean == "uploads":
            raise HTTPException(status_code=404, detail="Not found")
        if clean and not any(part.startswith(".") for part in clean.split("/")):
            candidate = os.path.realpath(os.path.join(FRONTEND_DIST_DIR, clean))
            if candidate.startswith(FRONTEND_DIST_DIR + os.sep) and os.path.isfile(candidate):
                return FileResponse(candidate)
        return FileResponse(os.path.join(FRONTEND_DIST_DIR, "index.html"))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("backend.app.main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")), reload=True)
