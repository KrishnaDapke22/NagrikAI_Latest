import io
import uuid
import pytest
from PIL import Image
from fastapi.testclient import TestClient
from backend.app.main import app

client = TestClient(app)
_RUN_TAG = uuid.uuid4().hex[:6]

def _make_sample_jpeg_bytes() -> bytes:
    img = Image.new("RGB", (180, 180), color=(95, 92, 90))
    # Draw rough asphalt texture and a dark irregular pothole depression in lower half
    for y in range(85, 165):
        for x in range(35, 145):
            if (x + y) % 3 == 0:
                img.putpixel((x, y), (18, 18, 18))
            else:
                img.putpixel((x, y), (70, 68, 66))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()

def test_health():
    res = client.get("/api/health")
    assert res.status_code == 200
    assert res.json()["status"] == "healthy"

def test_login_citizen():
    res = client.post("/api/auth/login", json={
        "email": "citizen@civicai.gov",
        "password": "citizen123"
    })
    assert res.status_code == 200
    data = res.json()
    assert "access_token" in data
    assert data["user"]["role"] == "CITIZEN"

def test_login_officer():
    res = client.post("/api/auth/login", json={
        "email": "officer@civicai.gov",
        "password": "officer123"
    })
    assert res.status_code == 200
    data = res.json()
    assert data["user"]["role"] == "OFFICER"

def test_login_admin():
    res = client.post("/api/auth/login", json={
        "email": "admin@civicai.gov",
        "password": "admin123"
    })
    assert res.status_code == 200
    data = res.json()
    assert data["user"]["role"] == "ADMIN"

def test_ai_analyze_endpoint():
    res = client.post("/api/ai/analyze", json={
        "complaint": "The street light near my college has been off for 5 days and it is becoming unsafe at night."
    })
    assert res.status_code == 200
    data = res.json()
    assert data["category"] == "Electricity"
    assert data["subcategory"] == "Street Light"
    assert data["sentiment"] == "Concerned"
    assert data["priority"] in ["HIGH", "CRITICAL"]
    assert len(data["explanations"]) > 0
    assert data["recommendation"] is not None

def test_complaint_submission_workflow():
    # 1. Login citizen
    login_res = client.post("/api/auth/login", json={
        "email": "citizen@civicai.gov",
        "password": "citizen123"
    })
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 2. Submit complaint
    comp_res = client.post("/api/complaints", headers=headers, json={
        "title": f"Severe pothole near Wakad Bridge [{_RUN_TAG}]",
        "description": f"A deep crater pothole near Wakad Bridge is causing heavy traffic congestion and accidents. Ref {_RUN_TAG}.",
        "location_text": "Wakad Bridge",
        "category": "Roads"
    })
    assert comp_res.status_code == 200
    comp_data = comp_res.json()
    complaint_id = comp_data["id"]
    assert comp_data["category"] == "Roads"
    assert comp_data["status"] == "OPEN"
    assert comp_data["department_name"] == "Road Maintenance"

    # 3. Login officer
    off_login = client.post("/api/auth/login", json={
        "email": "officer@civicai.gov",
        "password": "officer123"
    })
    off_token = off_login.json()["access_token"]
    off_headers = {"Authorization": f"Bearer {off_token}"}

    # 4. Officer status update to IN_PROGRESS
    st_res = client.post(f"/api/officer/complaints/{complaint_id}/status?new_status=IN_PROGRESS", headers=off_headers)
    assert st_res.status_code == 200

    # 5. Officer human-in-the-loop override
    ov_res = client.post(f"/api/officer/complaints/{complaint_id}/override", headers=off_headers, json={
        "priority": "CRITICAL",
        "reason": "Safety hazard near bridge intersection"
    })
    assert ov_res.status_code == 200
    assert ov_res.json()["priority"] == "CRITICAL"

    # 6. Officer resolves complaint
    res_res = client.post(f"/api/officer/complaints/{complaint_id}/resolve", headers=off_headers, json={
        "action_taken": "Filled and compacted asphalt using vibratory roller.",
        "remarks": "Surface leveling verified flush."
    })
    assert res_res.status_code == 200

    # 7. Citizen submits feedback
    fb_res = client.post(f"/api/complaints/{complaint_id}/feedback", headers=headers, json={
        "rating": 5,
        "comment": "Super quick response and excellent patch work!",
        "is_satisfied": True
    })
    assert fb_res.status_code == 200
    assert fb_res.json()["rating"] == 5

def test_admin_analytics():
    admin_login = client.post("/api/auth/login", json={
        "email": "admin@civicai.gov",
        "password": "admin123"
    })
    admin_token = admin_login.json()["access_token"]
    admin_headers = {"Authorization": f"Bearer {admin_token}"}

    res = client.get("/api/admin/analytics", headers=admin_headers)
    assert res.status_code == 200
    data = res.json()
    assert data["kpis"]["total_complaints"] > 0
    assert len(data["category_distribution"]) > 0
    assert len(data["department_workloads"]) > 0
    assert "model_metrics" in data

def test_multilingual_ai_analysis():
    # 1. Test Hindi complaint
    hindi_res = client.post("/api/ai/analyze", json={
        "complaint": "हमारे इलाके में पानी की पाइपलाइन फूट गई है और बहुत जल व्यर्थ हो रहा है"
    })
    assert hindi_res.status_code == 200
    hindi_data = hindi_res.json()
    assert hindi_data["language"] == "Hindi"
    assert hindi_data["category"] == "Water"
    assert hindi_data["original_text"] is not None

    # 2. Test Marathi complaint
    marathi_res = client.post("/api/ai/analyze", json={
        "complaint": "रस्त्यावर खूप मोठा खड्डा पडला आहे आणि अपघात होण्याचा धोका आहे कृपया दुरुस्ती करा"
    })
    assert marathi_res.status_code == 200
    marathi_data = marathi_res.json()
    assert marathi_data["language"] == "Marathi"
    assert marathi_data["category"] == "Roads"
    assert marathi_data["priority"] in ["MEDIUM", "HIGH", "CRITICAL"]

def test_notifications_workflow():
    # Citizen login
    login_res = client.post("/api/auth/login", json={
        "email": "citizen@civicai.gov",
        "password": "citizen123"
    })
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Get notifications
    notif_res = client.get("/api/notifications", headers=headers)
    assert notif_res.status_code == 200
    data = notif_res.json()
    assert "notifications" in data
    assert "unread_count" in data

    # Mark all read
    read_all = client.post("/api/notifications/read-all", headers=headers)
    assert read_all.status_code == 200

def test_incident_management_workflow():
    # Officer login
    off_login = client.post("/api/auth/login", json={
        "email": "officer@civicai.gov",
        "password": "officer123"
    })
    token = off_login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 1. Create incident
    inc_res = client.post("/api/incidents", headers=headers, json={
        "title": "Substation Power Surge Cluster",
        "category": "Electricity",
        "priority": "HIGH",
        "location_text": "Shivajinagar Station",
        "latitude": 18.5314,
        "longitude": 73.8446
    })
    assert inc_res.status_code == 200
    inc_data = inc_res.json()
    inc_id = inc_data["id"]

    # 2. List incidents
    list_res = client.get("/api/incidents", headers=headers)
    assert list_res.status_code == 200
    assert any(i["id"] == inc_id for i in list_res.json())

def test_citizen_appeal_and_reopen_workflow():
    # Citizen login
    login_res = client.post("/api/auth/login", json={
        "email": "citizen@civicai.gov",
        "password": "citizen123"
    })
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Submit complaint
    comp_res = client.post("/api/complaints", headers=headers, json={
        "title": f"Foul smell from open garbage bin [{_RUN_TAG}]",
        "description": f"Garbage dump opposite school is overflowing with severe odor and fly infestation. Ref {_RUN_TAG}.",
        "location_text": "Shivajinagar Market",
        "category": "Sanitation"
    })
    assert comp_res.status_code == 200
    c_id = comp_res.json()["id"]

    # Officer resolves it
    off_login = client.post("/api/auth/login", json={
        "email": "officer@civicai.gov",
        "password": "officer123"
    })
    off_token = off_login.json()["access_token"]
    off_headers = {"Authorization": f"Bearer {off_token}"}

    client.post(f"/api/officer/complaints/{c_id}/resolve", headers=off_headers, json={
        "action_taken": "Waste clearing squad deployed and container disinfected.",
        "remarks": "Cleared fully."
    })

    # Citizen appeals & reopens
    reopen_res = client.post(f"/api/complaints/{c_id}/reopen", headers=headers, json={
        "reason": "Waste truck cleared only half the pile; garbage still overflowing."
    })
    assert reopen_res.status_code == 200
    reopen_data = reopen_res.json()
    assert reopen_data["status"] == "REOPENED"
    assert reopen_data["reopen_count"] == 1
    assert "half the pile" in reopen_data["appeal_reason"]

def test_image_relevance_and_upload_security():
    # Citizen login
    login_res = client.post("/api/auth/login", json={
        "email": "citizen@civicai.gov",
        "password": "citizen123"
    })
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # 1. Invalid file extension rejection
    bad_upload = client.post(
        "/api/uploads",
        headers=headers,
        files={"file": ("malicious.exe", b"fake binary executable content", "application/octet-stream")}
    )
    assert bad_upload.status_code == 400
    assert "not permitted" in bad_upload.json()["detail"]

    # 2. Upload real JPEG and evaluate image relevance
    jpeg_bytes = _make_sample_jpeg_bytes()
    good_upload = client.post(
        "/api/uploads",
        headers=headers,
        files={"file": ("pothole_sample.jpg", jpeg_bytes, "image/jpeg")}
    )
    assert good_upload.status_code == 200
    uploaded_url = good_upload.json()["url"]

    rel_res = client.post("/api/uploads/verify-relevance", headers=headers, json={
        "image_url": uploaded_url,
        "category": "Roads",
        "description": "Deep crater pothole causing vehicle tire punctures."
    })
    assert rel_res.status_code == 200
    rel_data = rel_res.json()
    assert rel_data["is_relevant"] is True
    assert rel_data["relevance_score"] > 0.70

    # 3. Path traversal rejection
    traversal_res = client.post("/api/uploads/detect-yolo", headers=headers, json={
        "image_url": "/uploads/../../backend/app/main.py",
        "category_hint": "Roads"
    })
    assert traversal_res.status_code == 400

def test_sla_escalation_engine():
    admin_login = client.post("/api/auth/login", json={
        "email": "admin@civicai.gov",
        "password": "admin123"
    })
    admin_token = admin_login.json()["access_token"]
    admin_headers = {"Authorization": f"Bearer {admin_token}"}

    res = client.post("/api/admin/escalations/check", headers=admin_headers)
    assert res.status_code == 200
    data = res.json()
    assert "scanned_count" in data
    assert "escalated_count" in data

def test_privacy_first_citizen_identity():
    # Register a clean temporary citizen for isolated privacy test (avoids cross-test burst rate-limit)
    priv_email = f"privacy_citizen_{_RUN_TAG}@example.com"
    client.post("/api/auth/register", json={
        "name": "Aarav Privacy Tester",
        "email": priv_email,
        "password": "password123"
    })
    login_res = client.post("/api/auth/login", json={
        "email": priv_email,
        "password": "password123"
    })
    c_token = login_res.json()["access_token"]
    c_headers = {"Authorization": f"Bearer {c_token}"}

    comp_res = client.post("/api/complaints", headers=c_headers, json={
        "title": f"Confidential sewer overflow concern [{_RUN_TAG}]",
        "description": f"Raw sewage overflowing near residential gate, reporting anonymously to avoid neighborhood confrontation. Ref {_RUN_TAG}.",
        "location_text": "Kothrud Ward 12",
        "category": "Drainage and Sanitation",
        "is_identity_protected": True
    })
    assert comp_res.status_code == 200
    c_id = comp_res.json()["id"]

    # 2. Officer views complaints - citizen personal information must be masked
    off_login = client.post("/api/auth/login", json={
        "email": "officer@nagrikai.gov",
        "password": "officer123"
    })
    off_token = off_login.json()["access_token"]
    off_headers = {"Authorization": f"Bearer {off_token}"}

    off_list = client.get("/api/officer/complaints?all_departments=true", headers=off_headers)
    assert off_list.status_code == 200
    matched = next((item for item in off_list.json() if item["id"] == c_id), None)
    assert matched is not None
    assert matched["is_identity_protected"] is True
    assert "Verified Citizen – Identity Protected" in matched["citizen_badge"]
    assert "Aarav Privacy Tester" not in matched["citizen_name"] # Officer must NOT see real name

    # 3. Admin authorized identity disclosure workflow with mandatory reason logging
    admin_login = client.post("/api/auth/login", json={
        "email": "admin@nagrikai.gov",
        "password": "admin123"
    })
    adm_token = admin_login.json()["access_token"]
    adm_headers = {"Authorization": f"Bearer {adm_token}"}

    reveal_res = client.post(
        f"/api/complaints/{c_id}/reveal-identity",
        headers=adm_headers,
        json={"reason": "Statutory health inspector safety audit requiring complainant contact."}
    )
    assert reveal_res.status_code == 200
    assert reveal_res.json()["audit_recorded"] is True
    assert "Aarav Privacy Tester" in reveal_res.json()["name"]

def test_yolo_civic_image_detection():
    # Citizen login
    login_res = client.post("/api/auth/login", json={
        "email": "citizen@nagrikai.gov",
        "password": "citizen123"
    })
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    up_res = client.post(
        "/api/uploads",
        headers=headers,
        files={"file": ("test_pothole.jpg", _make_sample_jpeg_bytes(), "image/jpeg")}
    )
    assert up_res.status_code == 200
    img_url = up_res.json()["url"]

    res = client.post("/api/uploads/detect-yolo", headers=headers, json={
        "image_url": img_url,
        "category_hint": "Roads and Infrastructure",
        "text_context": "Deep asphalt crater on bridge"
    })
    assert res.status_code == 200
    data = res.json()
    assert data["detected"] is True
    assert "pothole" in data["primary_class"]
    assert data["confidence"] > 0.70
    assert len(data["objects"]) > 0
    assert data["annotated_image_url"] is not None

def test_municipal_grid_zones_analytics():
    admin_login = client.post("/api/auth/login", json={
        "email": "admin@nagrikai.gov",
        "password": "admin123"
    })
    token = admin_login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    res = client.get("/api/admin/grid-zones", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert len(data["grid_cells"]) == 16 # 4x4 grid
    assert len(data["zones"]) > 0
    assert "red_cells_count" in data
    assert "total_active_complaints" in data

def test_nagrikai_community_feed_and_interactions():
    # 1. Citizen login & submit public complaint (isolated user to avoid burst rate-limit)
    comm_email = f"community_citizen_{_RUN_TAG}@example.com"
    client.post("/api/auth/register", json={
        "name": "Community Tester",
        "email": comm_email,
        "password": "password123"
    })
    login_res = client.post("/api/auth/login", json={
        "email": comm_email,
        "password": "password123"
    })
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    comp_res = client.post("/api/complaints", headers=headers, json={
        "title": f"Community Park swing broken [{_RUN_TAG}]",
        "description": f"Children's playground swing chain is snapped creating an injury risk. Ref {_RUN_TAG}.",
        "location_text": "Shivajinagar Garden",
        "category": "Parks and Public Spaces",
        "is_public": True
    })
    c_id = comp_res.json()["id"]

    # 2. Public community feed retrieval
    feed_res = client.get("/api/complaints/community")
    assert feed_res.status_code == 200
    assert any(c["id"] == c_id for c in feed_res.json())

    # 3. Community upvote / support toggle
    supp_res = client.post(f"/api/complaints/{c_id}/support", headers=headers)
    assert supp_res.status_code == 200
    assert supp_res.json()["supported"] is True

    # 4. Add official comment by officer
    off_login = client.post("/api/auth/login", json={
        "email": "officer@nagrikai.gov",
        "password": "officer123"
    })
    off_token = off_login.json()["access_token"]
    off_headers = {"Authorization": f"Bearer {off_token}"}

    cmt_res = client.post(f"/api/complaints/{c_id}/comments", headers=off_headers, json={
        "comment": "Park maintenance squad has barricaded the swing and replacement hardware is ordered."
    })
    assert cmt_res.status_code == 200
    assert cmt_res.json()["is_official_response"] is True

def test_public_registration_blocks_privileged_roles():
    # Attempting to self-register as ADMIN or OFFICER must be blocked (403)
    for bad_role in ["ADMIN", "OFFICER", "admin"]:
        res = client.post("/api/auth/register", json={
            "name": "Privilege Escalation Test",
            "email": f"privesc_{bad_role.lower()}@example.com",
            "password": "password123",
            "role": bad_role
        })
        assert res.status_code == 403

def test_password_recovery_safely_disabled():
    res1 = client.post("/api/auth/forgot-password", json={"email": "citizen@nagrikai.gov"})
    assert res1.status_code == 501
    res2 = client.post("/api/auth/reset-password", json={"email": "citizen@nagrikai.gov", "new_password": "hacked123"})
    assert res2.status_code == 501

def test_rbac_authorization_guards():
    # Unauthenticated blocked
    assert client.get("/api/complaints").status_code == 401
    assert client.get("/api/admin/analytics").status_code == 401

    # Citizen blocked from officer and admin routes
    c_tok = client.post("/api/auth/login", json={"email": "citizen@nagrikai.gov", "password": "citizen123"}).json()["access_token"]
    c_hdr = {"Authorization": f"Bearer {c_tok}"}
    assert client.get("/api/officer/complaints", headers=c_hdr).status_code == 403
    assert client.get("/api/admin/analytics", headers=c_hdr).status_code == 403
    assert client.get("/api/admin/users", headers=c_hdr).status_code == 403

    # Officer blocked from admin routes
    o_tok = client.post("/api/auth/login", json={"email": "officer@nagrikai.gov", "password": "officer123"}).json()["access_token"]
    o_hdr = {"Authorization": f"Bearer {o_tok}"}
    assert client.get("/api/admin/analytics", headers=o_hdr).status_code == 403
    assert client.get("/api/admin/users", headers=o_hdr).status_code == 403

def test_public_stats_and_empty_ai_validation():
    pub = client.get("/api/public/stats")
    assert pub.status_code == 200
    data = pub.json()
    assert "total_complaints" in data
    assert "resolved_complaints" in data

    bad_ai = client.post("/api/ai/analyze", json={"complaint": "   "})
    assert bad_ai.status_code == 422

def test_admin_user_and_assignment_workflow():
    adm_tok = client.post("/api/auth/login", json={"email": "admin@nagrikai.gov", "password": "admin123"}).json()["access_token"]
    adm_hdr = {"Authorization": f"Bearer {adm_tok}"}

    # 1. List users
    users_res = client.get("/api/admin/users", headers=adm_hdr)
    assert users_res.status_code == 200
    officers = [u for u in users_res.json() if u["role"] == "OFFICER"]
    assert len(officers) > 0
    target_officer_id = officers[0]["id"]

    # 2. Assignment recommendations match frontend schema
    recs_res = client.get("/api/admin/assignment-recommendations", headers=adm_hdr)
    assert recs_res.status_code == 200
    recs = recs_res.json()
    assert len(recs) > 0
    assert "officer_id" in recs[0]
    assert "recommended_cell" in recs[0]

    # 3. Assign complaint to officer
    c_tok = client.post("/api/auth/login", json={"email": "citizen@nagrikai.gov", "password": "citizen123"}).json()["access_token"]
    c_hdr = {"Authorization": f"Bearer {c_tok}"}
    comp = client.post("/api/complaints", headers=c_hdr, json={
        "title": "Transformer oil leakage near college road",
        "description": "Electrical transformer is leaking oil and sparking dangerously.",
        "location_text": "College Road",
        "category": "Electricity and Streetlights"
    }).json()

    assign_res = client.post(
        f"/api/admin/complaints/{comp['id']}/assign",
        headers=adm_hdr,
        json={"officer_id": target_officer_id}
    )
    assert assign_res.status_code == 200
    assert assign_res.json()["assigned_officer_id"] == target_officer_id


