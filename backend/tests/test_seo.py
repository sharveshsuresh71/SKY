import asyncio

from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import Issue, Scan
from app.scanner import jobs
from app.scanner.analysis import seo_checks

client = TestClient(app)
PW = "correct-horse-battery"


def page(links=(), title="Page", desc="d", canonical=True, h1=1):
    head = f"<title>{title}</title>" if title else ""
    if desc:
        head += f'<meta name="description" content="{desc}">'
    if canonical:
        head += '<link rel="canonical" href="https://8.8.8.8/">'
    h = "<h1>x</h1>" * h1
    return f"<html><head>{head}</head><body>{h}" + "".join(f'<a href="{l}">x</a>' for l in links) + "</body></html>"


def test_seo_checks_run_on_every_page_not_just_homepage():
    pages = {
        "https://8.8.8.8/": {"title": "Home", "meta_description": "d", "canonical": "c", "h1_count": 1},
        "https://8.8.8.8/about": {"title": "", "meta_description": "", "canonical": "", "h1_count": 2},
        "https://8.8.8.8/blog": {"title": "Home", "meta_description": "d", "canonical": "c", "h1_count": 1},
    }
    out = seo_checks(pages, "https://8.8.8.8/", robots_ok=True, sitemap_ok=True)
    keys = {i["key"] for i in out["issues"]}
    # Problems found only on a non-homepage page are reported.
    assert "seo:title-missing" in keys
    assert "seo:meta-description-missing" in keys
    assert "seo:canonical-missing" in keys
    assert "seo:h1" in keys
    assert "seo:duplicate-title" in keys
    missing_title = next(i for i in out["issues"] if i["key"] == "seo:title-missing")
    assert missing_title["evidence"]["pages"] == ["https://8.8.8.8/about"]
    assert out["score_points"] < 5


def test_clean_site_scores_full_seo():
    pages = {f"https://8.8.8.8/{p}": {"title": f"T{p}", "meta_description": "d", "canonical": "c", "h1_count": 1}
             for p in ("", "a", "b")}
    out = seo_checks(pages, "https://8.8.8.8/", robots_ok=True, sitemap_ok=True)
    assert out["issues"] == []
    assert out["score_points"] == 5.0


def test_no_html_means_seo_is_unmeasured():
    out = seo_checks({}, "https://8.8.8.8/", robots_ok=True, sitemap_ok=True)
    assert out["score_points"] is None


def test_several_issues_from_one_source_are_all_saved():
    """Regression: issues sharing a category and URL must not collide on fingerprint."""
    from datetime import datetime, timezone
    from app.models import Website
    signup = client.post("/api/auth/register", json={"email": "seo-save@example.com", "password": PW, "name": "n", "organization_name": "o"}).json()
    h = {"Authorization": f"Bearer {signup['token']}"}
    site = client.post("/api/websites", params={"org_id": signup["organization_id"]}, headers=h, json={"url": "https://8.8.8.8"}).json()
    base = "https://8.8.8.8/"
    raw = [
        {"category": "security_header", "severity": "low", "title": "Missing strict-transport-security header",
         "affected_url": base, "source_url": base, "detail": "d", "evidence": {}, "fix": "f"},
        {"category": "security_header", "severity": "low", "title": "Missing x-frame-options header",
         "affected_url": base, "source_url": base, "detail": "d", "evidence": {}, "fix": "f"},
        {"category": "seo", "severity": "low", "key": "seo:meta-description-missing", "title": "Missing meta description on 1 page(s)",
         "affected_url": base, "source_url": base, "detail": "d", "evidence": {}, "fix": "f"},
        {"category": "seo", "severity": "medium", "key": "seo:title-missing", "title": "Missing page title on 1 page(s)",
         "affected_url": base, "source_url": base, "detail": "d", "evidence": {}, "fix": "f"},
    ]
    db = SessionLocal()
    site_obj = db.get(Website, site["id"])
    jobs.persist_issues(db, site_obj, raw, datetime.now(timezone.utc))
    db.commit()
    assert db.query(Issue).filter_by(website_id=site["id"]).count() == 4
    db.close()


def test_homepage_profile_identifies_ecommerce_from_visible_evidence():
    from app.scanner.analysis import analyze_html, describe_website

    html = """<html><head><title>Northstar Store</title>
    <meta name='description' content='Shop outdoor equipment online'></head>
    <body><h1>Shop outdoor gear</h1><p>Add to cart and checkout securely.</p></body></html>"""
    page = analyze_html("https://example.com", html)
    profile = describe_website(page["title"], page["meta_description"], page["headings"], page["text_sample"])

    assert profile["site_type"] == "E-commerce"
    assert "sell products" in profile["purpose"]
    assert profile["confidence"] == "high"


def test_homepage_profile_does_not_claim_specific_purpose_without_signals():
    from app.scanner.analysis import describe_website

    profile = describe_website("Welcome", "", [], "Welcome to our website")
    assert profile["confidence"] == "low"
    assert profile["site_type"] == "Business / Informational website"
