import os
import io
import csv
import joblib
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import List, Dict, Any, Optional

from backend.app.database.session import get_db
from backend.app.models.complaint import Complaint
from backend.app.models.incident import Incident
from backend.app.models.similar_complaint import SimilarComplaint
from backend.app.models.department import Department
from backend.app.models.user import User
from backend.app.models.audit_log import AuditLog
from backend.app.models.resolution import Resolution
from backend.app.models.notification import Notification
from backend.app.models.community import CommunitySupport, CommunityComment
from backend.app.models.ai_analysis import AIAnalysis
from backend.app.models.feedback import Feedback
from backend.app.schemas.admin import AnalyticsOverview, KPIStats, CategoryCount, DepartmentWorkload, PriorityCount, TimeTrendPoint, ClusterPoint
from backend.app.schemas.audit_log import AuditLogResponse
from backend.app.schemas.auth import AdminUserCreate, AdminUserUpdate, AdminUserResponse
from backend.app.auth.dependencies import require_roles
from backend.app.auth.security import hash_password
from backend.app.services.escalation_service import run_sla_escalation_checks
from backend.app.services.grid_service import calculate_grid_and_zone_analytics, calculate_officer_assignment_recommendations
from backend.app.services.audit_service import log_audit
from backend.app.services.notification_service import create_notification
from backend.app.services.spam_service import evaluate_spam_risk
from backend.app.database.session import utc_now
from ml.inference.clustering import cluster_complaints

router = APIRouter(prefix="/admin", tags=["Admin Analytics"])

@router.get("/analytics", response_model=AnalyticsOverview)
def get_analytics_overview(
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    # Total counts
    total = db.query(Complaint).count()
    open_c = db.query(Complaint).filter(Complaint.status == "OPEN").count()
    in_prog = db.query(Complaint).filter(Complaint.status == "IN_PROGRESS").count()
    resolved = db.query(Complaint).filter(Complaint.status == "RESOLVED").count()
    critical = db.query(Complaint).filter(Complaint.priority == "CRITICAL").count()
    high = db.query(Complaint).filter(Complaint.priority == "HIGH").count()

    # Average resolution days from resolutions
    avg_res = db.query(func.avg(Resolution.actual_resolution_days)).scalar()
    avg_res = round(float(avg_res), 2) if avg_res is not None else 0.0

    escalated_c = db.query(Complaint).filter(Complaint.is_escalated == True).count()
    reopened_c = db.query(Complaint).filter(Complaint.status == "REOPENED").count()
    active_inc = db.query(Incident).filter(Incident.status.in_(["OPEN", "IN_PROGRESS"])).count()

    # Calculate real SLA compliance: actual_resolution_days <= predicted_resolution_days
    resolved_complaints = db.query(Resolution).all()
    if resolved_complaints:
        compliant_count = sum(1 for r in resolved_complaints if r.actual_resolution_days is not None and r.complaint and r.actual_resolution_days <= (r.complaint.predicted_resolution_days or 3.0))
        sla_rate = round((compliant_count / len(resolved_complaints)) * 100.0, 1)
    else:
        sla_rate = 0.0

    kpi = KPIStats(
        total_complaints=total,
        open_complaints=open_c,
        in_progress_complaints=in_prog,
        resolved_complaints=resolved,
        critical_priority_complaints=critical,
        high_priority_complaints=high,
        avg_resolution_days=avg_res,
        sla_compliance_rate=sla_rate,
        escalated_complaints=escalated_c,
        reopened_complaints=reopened_c,
        active_incidents=active_inc
    )

    # Category distribution
    cat_rows = db.query(Complaint.category, func.count(Complaint.id)).group_by(Complaint.category).all()
    cat_dist = [CategoryCount(category=r[0] or "General", count=r[1]) for r in cat_rows]

    # Department workloads
    departments = db.query(Department).all()
    dept_workloads = []
    for d in departments:
        d_total = db.query(Complaint).filter(Complaint.department_id == d.id).count()
        d_open = db.query(Complaint).filter(Complaint.department_id == d.id, Complaint.status.in_(["OPEN", "IN_PROGRESS"])).count()
        d_resolved = db.query(Complaint).filter(Complaint.department_id == d.id, Complaint.status == "RESOLVED").count()
        
        # Avg resolution days for this department
        d_res = db.query(func.avg(Resolution.actual_resolution_days)).join(Complaint).filter(Complaint.department_id == d.id).scalar() or 2.0
        
        dept_workloads.append(DepartmentWorkload(
            department_id=d.id,
            department_name=d.name,
            total=d_total,
            open=d_open,
            resolved=d_resolved,
            avg_resolution_days=round(float(d_res), 2)
        ))

    # Priority distribution
    pri_rows = db.query(Complaint.priority, func.count(Complaint.id)).group_by(Complaint.priority).all()
    pri_dist = [PriorityCount(priority=r[0] or "MEDIUM", count=r[1]) for r in pri_rows]

    # Time trend (group by date)
    trend_rows = db.query(
        func.date(Complaint.created_at),
        func.count(Complaint.id)
    ).group_by(func.date(Complaint.created_at)).order_by(func.date(Complaint.created_at).desc()).limit(14).all()
    trend = [TimeTrendPoint(date=str(r[0]), count=r[1]) for r in reversed(trend_rows)]

    # Model metrics
    models_dir = os.path.join(os.path.dirname(__file__), "..", "..", "..", "models")
    model_metrics = {}
    metric_files = {
        "category": "category_metrics.joblib",
        "sentiment": "sentiment_metrics.joblib",
        "severity": "severity_metrics.joblib",
        "priority": "priority_metrics.joblib",
        "resolution_time": "resolution_metrics.joblib"
    }
    for k, fn in metric_files.items():
        fp = os.path.join(models_dir, fn)
        if os.path.exists(fp):
            try:
                model_metrics[k] = joblib.load(fp)
            except Exception:
                pass

    # Unsupervised Clusters
    all_complaints = db.query(Complaint).limit(100).all()
    c_list = [{"title": c.title, "description": c.description, "category": c.category} for c in all_complaints]
    cluster_results = cluster_complaints(c_list, n_clusters=min(5, max(2, len(c_list)//4))) if len(c_list) >= 4 else []
    cluster_points = [
        ClusterPoint(
            cluster_id=cl["cluster_id"],
            cluster_name=cl["cluster_name"],
            size=cl["size"],
            sample_complaints=cl["sample_complaints"],
            dominant_category=cl["dominant_category"]
        )
        for cl in cluster_results
    ]

    return AnalyticsOverview(
        kpis=kpi,
        category_distribution=cat_dist,
        department_workloads=dept_workloads,
        priority_distribution=pri_dist,
        complaints_trend=trend,
        clusters=cluster_points,
        model_metrics=model_metrics
    )

@router.get("/grid-zones")
def get_grid_and_zone_metrics(
    current_user: User = Depends(require_roles(["ADMIN", "OFFICER"])),
    db: Session = Depends(get_db)
):
    """
    Municipal Grid Mapping: Computes color-coded grid cells, zone boundaries,
    and grievance workload heatmaps across the municipality.
    """
    return calculate_grid_and_zone_analytics(db)

@router.get("/assignment-recommendations")
def get_assignment_recommendations(
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    """
    Zone-based workload assignment recommendation engine.
    Computes optimal squad assignment based on queue size, specialization, and zone distance.
    """
    return calculate_officer_assignment_recommendations(db)

@router.get("/spam-queue")
def get_spam_moderation_queue(
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    """
    Spam & fraud moderation queue.
    """
    flagged = db.query(Complaint).filter(Complaint.is_flagged_spam == True).order_by(Complaint.created_at.desc()).all()
    results = []
    for c in flagged:
        _, flags, _ = evaluate_spam_risk(
            db=db,
            citizen_id=c.citizen_id,
            title=c.title,
            description=c.description,
            latitude=c.latitude,
            longitude=c.longitude,
        )
        results.append({
            "id": c.id,
            "title": c.title,
            "description": c.description,
            "citizen_id": c.citizen_id,
            "spam_risk_score": c.spam_risk_score,
            "spam_reason": "; ".join(flags) if flags else "Flagged by automated anti-spam risk threshold.",
            "category": c.category,
            "created_at": c.created_at.isoformat()
        })
    return results

@router.post("/spam-queue/{complaint_id}/moderate")
def moderate_spam_item(
    complaint_id: int,
    payload: dict,
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    action = str(payload.get("action", "")).upper().strip()
    if action not in ("APPROVE", "REJECT"):
        raise HTTPException(status_code=400, detail="Action must be 'APPROVE' or 'REJECT'.")

    complaint = db.query(Complaint).filter(Complaint.id == complaint_id).first()
    if not complaint:
        raise HTTPException(status_code=404, detail="Complaint not found")

    if action == "APPROVE":
        complaint.is_flagged_spam = False
        complaint.spam_risk_score = 0.1
    else:
        complaint.is_flagged_spam = False
        complaint.status = "REJECTED"
        complaint.is_public = False

    complaint.updated_at = utc_now()
    db.commit()

    log_audit(
        db=db,
        complaint_id=complaint.id,
        user_id=current_user.id,
        action=f"SPAM_MODERATION_{action}",
        field_name="is_flagged_spam",
        old_value="True",
        new_value=action
    )
    return {"message": f"Complaint #{complaint_id} moderated with action {action}."}

@router.get("/export-csv")
def export_complaints_csv(
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    """
    Exports authorized grievance records and analytics summary to CSV format.
    """
    complaints = db.query(Complaint).order_by(Complaint.id.asc()).all()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Complaint ID",
        "Reference Number",
        "Title",
        "Category",
        "Subcategory",
        "Priority",
        "Status",
        "Grid Cell",
        "Zone",
        "Location",
        "Affected Count",
        "Created At",
        "Resolved At"
    ])

    for c in complaints:
        writer.writerow([
            c.id,
            f"NAGRIK-{str(c.id).zfill(5)}",
            c.title,
            c.category or "General",
            c.subcategory or "N/A",
            c.priority,
            c.status,
            c.grid_cell_id or "CELL-R1-C1",
            c.zone_name or "Central Zone",
            c.location_text or "N/A",
            c.affected_count or 1,
            c.created_at.isoformat() if c.created_at else "",
            c.resolved_at.isoformat() if c.resolved_at else ""
        ])

    csv_data = output.getvalue()
    return Response(
        content=csv_data,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=nagrikai_grievances_export.csv"}
    )

@router.post("/reset-demo-data")
def reset_demo_database(
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    """
    Safe demo environment reset: clears sample complaints/resolutions while preserving users,
    then re-seeds the 160 baseline civic complaints and interactions.
    """
    from scripts.seed_database import seed
    try:
        db.query(Notification).delete()
        db.query(CommunitySupport).delete()
        db.query(CommunityComment).delete()
        db.query(SimilarComplaint).delete()
        db.query(AIAnalysis).delete()
        db.query(Resolution).delete()
        db.query(Feedback).delete()
        db.query(AuditLog).delete()
        db.query(Complaint).delete()
        db.query(Incident).delete()
        db.commit()

        seed()
        return {"message": "Demo environment successfully reset and seeded with 160 civic records."}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Failed to reset demo data: {str(e)}")

@router.get("/users", response_model=List[AdminUserResponse])
def list_users_admin(
    role: Optional[str] = None,
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    """Lists all platform users (Citizens, Officers, Admins) for Admin user management."""
    query = db.query(User)
    if role:
        query = query.filter(User.role == role.upper())
    users = query.order_by(User.id.asc()).all()
    results = []
    for u in users:
        active_cases = 0
        if u.role == "OFFICER":
            active_cases = db.query(Complaint).filter(
                Complaint.assigned_officer_id == u.id,
                Complaint.status.in_(["OPEN", "IN_PROGRESS", "REOPENED"])
            ).count()
        results.append({
            "id": u.id,
            "name": u.name,
            "email": u.email,
            "role": u.role,
            "phone": u.phone,
            "avatar_url": u.avatar_url,
            "is_verified": bool(u.is_verified),
            "protect_identity_default": bool(u.protect_identity_default),
            "department_id": u.department_id,
            "department_name": u.department.name if u.department else None,
            "active_assigned_cases": active_cases,
            "created_at": u.created_at,
        })
    return results

@router.post("/users", response_model=AdminUserResponse, status_code=201)
def create_user_admin(
    user_in: AdminUserCreate,
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    """Admin-only provisioning endpoint for Officer, Admin, or Citizen accounts."""
    clean_email = user_in.email.lower().strip()
    if db.query(User).filter(User.email == clean_email).first():
        raise HTTPException(status_code=400, detail="An account with this email address already exists.")

    role = (user_in.role or "OFFICER").upper().strip()
    if role not in ("CITIZEN", "OFFICER", "ADMIN"):
        raise HTTPException(status_code=400, detail="Role must be CITIZEN, OFFICER, or ADMIN.")

    dept_name = None
    if user_in.department_id is not None:
        dept = db.query(Department).filter(Department.id == user_in.department_id).first()
        if not dept:
            raise HTTPException(status_code=404, detail="Selected department does not exist.")
        dept_name = dept.name

    user = User(
        name=user_in.name.strip(),
        email=clean_email,
        password_hash=hash_password(user_in.password),
        phone=user_in.phone.strip() if user_in.phone else None,
        role=role,
        is_verified=True,
        protect_identity_default=bool(user_in.protect_identity_default),
        department_id=user_in.department_id if role == "OFFICER" else None,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "phone": user.phone,
        "avatar_url": user.avatar_url,
        "is_verified": bool(user.is_verified),
        "protect_identity_default": bool(user.protect_identity_default),
        "department_id": user.department_id,
        "department_name": dept_name if role == "OFFICER" else None,
        "active_assigned_cases": 0,
        "created_at": user.created_at,
    }

@router.patch("/users/{user_id}", response_model=AdminUserResponse)
def update_user_admin(
    user_id: int,
    user_in: AdminUserUpdate,
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    """Admin-only endpoint to update user role, department assignment, or verification status."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    if user_in.name is not None:
        user.name = user_in.name.strip()
    if user_in.phone is not None:
        user.phone = user_in.phone.strip()
    if user_in.role is not None:
        new_role = user_in.role.upper().strip()
        if new_role not in ("CITIZEN", "OFFICER", "ADMIN"):
            raise HTTPException(status_code=400, detail="Role must be CITIZEN, OFFICER, or ADMIN.")
        user.role = new_role
    if user_in.department_id is not None:
        dept = db.query(Department).filter(Department.id == user_in.department_id).first()
        if not dept:
            raise HTTPException(status_code=404, detail="Department not found.")
        user.department_id = user_in.department_id
    if user_in.is_verified is not None:
        user.is_verified = user_in.is_verified

    user.updated_at = utc_now()
    db.commit()
    db.refresh(user)

    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role,
        "phone": user.phone,
        "avatar_url": user.avatar_url,
        "is_verified": bool(user.is_verified),
        "protect_identity_default": bool(user.protect_identity_default),
        "department_id": user.department_id,
        "department_name": user.department.name if user.department else None,
        "active_assigned_cases": db.query(Complaint).filter(
            Complaint.assigned_officer_id == user.id,
            Complaint.status.in_(["OPEN", "IN_PROGRESS", "REOPENED"])
        ).count() if user.role == "OFFICER" else 0,
        "created_at": user.created_at,
    }

@router.post("/complaints/{complaint_id}/assign")
def assign_complaint_to_officer(
    complaint_id: int,
    payload: dict,
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    """Assigns a complaint directly to a municipal officer and logs the assignment."""
    officer_id = payload.get("officer_id")
    if not officer_id:
        raise HTTPException(status_code=400, detail="officer_id is required.")

    complaint = db.query(Complaint).filter(Complaint.id == complaint_id).first()
    if not complaint:
        raise HTTPException(status_code=404, detail="Complaint not found.")

    officer = db.query(User).filter(User.id == int(officer_id), User.role.in_(["OFFICER", "ADMIN"])).first()
    if not officer:
        raise HTTPException(status_code=404, detail="Target officer not found.")

    old_officer = str(complaint.assigned_officer_id) if complaint.assigned_officer_id else None
    complaint.assigned_officer_id = officer.id
    if officer.department_id and not complaint.department_id:
        complaint.department_id = officer.department_id
    complaint.updated_at = utc_now()
    db.commit()

    ref_id = f"NAGRIK-2026-{str(complaint.id).zfill(5)}"
    log_audit(
        db=db,
        complaint_id=complaint.id,
        user_id=current_user.id,
        action="OFFICER_ASSIGNED",
        field_name="assigned_officer_id",
        old_value=old_officer,
        new_value=f"{officer.id} ({officer.name})"
    )

    create_notification(
        db=db,
        user_id=officer.id,
        title=f"Case Assigned: {ref_id}",
        message=f"Administrator {current_user.name} assigned grievance '{complaint.title}' to you.",
        event_type="ASSIGNED",
        complaint_id=complaint.id
    )

    return {
        "message": f"Complaint {ref_id} assigned to {officer.name}.",
        "complaint_id": complaint.id,
        "assigned_officer_id": officer.id,
        "assigned_officer_name": officer.name
    }

@router.get("/map")
def get_map_markers(
    current_user: User = Depends(require_roles(["ADMIN", "OFFICER"])),
    db: Session = Depends(get_db)
):
    complaints = db.query(Complaint).filter(Complaint.latitude.isnot(None), Complaint.longitude.isnot(None)).limit(300).all()
    return [
        {
            "id": c.id,
            "title": c.title,
            "category": c.category,
            "subcategory": c.subcategory,
            "priority": c.priority,
            "severity": c.severity,
            "status": c.status,
            "latitude": c.latitude,
            "longitude": c.longitude,
            "location_text": c.location_text,
            "grid_cell_id": c.grid_cell_id,
            "zone_name": c.zone_name,
            "department": c.department.name if c.department else "General",
            "duplicate_count": c.duplicate_count
        }
        for c in complaints
    ]

@router.get("/audit-logs", response_model=List[AuditLogResponse])
def get_audit_logs(
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    logs = db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(100).all()
    res = []
    for l in logs:
        res.append({
            "id": l.id,
            "user_id": l.user_id,
            "user_name": l.user.name if l.user else "System",
            "complaint_id": l.complaint_id,
            "action": l.action,
            "field_name": l.field_name,
            "old_value": l.old_value,
            "new_value": l.new_value,
            "created_at": l.created_at
        })
    return res

@router.delete("/complaints/{complaint_id}")
def delete_complaint(
    complaint_id: int,
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    complaint = db.query(Complaint).filter(Complaint.id == complaint_id).first()
    if not complaint:
        raise HTTPException(status_code=404, detail="Complaint not found")

    db.query(SimilarComplaint).filter(
        (SimilarComplaint.complaint_id == complaint_id) |
        (SimilarComplaint.similar_complaint_id == complaint_id)
    ).delete(synchronize_session=False)

    db.delete(complaint)
    db.commit()

    return {"message": f"Complaint NAGRIK-{str(complaint_id).zfill(5)} permanently deleted by Admin."}

@router.post("/escalations/check")
def trigger_escalation_check(
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    result = run_sla_escalation_checks(db)
    return result
