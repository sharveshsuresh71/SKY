import asyncio

import pytest
from fastapi.testclient import TestClient

from app.ai import TemplateProvider
from app.db import SessionLocal
from app.main import app
from app.models import Issue, Membership, Notification, Organization, Scan, Website, User
from app.notify import notify_org
from app.scanner.crawler import normalize
from app.security.fetcher import FetchResult

client = TestClient(app)
PW = "correct-horse-battery"


def signup(email):
    r = client.post("/api/auth/register", json={"email": email, "password": PW, "name": "N", "organization_name": "Org"})
    assert r.status_code == 201, r.text
    return r.json()


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


# ---------- crawler ----------

def page(links):
    body = "<html><head><title>t</title></head><body>" + "".join(f'<a href="{l}">x</a>' for l in links) + "</body></html>"
    return body


def test_normalize_dedupes_fragments_and_default_ports():
    assert normalize("https://Example.com:443/a/#frag") == normalize("https://example.com/a")
    assert normalize("https://example.com/a/") == "https://example.com/a"


# ---------- notifications and duplicate suppression ----------

def test_notifications_are_not_duplicated(monkeypatch):
    sent = []
    monkeypatch.setattr("app.notify.send_email", lambda to, subj, body: sent.append(to) or True)
    data = signup("alerts@example.com")
    db = SessionLocal()
    org = db.query(Organization).first()
    # Use the org created by this signup.
    org_id = data["organization_id"]
    before = db.query(Notification).filter_by(dedupe_key="issue:abc:0").count()
    n1 = notify_org(db, org_id, kind="issue", title="t", body="b", dedupe_key="issue:abc:0")
    n2 = notify_org(db, org_id, kind="issue", title="t", body="b", dedupe_key="issue:abc:0")
    assert n1 >= 1
    assert n2 == 0                                  # second send suppressed
    assert db.query(Notification).filter_by(dedupe_key="issue:abc:0").count() == before + n1
    assert sent.count("alerts@example.com") == 1
    db.close()


# ---------- AI grounding ----------

def test_template_explanation_uses_only_stored_evidence():
    out = TemplateProvider().explain({
        "title": "Broken internal link (HTTP 404)", "severity": "high", "detail": "2 pages link here.",
        "evidence": {"status_code": 404, "linking_pages": ["https://8.8.8.8/"]},
        "recommended_fix": "Update the link.",
    })
    assert "status_code: 404" in out
    assert "Update the link." in out
    assert "fixed" not in out.lower()


def test_ai_endpoint_returns_labelled_explanation():
    data = signup("ai@example.com")
    org = data["organization_id"]
    site = client.post("/api/websites", params={"org_id": org}, headers=H(data["token"]), json={"url": "https://8.8.8.8"}).json()
    db = SessionLocal()
    issue = Issue(website_id=site["id"], fingerprint="f" * 64, category="ssl", severity="high",
                  title="SSL certificate expires in 5 days", affected_url="https://8.8.8.8/",
                  detail="Expires soon.", evidence={"days_left": 5}, recommended_fix="Renew it.")
    db.add(issue)
    db.commit()
    iid = issue.id
    db.close()
    r = client.post(f"/api/issues/{iid}/explain", headers=H(data["token"]))
    assert r.status_code == 200
    assert "days_left: 5" in r.json()["explanation"]
    assert "AI-generated" in r.json()["label"]



def test_workspace_has_no_subscription_member_cap():
    data = signup("unlimited-members@example.com")
    r = client.post("/api/invitations", params={"org_id": data["organization_id"]}, headers=H(data["token"]),
                    json={"email": "friend@example.com", "role": "viewer"})
    assert r.status_code == 201, r.text
    usage = client.get("/api/workspace/usage", params={"org_id": data["organization_id"]}, headers=H(data["token"]))
    assert usage.status_code == 200
    assert usage.json()["usage"]["members"] == 1


# ---------- reports ----------

def test_csv_report_for_site_with_date_filter():
    data = signup("report@example.com")
    org = data["organization_id"]
    site = client.post("/api/websites", params={"org_id": org}, headers=H(data["token"]), json={"url": "https://8.8.8.8"}).json()
    r = client.get(f"/api/websites/{site['id']}/report.csv", headers=H(data["token"]))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    bad = client.get(f"/api/websites/{site['id']}/report.csv?start=not-a-date", headers=H(data["token"]))
    assert bad.status_code == 422


def test_pdf_report_for_completed_scan():
    data = signup("pdf@example.com")
    org = data["organization_id"]
    site = client.post("/api/websites", params={"org_id": org}, headers=H(data["token"]), json={"url": "https://8.8.8.8"}).json()
    db = SessionLocal()
    scan = Scan(website_id=site["id"], status="completed", health_score=88.0, provisional=False,
                score_breakdown={"categories": {"availability": 100.0, "seo": None}})
    db.add(scan)
    db.commit()
    sid = scan.id
    db.close()
    r = client.get(f"/api/scans/{sid}/report.pdf", headers=H(data["token"]))
    assert r.status_code == 200
    assert r.content.startswith(b"%PDF")


# ---------- team invitations ----------

def test_invitation_flow_requires_matching_email(monkeypatch):
    from app.models import Membership
    monkeypatch.setattr("app.api.org_routes.send_email", lambda *a, **k: True)
    owner = signup("boss@example.com")
    org = owner["organization_id"]
    inv = client.post("/api/invitations", params={"org_id": org}, headers=H(owner["token"]),
                      json={"email": "dev@example.com", "role": "developer"})
    assert inv.status_code == 201, inv.text
    # Token is only in the email body; capture it from the DB hash by re-issuing a known token instead.
    import hashlib, secrets
    token = secrets.token_urlsafe(16)
    from app.models import Invitation, utcnow
    from datetime import timedelta
    db = SessionLocal()
    db.add(Invitation(organization_id=org, email="dev@example.com", role="developer",
                      token_hash=hashlib.sha256(token.encode()).hexdigest(),
                      invited_by=owner["user"]["id"], expires_at=utcnow() + timedelta(days=1)))
    db.commit()
    db.close()
    wrong = signup("someone-else@example.com")
    r = client.post("/api/invitations/accept", json={"token": token}, headers=H(wrong["token"]))
    assert r.status_code == 403
    dev = signup("dev@example.com")
    ok = client.post("/api/invitations/accept", json={"token": token}, headers=H(dev["token"]))
    assert ok.status_code == 200
    again = client.post("/api/invitations/accept", json={"token": token}, headers=H(dev["token"]))
    assert again.status_code == 404  # single use


# ---------- scheduler and worker helpers ----------

def test_uptime_transitions_create_one_incident_alert(monkeypatch):
    from app.scanner import uptime
    sent = []
    monkeypatch.setattr("app.notify.send_email", lambda to, s, b: sent.append(s) or True)
    data = signup("uptime@example.com")
    org = data["organization_id"]
    site = client.post("/api/websites", params={"org_id": org}, headers=H(data["token"]), json={"url": "https://8.8.8.8"}).json()

    async def down(url, want_body=False, timeout=10.0):
        return FetchResult(url=url, status=None, error="timeout", elapsed_ms=10000)

    async def up(url, want_body=False, timeout=10.0):
        return FetchResult(url=url, status=200, final_url=url, elapsed_ms=50)

    monkeypatch.setattr(uptime, "safe_fetch", down)
    uptime.run_uptime_check(site["id"])
    uptime.run_uptime_check(site["id"])   # still down: no second downtime alert
    monkeypatch.setattr(uptime, "safe_fetch", up)
    uptime.run_uptime_check(site["id"])
    downs = [s for s in sent if "is down" in s]
    recovers = [s for s in sent if "back up" in s]
    assert len(downs) == 1
    assert len(recovers) == 1


def test_rate_limiter_blocks_when_enabled(monkeypatch):
    from fastapi import HTTPException
    from app import ratelimit
    monkeypatch.setattr(ratelimit.settings, "rate_limits_enabled", True)
    key = "unit-test-key"
    ratelimit._hits.pop(key, None)
    for _ in range(3):
        ratelimit.limit(key, max_hits=3, window_seconds=60)
    try:
        ratelimit.limit(key, max_hits=3, window_seconds=60)
        raised = False
    except HTTPException as exc:
        raised = exc.status_code == 429
    assert raised
