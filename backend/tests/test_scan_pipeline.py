import asyncio

from app.scanner import engine
from app.scanner.analysis import analyze_html
from app.security.fetcher import FetchResult

HOME = b"""<html><head><title>Acme</title><meta name="description" content="d">
<link rel="canonical" href="https://8.8.8.8/"></head>
<body><a href="/about">About</a><a href="/gone">Gone</a><a href="https://other.example/">Ext</a>
<img src="/missing.png"><a href="http://8.8.8.8/insecure">insecure</a></body></html>"""


def test_analyze_html_extracts_links_and_resources():
    page = analyze_html("https://8.8.8.8/", HOME.decode())
    assert page["title"] == "Acme"
    assert page["canonical"] == "https://8.8.8.8/"
    assert "https://8.8.8.8/about" in page["links"]
    assert "https://8.8.8.8/missing.png" in page["resources"]


def test_run_scan_reports_broken_links_and_missing_tls_gracefully(monkeypatch):
    async def fake_fetch(url, want_body=False, timeout=10.0):
        if url == "https://8.8.8.8/":
            return FetchResult(url=url, status=200, final_url=url, elapsed_ms=120.0,
                               headers={"content-type": "text/html"}, body=HOME, ip="8.8.8.8")
        if url.endswith("/gone"):
            return FetchResult(url=url, status=404, final_url=url, elapsed_ms=40.0)
        if url.endswith("/missing.png"):
            return FetchResult(url=url, status=404, final_url=url, elapsed_ms=30.0)
        if url.endswith("/robots.txt"):
            return FetchResult(url=url, status=404, final_url=url, elapsed_ms=20.0)
        if url.endswith("/sitemap.xml"):
            return FetchResult(url=url, status=200, final_url=url, elapsed_ms=20.0, body=b"<urlset></urlset>")
        return FetchResult(url=url, status=200, final_url=url, elapsed_ms=50.0)

    monkeypatch.setattr(engine, "safe_fetch", fake_fetch)
    monkeypatch.setattr(engine, "check_tls", lambda ip, host, port: {
        "valid": True, "hostname_match": True, "issuer": "Test CA", "expires_at": "2099-01-01T00:00:00+00:00",
        "days_left": 400, "error": None})

    data = asyncio.run(engine.run_scan("https://8.8.8.8/"))
    cats = [i["category"] for i in data["issues_raw"]]
    assert cats.count("broken_link") == 1          # /gone is broken, external/other is not fetched as broken
    assert "missing_resource" in cats              # /missing.png
    assert "mixed_content" in cats                 # http:// link on https page
    assert "seo" in cats                           # robots.txt 404
    assert data["facts"]["homepage_up"] is True
    assert data["facts"]["tls_valid"] is True
    assert data["score"]["provisional"] is False or data["score"]["overall"] is not None


def test_run_scan_marks_unreachable_site_as_critical(monkeypatch):
    async def down(url, want_body=False, timeout=10.0):
        return FetchResult(url=url, status=None, final_url=url, elapsed_ms=5000.0, error="timeout")

    monkeypatch.setattr(engine, "safe_fetch", down)
    data = asyncio.run(engine.run_scan("https://8.8.8.8/"))
    assert data["facts"]["homepage_up"] is False
    assert data["issues_raw"][0]["severity"] == "critical"
    assert data["score"]["categories"]["availability"] == 0.0
