# Staging verification

Run this checklist on a staging deploy before production. Everything below was not run in the build environment, so each item is a required check.

## Throughput baseline (measured here)
`python scripts/bench_pipeline.py 3000` (run from `backend/`) measured the pipeline's own overhead
at about 270 pages per second on SQLite with 30 links per page. That excludes network time.
Real throughput is set by network latency, so measure it on staging with a site you own:
record pages per second from the progress endpoint over 10 minutes, then compare.

## 0. Deploy
- Blueprint `render.yaml` applied: `sky-api`, `sky-scan-worker`, `sky-scheduler`, `sky-redis`.
- Dashboard variables set: `DATABASE_URL`, `CORS_ORIGINS`, `APP_BASE_URL`, `JWT_SECRET`.
- `sky-api` deploy log shows `alembic upgrade head` completing with revision `d87afebae626` (reports) as head.
- Vercel `VITE_API_URL` points at the staging API.

## 1. Automated smoke test
    SKY_API=https://<staging-api> SMOKE_SITE=https://<a site you own> python scripts/staging_smoke.py
Every line must print PASS. A FAIL stops the run.

## 2. Redis queue and worker
- `sky-scan-worker` logs show it listening on queue `sky`.
- Start a scan. It moves queued → running → completed within a few minutes. If it stays queued, the worker is not connected to `REDIS_URL`.
- Stop `sky-scan-worker` and start a scan: it stays queued. Restart the worker and it completes. This confirms jobs survive a worker restart.
- Confirm `sky-scheduler` logs show uptime checks being enqueued (about once a minute, per each site's interval).

## 3. Rate limits across instances
- Scale `sky-api` to two instances.
- Client IPs must be real: a failed login from your laptop should count against your IP, not the proxy's. In logs, the client address should vary across requests from different machines.
- Run the login loop in the smoke test. Throttling must start at the same count whichever instance serves each request.

## 4. Multi-website workspace
- Add several websites to the same workspace; there must be no plan or website-count upgrade prompt.
- Confirm each website has its own health score, open issues, broken-link count, pages crawled, links checked and scan status.
- Start scans on several sites and verify each scan appears under its own website detail page.
- Confirm one tenant cannot read another tenant's website or scan data.

## 5. SMTP
- Use a catch-all test inbox (Mailtrap or Mailpit). Set `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM`.
- Invite a team member: exactly one email arrives with a working link. Accepting with a different account must fail with 403.
- Point a site at an unreachable URL and run an uptime check: one "is down" email. Run it again: no second email. Restore the site: one "back up" email.
- Trigger the weekly summary with `python -c "from app.scanner.uptime import send_weekly_summaries as s; print(s())"` run twice in the same week. The second run must send nothing.

## 6. Full-site scans
- Scan a site with several hundred pages. The scan must move through many steps (watch `phase` change crawl → check → finalize) and finish with the "Full coverage" notice.
- Stop the worker partway through a large scan, restart it, and confirm the scan continues and finishes without duplicate pages.
- Confirm a small site reports full coverage too.

## Sign-off
Record the date, commit, and who ran each section. Do not promote to production until every section passes.
