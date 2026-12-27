"""Full-site pipeline tests. The network is replaced by a synthetic site, so these
run offline and deterministically. Every test drives the real pipeline steps."""

import json

import pytest
from fastapi.testclient import TestClient

from app import config as _unused  # noqa: F401  (ensures settings are loaded before patching)
from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import CrawlPage, Issue, LinkCheck, Scan, Website
from app.scanner import jobs, pipeline
from app.security.fetcher import FetchResult

client = TestClient(app)
PW = "correct-horse-battery"
BASE = "https://8.8.8.8"


def html(links=(), title=None, desc="d", canonical=True, h1=1):
    head = f"<title>{title if title is not None else 'Page'}</title>" if title != "" else ""
    if desc:
        head += f'<meta name="description" content="{desc}">'
    if canonical:
        head += '<link rel="canonical" href="https://8.8.8.8/">'
    return ("<html><head>" + head + "</head><body>" + "<h1>x</h1>" * h1
            + "".join(f'<a href="{l}">l</a>' for l in links) + "</body></html>")


def make_site(monkeypatch, pages, robots=None, *, status_overrides=None, sitemap_xml=None):
    """pages: path -> html string. Anything else is a 404. Records every URL fetched."""
    fetched: list[str] = []
    overrides = status_overrides or {}

    async def fetch(url, want_body=False, timeout=10.0):
        fetched.append(url)
        path = url.replace(BASE, "") or "/"
        if path == "/robots.txt":
            if robots is None:
                return FetchResult(url=url, status=404, final_url=url, elapsed_ms=5)
            return FetchResult(url=url, status=200, final_url=url, elapsed_ms=5,
                               headers={"content-type": "text/plain"}, body=robots.encode())
        if path == "/sitemap.xml":
            body = sitemap_xml.encode() if sitemap_xml is not None else b"<urlset></urlset>"
            return FetchResult(url=url, status=200, final_url=url, elapsed_ms=5,
                               headers={"content-type": "application/xml"}, body=body)
        if path in overrides:
            return FetchResult(url=url, status=overrides[path], final_url=url, elapsed_ms=5)
        body = pages.get(path)
        if body is None:
            return FetchResult(url=url, status=404, final_url=url, elapsed_ms=5)
        return FetchResult(url=url, status=200, final_url=url, elapsed_ms=5,
                           headers={"content-type": "text/html; charset=utf-8",
                                    "strict-transport-security": "max-age=1",
                                    "content-security-policy": "default-src 'self'",
                                    "x-content-type-options": "nosniff",
                                    "x-frame-options": "DENY"},
                           body=body.encode())

    monkeypatch.setattr(pipeline, "safe_fetch", fetch)
    monkeypatch.setattr(jobs, "check_tls", lambda ip, host, port: {
        "valid": True, "hostname_match": True, "issuer": "Test CA", "expires_at": "2099-01-01T00:00:00+00:00",
        "days_left": 400, "error": None})
    return fetched


def new_scan(email="pipe@example.com"):
    data = client.post("/api/auth/register", json={"email": email, "password": PW, "name": "n",
                                                   "organization_name": "o"}).json()
    site = client.post("/api/websites", params={"org_id": data["organization_id"]},
                       headers={"Authorization": f"Bearer {data['token']}"}, json={"url": BASE}).json()
    db = SessionLocal()
    scan = Scan(website_id=site["id"], status="queued", phase="queued")
    db.add(scan)
    db.commit()
    sid = scan.id
    db.close()
    return sid, site["id"], data


def run_to_end(scan_id, max_steps=100000):
    steps = 0
    while not jobs.advance(scan_id):
        steps += 1
        assert steps < max_steps, "scan did not finish"
    return steps


def load(scan_id):
    db = SessionLocal()
    scan = db.get(Scan, scan_id)
    db.expunge(scan)
    db.close()
    return scan


def issues_for(site_id):
    db = SessionLocal()
    rows = db.query(Issue).filter_by(website_id=site_id).all()
    out = [(r.category, r.title, r.evidence) for r in rows]
    db.close()
    return out


def test_full_site_is_crawled_completely_across_many_batches(monkeypatch):
    """300 pages, batches of 7: every page is checked and nothing is marked partial."""
    monkeypatch.setattr(pipeline, "BATCH_PAGES", 7)
    n = 300
    pages = {"/": html(links=[f"/p/{i}" for i in range(n)])}
    for i in range(n):
        nxt = f"/p/{i + 1}" if i + 1 < n else "/"
        pages[f"/p/{i}"] = html(links=[nxt, "/"])
    make_site(monkeypatch, pages)
    sid, site_id, _ = new_scan()
    steps = run_to_end(sid)
    scan = load(sid)
    assert scan.status == "completed"
    assert steps > 10  # genuinely multi-step, not one big job
    assert scan.pages_crawled == n + 1
    assert scan.summary["crawl"]["truncated"] is False
    assert scan.summary["crawl"]["coverage"] == "full"


def test_sitemap_urls_are_crawled_even_when_not_linked_from_homepage(monkeypatch):
    pages = {"/": html(), "/hidden-from-nav": html(title="Sitemap page")}
    sitemap = "<urlset><url><loc>https://8.8.8.8/hidden-from-nav</loc></url></urlset>"
    fetched = make_site(monkeypatch, pages, sitemap_xml=sitemap)
    sid, _, _ = new_scan("sitemap-seed@example.com")
    run_to_end(sid)
    assert any(u.endswith("/hidden-from-nav") for u in fetched)
    assert load(sid).pages_crawled == 2


def test_deep_pages_are_reached_with_no_depth_limit(monkeypatch):
    """A 40-level chain. The old depth limit of 2 would have missed most of it."""
    chain = 40
    pages = {"/": html(links=["/c/0"])}
    for i in range(chain):
        pages[f"/c/{i}"] = html(links=[f"/c/{i + 1}"] if i + 1 < chain else [])
    make_site(monkeypatch, pages)
    sid, _, _ = new_scan("deep@example.com")
    run_to_end(sid)
    scan = load(sid)
    assert scan.pages_crawled == chain + 1
    assert scan.summary["crawl"]["truncated"] is False


def test_robots_disallowed_pages_are_not_fetched(monkeypatch):
    pages = {"/": html(links=["/private/secret", "/public"]), "/private/secret": html(), "/public": html()}
    fetched = make_site(monkeypatch, pages, robots="User-agent: *\nDisallow: /private\n")
    sid, site_id, _ = new_scan("robots@example.com")
    run_to_end(sid)
    assert not any("/private/secret" in u for u in fetched)
    db = SessionLocal()
    lc = db.query(LinkCheck).filter(LinkCheck.scan_id == sid, LinkCheck.dest_url.like("%/private/secret")).first()
    assert lc is not None and lc.error == "robots_disallowed"
    db.close()


def test_each_unique_link_is_checked_once_and_evidence_lists_pages(monkeypatch):
    """/gone is linked from every page: one broken-link issue listing all linking pages."""
    pages = {"/": html(links=["/a", "/b", "/gone"]), "/a": html(links=["/gone"]), "/b": html(links=["/gone"])}
    fetched = make_site(monkeypatch, pages)
    sid, site_id, _ = new_scan("dedupe@example.com")
    run_to_end(sid)
    assert sum(1 for u in fetched if u.endswith("/gone")) == 1
    broken = [i for i in issues_for(site_id) if i[0] == "broken_link"]
    assert len(broken) == 1
    evidence = broken[0][2]
    assert evidence["linking_page_count"] == 3


def test_safety_ceiling_is_reported_not_hidden(monkeypatch):
    monkeypatch.setattr(settings, "crawl_hard_limit", 5)
    pages = {"/": html(links=[f"/x{i}" for i in range(20)])}
    for i in range(20):
        pages[f"/x{i}"] = html()
    make_site(monkeypatch, pages)
    sid, _, _ = new_scan("ceiling@example.com")
    run_to_end(sid)
    scan = load(sid)
    assert scan.summary["crawl"]["truncated"] is True
    assert scan.summary["crawl"]["coverage"] == "safety_ceiling"
    assert scan.summary["crawl"]["links_not_followed"] > 0
    assert scan.pages_crawled <= 5


def test_scan_resumes_after_interruption(monkeypatch):
    """Simulate a worker restart: stop after a few steps, then continue from the database."""
    monkeypatch.setattr(pipeline, "BATCH_PAGES", 3)
    pages = {"/": html(links=[f"/r{i}" for i in range(30)])}
    for i in range(30):
        pages[f"/r{i}"] = html()
    make_site(monkeypatch, pages)
    sid, _, _ = new_scan("resume@example.com")
    for _ in range(4):
        jobs.advance(sid)  # partial progress, then "restart"
    mid = load(sid)
    assert mid.status == "running"
    run_to_end(sid)  # a fresh session continues from stored state
    scan = load(sid)
    assert scan.status == "completed"
    assert scan.pages_crawled == 31
    db = SessionLocal()
    assert db.query(CrawlPage).filter_by(scan_id=sid).count() == 31  # no duplicates after resume
    db.close()


def test_unreachable_homepage_is_critical_and_scores_zero(monkeypatch):
    async def down(url, want_body=False, timeout=10.0):
        return FetchResult(url=url, status=None, final_url=url, elapsed_ms=9000, error="timeout")

    monkeypatch.setattr(pipeline, "safe_fetch", down)
    sid, site_id, _ = new_scan("down@example.com")
    run_to_end(sid)
    scan = load(sid)
    assert scan.status == "completed"
    assert scan.health_score == 0.0
    assert any(i[0] == "availability" and i[1] == "Homepage is not reachable" for i in issues_for(site_id))


def test_scan_detail_exposes_progress_and_coverage(monkeypatch):
    pages = {"/": html(links=["/a"]), "/a": html()}
    make_site(monkeypatch, pages)
    sid, site_id, data = new_scan("detail@example.com")
    run_to_end(sid)
    r = client.get(f"/api/scans/{sid}", headers={"Authorization": f"Bearer {data['token']}"})
    body = r.json()
    assert r.status_code == 200
    assert body["coverage"]["full"] is True
    assert body["progress"]["pages_checked"] == 2
    assert "robots_text" not in body["summary"]
    assert body["phase"] == "done"


def test_finished_scan_does_not_reprocess(monkeypatch):
    make_site(monkeypatch, {"/": html()})
    sid, _, _ = new_scan("idem@example.com")
    run_to_end(sid)
    assert jobs.advance(sid) is True
    assert load(sid).status == "completed"
