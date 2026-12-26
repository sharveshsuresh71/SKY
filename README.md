# SKY

Your website. Always healthy. Always monitored.

## What is built

- **Frontend** (`frontend/`): React, TypeScript, Vite, React Router, TanStack Query. Landing page, login, signup, an app shell with sidebar and mobile navigation, and real loading, empty and error states on every data page: Overview, Websites, Website detail (scan results), Issues, Settings.
- **Backend** (`backend/`): FastAPI, SQLAlchemy, bcrypt password hashing, JWT sessions, organizations with role checks (owner, admin, developer, viewer) enforced in the API, per-organization tenant isolation (other tenants receive 404), free-plan website limit, rate limits on login, signup, adding sites and scanning.
- **SSRF protection** (`backend/app/security/`): scheme and port allow-list, credential rejection, DNS resolution with every address checked, blocking of loopback, private, link-local, reserved, CGNAT and cloud-metadata addresses (IPv4 and IPv6, including IPv4-mapped), connections pinned to the validated IP, manual redirects with re-validation on every hop, redirect loop detection, timeouts, and a response size cap.
- **Scanner** (`backend/app/scanner/`): homepage fetch, link extraction (internal and external), resource checks, robots.txt, sitemap.xml, canonical and metadata checks, security headers, TLS certificate verification and expiry, mixed content, and issue generation with severity and evidence. Scores are weighted and provisional when a category was not measured.
- **Uptime**: manual uptime checks stored as observations, with percentage, incident windows and history.
- **Tests**: 39 backend tests covering SSRF rules, scoring, classification (401/403/429 are never labelled broken), uptime, auth, tenant isolation, viewer permissions and the scan pipeline (mocked network).

## Limits you should know about

- Scans crawl the homepage and the links on it. They do not yet crawl every page on the site.
- Scans run as FastAPI background tasks. For production, move `backend/app/scanner/jobs.py` to a Redis-backed RQ or Celery worker, and add scheduled uptime checks.
- Schema is created with `create_all` at startup. Initialize Alembic (`alembic init`) and generate a baseline migration before relying on production data.
- Email notifications, PDF/CSV reports, team invitations, AI explanations, and billing are not built yet.
- Nothing here has been run against live public websites from this environment. Test scans on your own site first.

## Run locally

Backend:

    cd backend
    python -m venv .venv && . .venv/bin/activate
    pip install -r requirements.txt
    cp .env.example .env        # optional; defaults use SQLite
    uvicorn app.main:app --reload
    pytest -q

Frontend:

    cd frontend
    npm install
    npm run dev                 # http://localhost:5173

## Deploy

- **Backend on Render:** connect the repo, Render reads `render.yaml`. Set `DATABASE_URL` to your Neon connection string, `CORS_ORIGINS` to your Vercel URL, and let `JWT_SECRET` generate.
- **Frontend on Vercel:** import the repo with root directory `frontend`. Set `VITE_API_URL` to the Render service URL and deploy.
