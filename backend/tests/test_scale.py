import asyncio

import fakeredis
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import ratelimit
from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import Scan
from app.security.fetcher import FetchResult

client = TestClient(app)
PW = "correct-horse-battery"


def H(t):
    return {"Authorization": f"Bearer {t}"}


def signup(email):
    r = client.post("/api/auth/register", json={"email": email, "password": PW, "name": "N", "organization_name": "Org"})
    assert r.status_code == 201, r.text
    return r.json()


def test_redis_rate_limit_is_shared_across_instances(monkeypatch):
    # Two "instances" share one Redis, so the limit holds across both.
    server = fakeredis.FakeServer()
    instance_a = fakeredis.FakeRedis(server=server)
    instance_b = fakeredis.FakeRedis(server=server)
    monkeypatch.setattr(settings, "rate_limits_enabled", True)
    key = "shared-test-key"
    ratelimit.configure_redis(instance_a)
    for _ in range(2):
        ratelimit.limit(key, max_hits=3, window_seconds=600)
    ratelimit.configure_redis(instance_b)
    ratelimit.limit(key, max_hits=3, window_seconds=600)          # third request, on instance B
    with pytest.raises(HTTPException) as exc:
        ratelimit.limit(key, max_hits=3, window_seconds=600)      # fourth: refused on instance B
    assert exc.value.status_code == 429
    ratelimit.configure_redis(None)


def test_redis_keys_expire(monkeypatch):
    monkeypatch.setattr(settings, "rate_limits_enabled", True)
    server = fakeredis.FakeServer()
    r = fakeredis.FakeRedis(server=server)
    ratelimit.configure_redis(r)
    ratelimit.limit("ttl-key", max_hits=5, window_seconds=60)
    keys = [k for k in r.keys("sky:rl:ttl-key:*")]
    assert keys and 0 < r.ttl(keys[0]) <= 60
    ratelimit.configure_redis(None)


def test_pdf_report_is_stored_once_and_reused(monkeypatch):
    data = signup("store@example.com")
    org = data["organization_id"]
    site = client.post("/api/websites", params={"org_id": org}, headers=H(data["token"]), json={"url": "https://8.8.8.8"}).json()
    db = SessionLocal()
    scan = Scan(website_id=site["id"], status="completed", health_score=90.0, provisional=False,
                score_breakdown={"categories": {"availability": 100.0}}, summary={"crawl": {"truncated": True, "links_not_followed": 7}},
                pages_crawled=15)
    db.add(scan)
    db.commit()
    sid = scan.id
    db.close()
    first = client.get(f"/api/scans/{sid}/report.pdf", headers=H(data["token"]))
    second = client.get(f"/api/scans/{sid}/report.pdf", headers=H(data["token"]))
    assert first.status_code == 200 and first.content.startswith(b"%PDF")
    assert first.headers["X-Report-Id"] == second.headers["X-Report-Id"]   # reused, not regenerated
    listing = client.get(f"/api/websites/{site['id']}/reports", headers=H(data["token"])).json()
    assert len([r for r in listing if r["scan_id"] == sid]) == 1


def test_report_download_respects_tenancy():
    owner = signup("report-owner@example.com")
    other = signup("report-other@example.com")
    org = owner["organization_id"]
    site = client.post("/api/websites", params={"org_id": org}, headers=H(owner["token"]), json={"url": "https://8.8.8.8"}).json()
    client.get(f"/api/websites/{site['id']}/report.csv", headers=H(owner["token"]))
    rid = client.get(f"/api/websites/{site['id']}/reports", headers=H(owner["token"])).json()[0]["id"]
    assert client.get(f"/api/reports/{rid}", headers=H(owner["token"])).status_code == 200
    assert client.get(f"/api/reports/{rid}", headers=H(other["token"])).status_code == 404


