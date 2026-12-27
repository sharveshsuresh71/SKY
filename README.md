# SKY

Your website. Always healthy. Always monitored.

## Architecture

- **Frontend** (`frontend/`, Vercel): React, TypeScript, Vite, React Router, TanStack Query.
- **API** (`backend/app/api/`, Render web service): FastAPI with JWT auth, organizations and roles, plan limits, and reports.
- **Worker** (`python -m app.worker`, Render worker): RQ worker that runs scans and uptime checks.
- **Scheduler** (`python -m app.worker scheduler`, Render worker): enqueues due uptime checks each minute and sends weekly summaries on Mondays (UTC).
- **Redis** (Render Key Value): the job queue.
- **Database**: PostgreSQL (Neon). Schema is managed by Alembic migrations in `backend/migrations/`.

## What is included

- Accounts, organizations, owner/admin/developer/viewer roles enforced in the API, tenant isolation (other tenants receive 404).
- SSRF-safe fetching: scheme and port allow-list, DNS checks on every address, blocking of private, loopback, link-local, reserved and metadata addresses, connections pinned to the validated IP, manual redirects re-validated on each hop.
- Scanner: full same-host crawl in resumable batches (robots.txt respected, each URL and each link destination checked once, assets skipped), link and resource checks, TLS certificate verification and expiry, security headers, SEO and metadata on every crawled page, mixed content, and a transparent health score that excludes unmeasured categories.
- Uptime checks on a per-site interval, incident windows, and downtime and recovery alerts.
- Alerts: in-app notifications and email, with per-user preferences. Each alert has a unique key per recipient, so retries and double scheduling do not send duplicates.
- Reports: PDF report for a completed scan, CSV export for a website with a date range.
- Team: email invitations with single-use hashed tokens that expire after 7 days. Only the invited address can accept. Member limits by plan.
- Website understanding: the homepage scan summarizes the likely site type and purpose from visible title, description, headings and page text, with a confidence label.
- AI explanations: behind a provider interface (template, Groq, Gemini). The model only sees stored scan evidence and suggests repairs; nothing is applied automatically.
- Billing: Stripe Checkout for Pro and Agency. Plan changes come only from verified webhooks (signature and timestamp checked, events are idempotent).

## Tests

    cd backend && python -m venv .venv && . .venv/bin/activate
    pip install -r requirements.txt
    pytest -q

Tests build their database by running the real Alembic migrations, so migration errors fail the suite. The crawler, scan pipeline, notifications, billing webhook, invitations and reports are tested with mocked network calls. Nothing in the test suite touches live websites.

## Run locally

Backend:

    cd backend
    alembic upgrade head
    uvicorn app.main:app --reload

Frontend:

    cd frontend
    npm install
    npm run dev          # http://localhost:5173

Without `REDIS_URL`, jobs run in a background thread so scan requests return immediately (suitable for local testing and a single-instance fallback). For reliable production processing, set `REDIS_URL` and run `python -m app.worker` and `python -m app.worker scheduler` as separate services.

## Deploy

See `docs/STAGING.md` for the verification checklist. The smoke test is `scripts/staging_smoke.py`.

1. **Database:** create a Neon project and copy its connection string, with the `postgresql+psycopg://` prefix.
2. **Render:** connect the repo and create the Blueprint from `render.yaml`. In the dashboard, set `DATABASE_URL`, `CORS_ORIGINS` and `APP_BASE_URL`, plus SMTP and Stripe values if you use them. The API runs `alembic upgrade head` before each deploy.
3. **Vercel:** import the repo with root directory `frontend`, set `VITE_API_URL` to the Render API URL, and deploy.
4. **Stripe:** add a webhook endpoint at `https://<api>/api/billing/webhook` for `checkout.session.completed` and `customer.subscription.deleted`, then copy its signing secret into `STRIPE_WEBHOOK_SECRET`.

## Website limits

- Free: 25 websites and 10 scans per day. Pro: 100 websites. Agency: 500 websites. Enterprise: 10,000 websites.

## Known limits

- Scans are full-site: every reachable same-host page is crawled (no depth or page cap by plan), following internal links allowed by robots.txt. Work runs in resumable batches, so large sites take longer but complete. A single platform safety ceiling (`CRAWL_HARD_LIMIT`, default 250,000 pages) protects the service; if a site exceeds it, the scan and report say so.
- SEO and metadata checks (title, meta description, canonical, one H1, duplicate titles) run on every crawled page. Their score is an 80% page-level pass rate plus 20% for robots.txt and sitemap.xml.
- Rate limits are shared through Redis when `REDIS_URL` is set. Without Redis they are per process, which is only suitable for development.
- Reports are stored in the database and reused. Storage is not in S3 yet; large report volumes need object storage.
- Redis, Stripe, and SMTP have not been run against live services. Work through `docs/STAGING.md` before production, then run `scripts/staging_smoke.py` against the staging API.
- Audit logging records key actions only, and there is no admin console yet.

## SKY Assistant

The authenticated workspace includes **AI Assistant** (`/app/assistant`). Select a monitored website and ask about its purpose, latest health score, recent scan failures, open issues, uptime incidents, and recommended repairs. Answers are grounded in the website's stored SKY scan and monitoring evidence.

To include recent public GitHub activity, paste a public repository URL such as `https://github.com/owner/repo` in the optional repository field. SKY retrieves up to five recent commits and available check-runs for the latest commit. Private repositories and authenticated GitHub access are not included in this release. GitHub's unauthenticated API rate limits apply.

Configure `AI_PROVIDER=groq` with `GROQ_API_KEY` or `AI_PROVIDER=gemini` with `GEMINI_API_KEY` on the backend to enable model-generated assistant answers. Without a configured key (or if the provider is temporarily unavailable), SKY uses an evidence-based template response. Never place provider keys in the frontend.

The website-count limit is disabled for all plans in this build. This means there is no app-enforced per-workspace website cap; scan quotas, rate limits, database capacity, and hosting resources still apply. SKY recommends fixes but does not edit third-party websites, push commits, or deploy changes.
