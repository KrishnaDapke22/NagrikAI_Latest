import math
from typing import Dict, Any, List, Optional, Tuple
from sqlalchemy.orm import Session
from sqlalchemy import func
from backend.app.models.complaint import Complaint
from backend.app.models.user import User
from backend.app.models.department import Department
from backend.app.services.department_service import CATEGORY_TO_DEPT_MAP

# Municipal Coordinates Bounding Box (Pune & Pimpri-Chinchwad Municipal Region)
# Lat: 18.4200 to 18.6600 (~26 km N-S)
# Lng: 73.7200 to 73.9600 (~25 km E-W)
BOUNDS = {
    "min_lat": 18.4200,
    "max_lat": 18.6600,
    "min_lng": 73.7200,
    "max_lng": 73.9600,
}

GRID_ROWS = 4
GRID_COLS = 4

# Zone Mapping for grid coordinates
def get_zone_name_for_grid(row: int, col: int) -> str:
    if row < 2 and col < 2:
        return "North-West Zone (Hinjawadi - Pimpri)"
    elif row < 2 and col >= 2:
        return "North-East Zone (Bhosari - Dighi)"
    elif row >= 2 and col < 2:
        return "South-West Zone (Kothrud - Baner)"
    else:
        return "Central & East Zone (Shivajinagar - Hadapsar)"

def get_grid_cell_for_coordinates(lat: Optional[float], lng: Optional[float]) -> Tuple[str, str]:
    """
    Computes unique Grid Cell ID (e.g. CELL-R2-C3) and Zone Name from GPS latitude & longitude.
    """
    if lat is None or lng is None:
        return ("CELL-R1-C1", "Central & East Zone (Shivajinagar - Hadapsar)")

    # Clamp coordinates to bounds
    clamped_lat = max(BOUNDS["min_lat"], min(BOUNDS["max_lat"], lat))
    clamped_lng = max(BOUNDS["min_lng"], min(BOUNDS["max_lng"], lng))

    lat_step = (BOUNDS["max_lat"] - BOUNDS["min_lat"]) / GRID_ROWS
    lng_step = (BOUNDS["max_lng"] - BOUNDS["min_lng"]) / GRID_COLS

    row = int((clamped_lat - BOUNDS["min_lat"]) / lat_step)
    col = int((clamped_lng - BOUNDS["min_lng"]) / lng_step)

    # Invert row so row 0 is top (North)
    row = max(0, min(GRID_ROWS - 1, (GRID_ROWS - 1) - row))
    col = max(0, min(GRID_COLS - 1, col))

    cell_id = f"CELL-R{row+1}-C{col+1}"
    zone_name = get_zone_name_for_grid(row, col)
    return cell_id, zone_name

def get_all_grid_cells_metadata() -> List[Dict[str, Any]]:
    """
    Returns spatial geometry bounding polygons for each cell in the 4x4 municipal grid.
    """
    lat_step = (BOUNDS["max_lat"] - BOUNDS["min_lat"]) / GRID_ROWS
    lng_step = (BOUNDS["max_lng"] - BOUNDS["min_lng"]) / GRID_COLS

    cells = []
    for r in range(GRID_ROWS):
        for c in range(GRID_COLS):
            # Inverted row coordinate
            actual_row = (GRID_ROWS - 1) - r
            cell_min_lat = round(BOUNDS["min_lat"] + actual_row * lat_step, 4)
            cell_max_lat = round(cell_min_lat + lat_step, 4)
            cell_min_lng = round(BOUNDS["min_lng"] + c * lng_step, 4)
            cell_max_lng = round(cell_min_lng + lng_step, 4)
            center_lat = round((cell_min_lat + cell_max_lat) / 2.0, 4)
            center_lng = round((cell_min_lng + cell_max_lng) / 2.0, 4)

            cell_id = f"CELL-R{r+1}-C{c+1}"
            zone_name = get_zone_name_for_grid(r, c)

            cells.append({
                "cell_id": cell_id,
                "row": r + 1,
                "col": c + 1,
                "zone_name": zone_name,
                "lat_min": cell_min_lat,
                "lat_max": cell_max_lat,
                "lng_min": cell_min_lng,
                "lng_max": cell_max_lng,
                "bounds": [
                    [cell_min_lat, cell_min_lng], # SW
                    [cell_max_lat, cell_min_lng], # NW
                    [cell_max_lat, cell_max_lng], # NE
                    [cell_min_lat, cell_max_lng], # SE
                ],
                "center": [center_lat, center_lng]
            })
    return cells

def calculate_grid_and_zone_analytics(db: Session) -> Dict[str, Any]:
    """
    Aggregates database complaints across grid cells and zones.
    Calculates RED / ORANGE / GREEN cell status, workload distribution, and hotspot metrics.
    """
    cells_meta = get_all_grid_cells_metadata()
    complaints = db.query(Complaint).filter(Complaint.is_flagged_spam == False).all()

    # Pre-index cell data
    cell_data_map: Dict[str, Dict[str, Any]] = {}
    for cm in cells_meta:
        cid = cm["cell_id"]
        cell_data_map[cid] = {
            "cell_id": cid,
            "row": cm["row"],
            "col": cm["col"],
            "zone_name": cm["zone_name"],
            "lat_min": cm["lat_min"],
            "lat_max": cm["lat_max"],
            "lng_min": cm["lng_min"],
            "lng_max": cm["lng_max"],
            "bounds": cm["bounds"],
            "center": cm["center"],
            "total_complaints": 0,
            "active_complaints": 0,
            "pending_count": 0,      # OPEN or REOPENED
            "in_progress_count": 0,  # IN_PROGRESS
            "resolved_count": 0,     # RESOLVED
            "critical_count": 0,
            "categories": {},
            "top_categories": [],
            "primary_department": "General Administration",
            "status": "GREEN",
            "status_color": "GREEN", # RED, ORANGE, GREEN
            "status_label": "Healthy / Low Grievance",
            "avg_resolution_days": 0.0,
            "assigned_officer_count": 0
        }

    # Aggregate complaints
    for c in complaints:
        cid = c.grid_cell_id
        if not cid or cid not in cell_data_map:
            cid, _ = get_grid_cell_for_coordinates(c.latitude, c.longitude)

        if cid in cell_data_map:
            cd = cell_data_map[cid]
            cd["total_complaints"] += 1
            if c.status in ["OPEN", "REOPENED"]:
                cd["pending_count"] += 1
                cd["active_complaints"] += 1
            elif c.status == "IN_PROGRESS":
                cd["in_progress_count"] += 1
                cd["active_complaints"] += 1
            elif c.status == "RESOLVED":
                cd["resolved_count"] += 1

            if c.priority == "CRITICAL" or c.severity == "CRITICAL":
                cd["critical_count"] += 1

            cat = c.category or "Other Civic Issues"
            cd["categories"][cat] = cd["categories"].get(cat, 0) + 1

    # Determine status color and dominant domain for each cell
    for cid, cd in cell_data_map.items():
        pending = cd["pending_count"]
        in_prog = cd["in_progress_count"]
        crit = cd["critical_count"]

        if crit >= 2 or pending >= 4:
            cd["status"] = "RED"
            cd["status_color"] = "RED"
            cd["status_label"] = "Urgent Backlog / High Alert"
        elif pending > 0 or in_prog > 0:
            cd["status"] = "ORANGE"
            cd["status_color"] = "ORANGE"
            cd["status_label"] = "Active Investigation & Repairs"
        else:
            cd["status"] = "GREEN"
            cd["status_color"] = "GREEN"
            cd["status_label"] = "Stabilized / All Resolved"

        sorted_cats = sorted(cd["categories"].items(), key=lambda x: x[1], reverse=True)
        cd["top_categories"] = [cat for cat, _ in sorted_cats[:3]]
        if sorted_cats:
            cd["primary_department"] = CATEGORY_TO_DEPT_MAP.get(sorted_cats[0][0], "General Administration")

    # Zone-level aggregation
    zone_map: Dict[str, Dict[str, Any]] = {}
    for cd in cell_data_map.values():
        zname = cd["zone_name"]
        if zname not in zone_map:
            zone_map[zname] = {
                "zone_name": zname,
                "total_complaints": 0,
                "total_active_complaints": 0,
                "pending_count": 0,
                "in_progress_count": 0,
                "resolved_count": 0,
                "critical_count": 0,
                "cells_count": 0,
                "categories": {},
                "dominant_category": "None",
                "status": "GREEN",
                "hotspot_cells": []
            }
        zm = zone_map[zname]
        zm["total_complaints"] += cd["total_complaints"]
        zm["total_active_complaints"] += cd["active_complaints"]
        zm["pending_count"] += cd["pending_count"]
        zm["in_progress_count"] += cd["in_progress_count"]
        zm["resolved_count"] += cd["resolved_count"]
        zm["critical_count"] += cd["critical_count"]
        zm["cells_count"] += 1
        if cd["status_color"] == "RED":
            zm["hotspot_cells"].append(cd["cell_id"])

        for cat, cnt in cd["categories"].items():
            zm["categories"][cat] = zm["categories"].get(cat, 0) + cnt

    for zm in zone_map.values():
        if zm["categories"]:
            zm["dominant_category"] = max(zm["categories"].items(), key=lambda x: x[1])[0]
        if len(zm["hotspot_cells"]) >= 1 or zm["pending_count"] >= 8:
            zm["status"] = "RED"
        elif zm["total_active_complaints"] > 0:
            zm["status"] = "ORANGE"
        else:
            zm["status"] = "GREEN"

    return {
        "grid_cells": list(cell_data_map.values()),
        "zones": list(zone_map.values()),
        "total_cells": len(cells_meta),
        "total_active_complaints": sum(c["active_complaints"] for c in cell_data_map.values()),
        "red_cells_count": sum(1 for c in cell_data_map.values() if c["status_color"] == "RED"),
        "orange_cells_count": sum(1 for c in cell_data_map.values() if c["status_color"] == "ORANGE"),
        "green_cells_count": sum(1 for c in cell_data_map.values() if c["status_color"] == "GREEN"),
    }

def calculate_officer_assignment_recommendations(db: Session) -> List[Dict[str, Any]]:
    """
    Computes an intelligent officer workload distribution recommendation across 4x4 grid cells.
    Returns officer-level balancing targets and matching unassigned complaints.
    """
    officers = db.query(User).filter(User.role == "OFFICER").all()
    if not officers:
        return []

    grid_data = calculate_grid_and_zone_analytics(db)
    cells = grid_data["grid_cells"]

    recommendations = []
    for o in officers:
        dept_id = o.department_id
        dept_name = o.department.name if o.department else "General Administration"

        # Count active workload assigned directly to officer, or in their department if unassigned
        assigned_cnt = db.query(Complaint).filter(
            Complaint.assigned_officer_id == o.id,
            Complaint.status.in_(["OPEN", "IN_PROGRESS", "REOPENED"])
        ).count()
        dept_pending_cnt = db.query(Complaint).filter(
            Complaint.department_id == dept_id,
            Complaint.status.in_(["OPEN", "REOPENED"])
        ).count() if dept_id else 0
        current_load = assigned_cnt if assigned_cnt > 0 else dept_pending_cnt

        # Find highest-priority cell matching this officer's department (or overall highest pending cell)
        matching_cells = [
            c for c in cells
            if c["primary_department"] == dept_name and c["pending_count"] > 0
        ]
        if not matching_cells:
            matching_cells = [c for c in cells if c["pending_count"] > 0]
        if not matching_cells:
            matching_cells = cells

        matching_cells.sort(key=lambda c: (c["critical_count"], c["pending_count"]), reverse=True)
        target_cell = matching_cells[0]

        # Pick top unassigned open complaint in officer's department if any
        top_comp_query = db.query(Complaint).filter(
            Complaint.status.in_(["OPEN", "REOPENED"]),
            Complaint.assigned_officer_id.is_(None),
            Complaint.is_flagged_spam == False
        )
        if dept_id:
            dept_comp = top_comp_query.filter(Complaint.department_id == dept_id).order_by(Complaint.created_at.desc()).first()
        else:
            dept_comp = None
        if not dept_comp:
            dept_comp = top_comp_query.order_by(Complaint.created_at.desc()).first()

        reason = (
            f"Deploy to {target_cell['cell_id']} ({target_cell['pending_count']} pending, "
            f"{target_cell['critical_count']} critical) matching {dept_name}."
        )

        recommendations.append({
            "officer_id": o.id,
            "officer_name": o.name,
            "email": o.email,
            "department_id": dept_id,
            "department_name": dept_name,
            "current_workload": current_load,
            "recommended_zone": target_cell["zone_name"],
            "recommended_cell": target_cell["cell_id"],
            "pending_in_recommended": target_cell["pending_count"],
            "reason": reason,
            "complaint_id": dept_comp.id if dept_comp else None,
            "title": dept_comp.title if dept_comp else None,
            "priority": dept_comp.priority if dept_comp else None,
        })

    recommendations.sort(key=lambda r: r["pending_in_recommended"], reverse=True)
    return recommendations
