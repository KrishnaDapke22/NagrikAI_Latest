from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import List

from backend.app.database.session import get_db
from backend.app.models.department import Department
from backend.app.models.user import User
from backend.app.schemas.department import DepartmentResponse, DepartmentCreate, DepartmentUpdate
from backend.app.auth.dependencies import require_roles
from backend.app.services.department_service import STANDARD_CATEGORIES

router = APIRouter(prefix="/departments", tags=["Departments"])

@router.get("", response_model=List[DepartmentResponse])
def list_departments(db: Session = Depends(get_db)):
    return db.query(Department).order_by(Department.id.asc()).all()

@router.post("", response_model=DepartmentResponse, status_code=status.HTTP_201_CREATED)
def create_department(
    dept_in: DepartmentCreate,
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    clean_name = dept_in.name.strip()
    existing = db.query(Department).filter(Department.name.ilike(clean_name)).first()
    if existing:
        raise HTTPException(status_code=400, detail="Department with this name already exists.")
    dept = Department(
        name=clean_name,
        description=dept_in.description.strip() if dept_in.description else None,
        contact=dept_in.contact.strip() if dept_in.contact else None,
    )
    db.add(dept)
    db.commit()
    db.refresh(dept)
    return dept

@router.put("/{department_id}", response_model=DepartmentResponse)
def update_department(
    department_id: int,
    dept_in: DepartmentUpdate,
    current_user: User = Depends(require_roles(["ADMIN"])),
    db: Session = Depends(get_db)
):
    dept = db.query(Department).filter(Department.id == department_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="Department not found.")
    if dept_in.name is not None:
        dept.name = dept_in.name.strip()
    if dept_in.description is not None:
        dept.description = dept_in.description.strip()
    if dept_in.contact is not None:
        dept.contact = dept_in.contact.strip()
    db.commit()
    db.refresh(dept)
    return dept

@router.get("/categories")
def list_categories():
    """
    Returns the 10 standard NagrikAI civic grievance categories, subcategories, and SLA targets.
    """
    return {
        "categories": [
            {
                "name": name,
                "department": data["department"],
                "subcategories": data["subcategories"],
                "sla_hours": data["sla_hours"]
            }
            for name, data in STANDARD_CATEGORIES.items()
        ]
    }
