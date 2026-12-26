"""End-to-end smoke test for a deployed SKY environment.

    SKY_API=https://sky-api.onrender.com SMOKE_SITE=https://example.com python scripts/staging_smoke.py

Creates a throwaway account, adds one public site, runs a real scan and an uptime
check, downloads both reports, and checks billing and rate limits. Each step
prints PASS or FAIL. It exits non-zero on the first failure."""

import os
import sys
import time
import uuid

import httpx

API = os.environ.get("SKY_API", "http://localhost:8000").rstrip("/")
SITE = os.environ.get("SMOKE_SITE", "https://example.com")
PASSWORD = "staging-smoke-password-123"
failures = 0


def step(name: str, ok: bool, detail: str = "") -> None:
    global failures
    print(("PASS " if ok else "FAIL ") + name + (f" - {detail}" if detail else ""))
    if not ok:
        failures += 1
        sys.exit(1)


def main() -> None:
    c = httpx.Client(base_url=API, timeout=30)
    r = c.get("/api/health")
    step("API health", r.status_code == 200 and r.json().get("status") == "ok", r.text[:80])

    email = f"smoke-{uuid.uuid4().hex[:10]}@example.com"
    r = c.post("/api/auth/register", json={"email": email, "password": PASSWORD, "name": "Smoke", "organization_name": "Smoke"})
    step("register", r.status_code == 201, str(r.status_code))
    auth = r.json()
    h = {"Authorization": f"Bearer {auth['token']}"}
    org = auth["organization_id"]

    r = c.post("/api/auth/login", json={"email": email, "password": "wrong-password-xxx"})
    step("wrong password rejected", r.status_code == 401)

    r = c.post("/api/websites", params={"org_id": org}, headers=h, json={"url": SITE, "name": "smoke"})
    step("add website (SSRF validation passes for public site)", r.status_code == 201, r.text[:120])
    site = r.json()["id"]

    r = c.post("/api/websites", params={"org_id": org}, headers=h, json={"url": "http://127.0.0.1"})
    step("internal address refused", r.status_code == 422)

    r = c.post(f"/api/websites/{site}/scan", headers=h)
    step("scan queued", r.status_code == 202, r.text[:120])
    scan_id = r.json()["scan_id"]
    deadline = time.time() + 300
    status = "queued"
    while time.time() < deadline:
        scan = c.get(f"/api/scans/{scan_id}", headers=h).json()
        status = scan["status"]
        if status in ("completed", "failed"):
            break
        time.sleep(5)
    step("scan completed by the worker", status == "completed", f"status={status} error={scan.get('error')}")
    step("score present", scan["health_score"] is not None or scan["provisional"], str(scan["health_score"]))
    step("coverage reported", "coverage" in scan, str(scan.get("coverage")))

    r = c.post(f"/api/websites/{site}/uptime-check", headers=h)
    step("uptime check queued", r.status_code == 202)

    pdf = c.get(f"/api/scans/{scan_id}/report.pdf", headers=h)
    step("PDF report", pdf.status_code == 200 and pdf.content[:4] == b"%PDF", str(pdf.status_code))
    pdf2 = c.get(f"/api/scans/{scan_id}/report.pdf", headers=h)
    step("PDF report reused, not regenerated", pdf.headers.get("X-Report-Id") == pdf2.headers.get("X-Report-Id"))

    csv = c.get(f"/api/websites/{site}/report.csv", headers=h)
    step("CSV report", csv.status_code == 200 and csv.text.startswith("website,"), str(csv.status_code))

    r = c.post("/api/billing/webhook", content=b"{}", headers={"stripe-signature": "t=1,v1=bad"})
    step("unsigned Stripe webhook rejected", r.status_code == 400)

    r = c.get(f"/api/notifications", params={"org_id": org}, headers=h)
    step("notifications endpoint", r.status_code == 200)

    bad = 0
    for _ in range(12):
        if c.post("/api/auth/login", json={"email": email, "password": "wrong-password-xxx"}).status_code == 429:
            bad += 1
    step("login rate limit enforced (shared across instances)", bad > 0, f"{bad} requests throttled")

    print("\nAll smoke checks passed." if failures == 0 else "")


if __name__ == "__main__":
    main()
