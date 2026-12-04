# NagrikAI – Final Audit, Hardening & Verification Report

**Date:** 2026-12-04  
**Scope:** Complete inspection, bug fixing, security hardening, AI/ML pipeline review, frontend/backend integration, deployment configuration, and end-to-end verification of the existing **NagrikAI** codebase.

---

## 1. Problems Discovered

### Critical Security & Authentication Issues
1. **Privilege Escalation in Public Registration (`backend/app/api/auth.py`)**: `POST /api/auth/register` accepted `role` (`ADMIN`, `OFFICER`) and `department_id` directly from unauthenticated requests, allowing anyone to create privileged accounts.
2. **Unauthenticated Account Takeover & Fake Password Recovery (`backend/app/api/auth.py`, `frontend/src/pages/Login.tsx`)**: `POST /api/auth/forgot-password` returned a fake email dispatch message without generating tokens or sending mail, while `POST /api/auth/reset-password` allowed unauthenticated callers to overwrite any user's password by supplying only an email and new password.
3. **Hardcoded JWT Fallback Secret in Production (`backend/app/auth/security.py`)**: Production startups silently fell back to the hardcoded development JWT secret instead of requiring a strong secret.
4. **Overly Permissive CORS (`backend/app/main.py`)**: `CORSMiddleware` allowed `allow_origins=["*"]` together with `allow_credentials=True`.
5. **JWT Exposure & Auth Failure in CSV Export (`frontend/src/pages/AdminDashboard.tsx`)**: `handleExportCSV` opened `/api/admin/export-csv?token=<jwt>` in a new tab—exposing JWTs in URLs/history while failing with `401` because the backend requires `Authorization: Bearer`.
6. **Path Traversal Risk in Upload Analysis (`backend/app/api/uploads.py`)**: `/api/uploads/detect-yolo`, `/api/uploads/transcribe-audio`, and `/api/uploads/verify-relevance` joined user-supplied paths onto `UPLOAD_DIR` without `os.path.realpath` boundary validation.

### Backend, Database & AI/ML Issues
7. **Broken Data Contracts on 4×4 Grid Zones & AI Workload Balancer (`backend/app/services/grid_service.py` vs `frontend/src/pages/AdminDashboard.tsx`)**:
   - Grid cells lacked `active_complaints`, `status`, `top_categories`, `primary_department`, and bounding coordinates (`lat_min`/`max`, `lng_min`/`max`), and zones lacked `total_active_complaints`, `status`, and `dominant_category`, causing blank UI cards.
   - `calculate_officer_assignment_recommendations` returned complaint-centric objects while `AdminDashboard.tsx` expected officer-centric rows (`officer_id`, `officer_name`, `current_workload`, `recommended_zone`, `recommended_cell`, `pending_in_recommended`, `reason`), causing a blank table.
8. **Missing Officer Assignment & Admin Management Endpoints (`backend/app/models/complaint.py`, `backend/app/api/admin.py`, `backend/app/api/departments.py`)**:
   - `Complaint` lacked an `assigned_officer_id` column.
   - Admins lacked dedicated `/api/admin/users`, `/api/admin/complaints/{id}/assign`, and `/api/departments` create/update endpoints.
9. **Officer Queue Ordering Bug (`backend/app/api/officer.py`)**: `order_by(Complaint.status == "OPEN", ...)` sorted `False` (0) before `True` (1), pushing `OPEN`/`CRITICAL` items to the end of the queue.
10. **Fake API Responses in Uploads (`backend/app/api/uploads.py`)**: `/transcribe-audio` returned a hardcoded fabricated transcript, and `/verify-relevance` returned a hardcoded `0.88` relevance score when the referenced image did not exist on disk.
11. **AI Pipeline Multilingual Heuristic Overwrite & Resilience (`backend/app/ai/pipeline.py`, `backend/app/ai/yolo_service.py`, `ml/inference/duplicate_detector.py`)**:
    - `pipeline.py` overwrote Devanagari (Hindi/Marathi) safety hazard, affected-crowd, and days-unresolved values returned by `normalize_and_translate` with English-only regexes.
    - Missing `.joblib` artifacts would crash app startup instead of falling back gracefully.
    - Empty `AIAnalyzeRequest.complaint` strings were not rejected.
    - `duplicate_detector.py` vectorized existing complaints one-by-one in a Python loop instead of batching.
    - `yolo_service.py` saved JPEG bytes under non-`.jpg` filenames and let a tiny blue channel bias (`b_mean > r_mean`) misclassify neutral gray road textures as `waterlogging`.
12. **Failing Baseline Pytest & Deprecation Noise (`backend/tests/test_api.py`, schemas & models)**:
    - `test_yolo_civic_image_detection` failed because it referenced a non-existent `/uploads/test_pothole.jpg`.
    - Pydantic v1 `class Config:` and `datetime.utcnow()` generated 430 warnings under Python 3.13 / Pydantic v2.
13. **Broken Demo Reset & Incomplete Reset Script (`backend/app/api/admin.py`, `scripts/reset_database.py`)**: `/api/admin/reset-demo-data` did nothing when `>= 100` complaints existed, and `reset_database.py` omitted dependent tables (`notifications`, `community_*`, `incidents`).

### Frontend, Integration & Deployment Issues
14. **Unauthenticated `401` Error on Landing Page (`frontend/src/pages/LandingPage.tsx`)**: Unauthenticated visitors triggered `GET /api/admin/analytics` (`401 Unauthorized`).
15. **Broken Map Basemap Tiles (`frontend/src/components/InteractiveMap.tsx`)**: CARTO tile URLs rendered `"API KEY REQUIRED"` watermarks across the map.
16. **Hardcoded `/api` & `/uploads` Paths (`frontend/src/api/client.ts`)**: No `VITE_API_URL` environment variable support or media URL resolver for separate frontend/backend deployments.
17. **Responsive Layout & Navigation Bugs (`CivicSidebar.tsx`, `Navbar.tsx`, `MobileBottomNav.tsx`, `SubmitComplaint.tsx`, `TopSearchBar.tsx`, `Community.tsx`, `App.tsx`)**:
    - `CivicSidebar` used `w-full` inside a horizontal `flex` container, pushing dashboards off-screen at tablet widths (`< 1024px`).
    - `Navbar` collapsed at `md` instead of `lg`, wrapping links and duplicating `MobileBottomNav`.
    - `CivicSidebar` highlighted both `Command Center` and `Civic Analytics` for Admin.
    - `Community.tsx` zone filters (`North Zone`, `South Zone`, etc.) did not match the backend's 4 actual zone names (`North-West Zone`, `North-East Zone`, `South-West Zone`, `Central & East Zone`), and `/community` blocked unauthenticated browsing despite the landing page CTA.
    - `Login.tsx` ignored `?redirect=` parameters; `AdminDashboard.tsx` rendered hardcoded `demoData.ts` arrays instead of live DB analytics; `OfficerDashboard.tsx` hardcoded `avgResolution = 2.4`.
18. **Deployment Gaps (`backend/requirements.txt`, `frontend/Dockerfile`, `docker-compose.yml`, `.env.example`)**:
    - `pillow` was missing from `backend/requirements.txt`.
    - `frontend/Dockerfile` used `node:20-alpine` (Vite 8 prefers Node `20.19+` / `22+`) and lacked `client_max_body_size 25M;` in Nginx for file uploads.
    - `docker-compose.yml` used a hardcoded default `JWT_SECRET`, lacked backend `healthcheck`, and omitted `CORS_ORIGINS` / `VITE_API_URL`.

---

## 2. Files Modified / Added

### Backend & ML
- `backend/requirements.txt`
- `backend/app/main.py`
- `backend/app/database/session.py`
- `backend/app/auth/security.py`
- `backend/app/auth/dependencies.py`
- `backend/app/models/user.py`, `complaint.py`, `ai_analysis.py`, `audit_log.py`, `community.py`, `department.py`, `feedback.py`, `incident.py`, `notification.py`, `resolution.py`, `similar_complaint.py`
- `backend/app/schemas/auth.py`, `complaint.py`, `ai_analysis.py`, `department.py`, `audit_log.py`, `feedback.py`, `incident.py`, `notification.py`, `resolution.py`
- `backend/app/api/auth.py`, `complaints.py`, `officer.py`, `admin.py`, `departments.py`, `uploads.py`, `incidents.py`
- `backend/app/services/grid_service.py`, `spam_service.py`, `escalation_service.py`
- `backend/app/ai/pipeline.py`, `yolo_service.py`
- `ml/inference/duplicate_detector.py`, `clustering.py`
- `scripts/migrate_db.py`, `reset_database.py`
- `backend/tests/test_api.py`

### Frontend
- `frontend/src/types/index.ts`
- `frontend/src/api/client.ts`
- `frontend/src/App.tsx`
- `frontend/src/components/CivicSidebar.tsx`, `MobileBottomNav.tsx`, `Navbar.tsx`, `TopSearchBar.tsx`, `InteractiveMap.tsx`, `KPICard.tsx`
- `frontend/src/pages/LandingPage.tsx`, `Login.tsx`, `Register.tsx`, `Community.tsx`, `CitizenDashboard.tsx`, `SubmitComplaint.tsx`, `OfficerDashboard.tsx`, `AdminDashboard.tsx`, `ComplaintDetail.tsx`
- `frontend/.env.example` *(added)*

### Deployment & Configuration
- `.env.example`
- `docker-compose.yml`
- `frontend/Dockerfile`
- `FINAL_AUDIT_REPORT.md` *(added)*

---

## 3. Summary of Key Fixes & Improvements
- **Security & RBAC Hardening**: Restricted `/api/auth/register` to `CITIZEN` only (`403` for elevated roles); disabled insecure password reset endpoints (`501`) until real email + expiring one-time tokens exist; enforced strong `JWT_SECRET` in `APP_ENV=production`; restricted CORS to `CORS_ORIGINS`; added `os.path.realpath` upload path-traversal protection; switched CSV export to authenticated `Authorization: Bearer` Blob download.
- **Role-Based Admin & Officer Workflows**: Added `assigned_officer_id` to `Complaint` (with auto-migration on startup), Admin user management (`GET/POST/PATCH /api/admin/users`), complaint assignment (`POST /api/admin/complaints/{id}/assign`), department management (`POST/PUT /api/departments`), and live assignment/department UI tabs in `AdminDashboard.tsx` plus `"Assigned to Me"` filtering in `OfficerDashboard.tsx`.
- **AI/ML Pipeline Reliability & Honesty**: Added graceful fallback if `.joblib` artifacts fail to load; preserved Hindi/Marathi Devanagari heuristics; batched TF-IDF cosine similarity for duplicate detection and K-Means clustering; removed fake `/transcribe-audio` and missing-file `/verify-relevance` responses; fixed JPEG preview naming and road/water heuristic collision in `CivicYOLODetector`.
- **Frontend/Backend Alignment & UX**: Added `GET /api/public/stats` so the landing page loads without `401` errors; switched `InteractiveMap` to OpenStreetMap tiles; aligned `grid_service.py` zone/cell schemas and officer workload recommendations with `AdminDashboard.tsx`; replaced hardcoded dashboard hotspots/insights with live DB metrics; added `VITE_API_URL` and `resolveMediaUrl`; fixed responsive sidebar/navbar layouts and scroll-to-top behavior.

---

## 4. Verification & Test Results

### Backend Verification
- **Syntax / Bytecode Check**: `python -m compileall -q backend ml scripts` — **Passed (exit code 0)**.
- **Pytest Suite**: `python -m pytest backend/tests/test_api.py -v` — **22 passed, 0 failed, 1 external Starlette/httpx warning in 10.27s** (covers health, auth for all 3 roles, AI analysis, English/Hindi/Marathi NLP, submission/override/resolution/feedback workflow, appeals/reopen, upload security & path traversal, real JPEG upload + YOLO defect detection, SLA escalation, privacy-first identity & audited admin reveal, 4×4 grid analytics, community feed/support/comments, privilege-escalation rejection on register, disabled password recovery, RBAC guards, public stats, and admin user/assignment workflow).

### Frontend Verification
- **TypeScript Check**: `npx tsc -b` — **Passed (0 errors)**.
- **Linter (`oxlint`)**: `npm run lint` — **0 errors, 26 non-blocking React Compiler / unused-catch warnings** (down from 37).
- **Production Build**: `npm run build` (`vite build`) — **Passed in 1.06s** (`dist/index.html`, `100.87 kB` CSS, `822.98 kB` JS).

### Live Browser QA Verification (`http://localhost:3000/`)
- Verified `/` (1280px desktop and 860px responsive viewports): `GET /api/public/stats` returned `200`, **zero `401`/4xx/5xx errors**, **zero console errors**, clean navbar/bottom-nav responsiveness.
- Verified `/community` publicly without login: loaded feed and all 4 matching zone filters (`North-West Zone`, `North-East Zone`, `South-West Zone`, `Central & East Zone`).
- Verified `/login` -> `/admin` as `admin@nagrikai.gov`: OpenStreetMap tiles loaded (`200 OK`, no CARTO watermark); `4×4 Municipal Spatial Grid`, `AI Workload Balancer` (6 officers + `Assign` buttons), and `Users & Departments` (14 users, 10 departments) all rendered live database records cleanly.

### Remaining Issues / Environment Limitations
- **Docker CLI Unavailable**: `docker` is not installed in the local Windows environment, so `docker compose config` and container builds could not be executed locally (configuration and Dockerfiles were inspected and updated statically).
- **Server-Side Audio STT & External LLMs**: `POST /api/uploads/transcribe-audio` remains disabled (`501`) until an external/local STT engine is wired; live browser dictation uses Web Speech API (`SpeechRecognition`). `LLMRecommendationService` uses local structured domain playbooks (`LLM_PROVIDER=local`) unless Gemini/OpenAI SDK integrations are added.
- **Password Recovery**: Intentionally returns `501` until verified SMTP email delivery and expiring one-time reset tokens are implemented.
- **Minor UI Polish**: At 1280px width on the `AI Workload Balancer` tab, the rightmost columns (`AI Rationale`, `Dispatch`) scroll horizontally inside the table container; `vite build` notes the main JS chunk is 822.98 kB (could be code-split via `React.lazy` in future optimization).

---

## 5. Exact Commands to Run Locally

### Backend (from `NagrikAI-main/`)
```powershell
copy .env.example .env
python scripts/seed_database.py
python -m uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
```

### Frontend (from `NagrikAI-main/frontend/`)
```powershell
npm.cmd install
npm.cmd run dev
```
*(Access the app at `http://localhost:3000/` and Swagger API docs at `http://localhost:8000/docs`.)*

### Verification Commands
```powershell
# Backend tests (from NagrikAI-main/)
python -m compileall -q backend ml scripts
python -m pytest backend/tests/test_api.py -v

# Frontend checks (from NagrikAI-main/frontend/)
npx.cmd tsc -b
npm.cmd run lint
npm.cmd run build
```

---

## 6. Deployment Instructions

### Option A: Docker Compose (Single Host with PostgreSQL + Nginx)
1. Copy `.env.example` to `.env` and set a strong `JWT_SECRET` (minimum 32 random characters), `POSTGRES_PASSWORD`, and `CORS_ORIGINS` (e.g., `https://your-domain.com`).
2. Run:
   ```bash
   docker compose up -d --build
   ```
3. Seed initial departments/demo users if needed:
   ```bash
   docker compose exec backend python scripts/seed_database.py
   ```

### Option B: Separate Frontend & Backend Hosting
1. **Backend (Render / Railway / Fly.io / VM)**:
   - Set `APP_ENV=production`, `DATABASE_URL=<postgresql_url>`, `JWT_SECRET=<strong_32+_char_secret>`, and `CORS_ORIGINS=https://<your-frontend-domain>`.
   - Start with `uvicorn backend.app.main:app --host 0.0.0.0 --port $PORT`.
2. **Frontend (Vercel / Netlify / Cloudflare Pages / Static Nginx)**:
   - Set build environment variable `VITE_API_URL=https://<your-backend-domain>` (without trailing `/api`).
   - Build with `npm ci && npm run build` and publish `frontend/dist` with SPA fallback routing to `index.html`.
