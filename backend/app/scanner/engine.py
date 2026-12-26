"""Scan workflow. Homepage plus same-host discovery, bounded by explicit limits."""

import asyncio
from urllib.parse import urljoin, urlsplit

from app.scanner.analysis import SECURITY_HEADERS, analyze_html, classify_status, compute_score, same_host
from app.scanner.tls import check_tls
from app.security.fetcher import FetchResult, safe_fetch
from app.security.ssrf import UnsafeURL, validate_target

INTERNAL_LIMIT = 100
EXTERNAL_LIMIT = 40
RESOURCE_LIMIT = 40
CONCURRENCY = 8


async def _check(url: str, source: str, kind: str, cache: dict, sem: asyncio.Semaphore) -> dict:
    if url not in cache:
        async with sem:
            cache[url] = await safe_fetch(url, want_body=False, timeout=8.0)
    f: FetchResult = cache[url]
    cls = classify_status(f.status, f.error, bool(f.chain))
    return {
        "source_url": source,
        "destination_url": url,
        "kind": kind,
        "status_code": f.status,
        "redirect_to": f.final_url if f.chain else None,
        "response_ms": f.elapsed_ms,
        "classification": cls,
        "error": f.error,
    }


async def run_scan(site_url: str) -> dict:
    try:
        target = validate_target(site_url)
    except UnsafeURL as exc:
        return {"fatal": str(exc), "homepage": None}

    home = await safe_fetch(site_url, want_body=True, timeout=12.0)
    base = home.final_url or site_url
    result: dict = {
        "homepage": {
            "status": home.status,
            "final_url": home.final_url,
            "response_ms": home.elapsed_ms,
            "error": home.error,
            "redirect_chain": home.chain,
        },
        "links": [],
        "issues_raw": [],
        "facts": {},
    }
    facts = result["facts"]
    facts["homepage_status"] = home.status
    facts["response_ms"] = home.elapsed_ms if home.status is not None else None
    facts["homepage_up"] = home.status is not None and 200 <= home.status < 400

    if home.status is None:
        result["issues_raw"].append({
            "category": "availability", "severity": "critical",
            "title": "Homepage is not reachable",
            "affected_url": site_url, "source_url": site_url,
            "detail": f"The homepage request failed: {home.error}.",
            "evidence": {"error": home.error, "elapsed_ms": home.elapsed_ms},
            "fix": "Check that the server is running, DNS points to the right host and the firewall allows HTTP(S).",
        })
        for key in ("links_checked", "broken_links", "https", "tls_valid", "days_to_expiry",
                    "missing_security_headers", "seo_passed"):
            facts[key] = None
        result["score"] = compute_score(facts)
        return result

    if home.status >= 500:
        result["issues_raw"].append({
            "category": "availability", "severity": "critical",
            "title": f"Homepage returned HTTP {home.status}",
            "affected_url": base, "source_url": base,
            "detail": "The homepage responded with a server error.",
            "evidence": {"status": home.status, "final_url": base},
            "fix": "Check server logs for the failing request and recent deployments.",
        })
    if home.status == 429 or home.status in (401, 403):
        result["issues_raw"].append({
            "category": "availability", "severity": "informational",
            "title": f"Homepage returned HTTP {home.status}",
            "affected_url": base, "source_url": base,
            "detail": "This may be intentional bot protection. SKY reports the observed status and does not treat it as broken.",
            "evidence": {"status": home.status},
            "fix": "If this is unexpected, allow the SKY user agent or check your WAF rules.",
        })

    html = home.body.decode("utf-8", errors="replace") if "html" in home.headers.get("content-type", "html") else ""
    page = analyze_html(base, html) if html else {"title": "", "meta_description": "", "canonical": "", "links": [], "resources": [], "h1_count": 0}

    # Links
    internal = [u for u in page["links"] if same_host(u, base)][:INTERNAL_LIMIT]
    external = [u for u in page["links"] if not same_host(u, base)][:EXTERNAL_LIMIT]
    resources = page["resources"][:RESOURCE_LIMIT]

    cache: dict[str, FetchResult] = {}
    sem = asyncio.Semaphore(CONCURRENCY)
    tasks = [_check(u, base, "internal", cache, sem) for u in internal]
    tasks += [_check(u, base, "external", cache, sem) for u in external]
    tasks += [_check(u, base, "resource", cache, sem) for u in resources]
    rows = await asyncio.gather(*tasks)
    result["links"] = rows

    link_rows = [r for r in rows if r["kind"] != "resource"]
    broken_rows = [r for r in link_rows if r["classification"] == "broken"]
    facts["links_checked"] = len(link_rows)
    facts["broken_links"] = len(broken_rows)
    for r in broken_rows:
        result["issues_raw"].append({
            "category": "broken_link", "severity": "high" if r["kind"] == "internal" else "medium",
            "title": f"Broken {r['kind']} link (HTTP {r['status_code'] or r['error']})",
            "affected_url": r["destination_url"], "source_url": r["source_url"],
            "detail": f"The link on {r['source_url']} points to {r['destination_url']}, which returned {r['status_code'] or r['error']}.",
            "evidence": {k: r[k] for k in ("status_code", "error", "response_ms", "classification")},
            "fix": ("Update or remove this link, or add a redirect from the old path to the new page."
                    if r["kind"] == "internal" else "Replace the external link with a working destination or remove it."),
        })
    for r in rows:
        if r["kind"] == "resource" and r["classification"] == "broken":
            result["issues_raw"].append({
                "category": "missing_resource", "severity": "medium",
                "title": f"Missing resource (HTTP {r['status_code'] or r['error']})",
                "affected_url": r["destination_url"], "source_url": r["source_url"],
                "detail": f"{r['source_url']} references {r['destination_url']}, which could not be loaded.",
                "evidence": {"status_code": r["status_code"], "error": r["error"]},
                "fix": "Restore the file, correct the path, or remove the reference.",
            })
    for r in link_rows:
        if r["classification"] == "redirected" and r["redirect_to"]:
            pass  # reported in the links table; redirects are informational

    # Mixed content
    if urlsplit(base).scheme == "https":
        insecure = [r for r in rows if r["destination_url"].startswith("http://")]
        if insecure:
            result["issues_raw"].append({
                "category": "mixed_content", "severity": "medium",
                "title": f"{len(insecure)} insecure resource(s) on an HTTPS page",
                "affected_url": insecure[0]["destination_url"], "source_url": base,
                "detail": "Browsers may block or warn about HTTP resources loaded by an HTTPS page.",
                "evidence": {"examples": [r["destination_url"] for r in insecure[:5]]},
                "fix": "Change these references to https:// or protocol-relative URLs.",
            })

    # TLS
    if urlsplit(base).scheme == "https":
        facts["https"] = True
        tls = await asyncio.to_thread(check_tls, target.ip, target.host, target.port)
        result["tls"] = tls
        facts["tls_valid"] = tls.get("valid")
        facts["days_to_expiry"] = tls.get("days_left") if tls.get("valid") else None
        if not tls.get("valid"):
            result["issues_raw"].append({
                "category": "ssl", "severity": "critical",
                "title": "SSL certificate verification failed",
                "affected_url": base, "source_url": base,
                "detail": tls.get("error") or "The certificate could not be verified.",
                "evidence": tls,
                "fix": "Renew or correct the certificate chain and make sure it covers this hostname.",
            })
        elif tls["days_left"] < 30:
            sev = "critical" if tls["days_left"] < 7 else "high"
            result["issues_raw"].append({
                "category": "ssl", "severity": sev,
                "title": f"SSL certificate expires in {tls['days_left']} days",
                "affected_url": base, "source_url": base,
                "detail": f"The certificate from {tls['issuer']} expires {tls['expires_at']}.",
                "evidence": tls,
                "fix": "Renew the certificate. If you use automatic renewal, check that the last renewal succeeded.",
            })
    else:
        facts["https"] = False
        facts["tls_valid"] = None
        facts["days_to_expiry"] = None
        result["issues_raw"].append({
            "category": "ssl", "severity": "high",
            "title": "Site is served without HTTPS",
            "affected_url": base, "source_url": base,
            "detail": "The homepage was loaded over plain HTTP.",
            "evidence": {"final_url": base},
            "fix": "Enable HTTPS with a free certificate and redirect HTTP to HTTPS.",
        })

    # Security headers
    missing = [h for h in SECURITY_HEADERS if h not in home.headers]
    facts["missing_security_headers"] = len(missing)
    result["missing_headers"] = missing
    for h in missing:
        result["issues_raw"].append({
            "category": "security_header", "severity": "low",
            "title": f"Missing {h} header",
            "affected_url": base, "source_url": base,
            "detail": f"The homepage response does not include the {h} header.",
            "evidence": {"headers_present": sorted(home.headers.keys())[:40]},
            "fix": SECURITY_HEADERS[h],
        })

    # SEO and metadata
    async def fetch_text(path: str) -> FetchResult:
        return await safe_fetch(urljoin(base, path), want_body=True, timeout=8.0)

    robots, sitemap = await asyncio.gather(fetch_text("/robots.txt"), fetch_text("/sitemap.xml"))
    robots_ok = robots.status == 200
    sitemap_ok = sitemap.status == 200 and (b"<urlset" in sitemap.body or b"<sitemapindex" in sitemap.body)
    if not robots_ok:
        result["issues_raw"].append({
            "category": "seo", "severity": "low",
            "title": "robots.txt not found" if robots.status == 404 else "robots.txt could not be read",
            "affected_url": robots.url, "source_url": base,
            "detail": f"Requesting robots.txt returned {robots.status or robots.error}.",
            "evidence": {"status": robots.status, "error": robots.error},
            "fix": "Add a robots.txt file at the site root, even if it only allows all crawlers.",
        })
    if not sitemap_ok:
        result["issues_raw"].append({
            "category": "seo", "severity": "low",
            "title": "sitemap.xml missing or invalid",
            "affected_url": sitemap.url, "source_url": base,
            "detail": f"sitemap.xml returned {sitemap.status or sitemap.error} or did not contain a valid sitemap root.",
            "evidence": {"status": sitemap.status, "error": sitemap.error},
            "fix": "Publish a sitemap.xml listing your canonical URLs and reference it from robots.txt.",
        })
    checks = [bool(page["title"]), bool(page["meta_description"]), bool(page["canonical"]), robots_ok, sitemap_ok]
    facts["seo_passed"] = sum(checks)
    if not page["title"]:
        result["issues_raw"].append({"category": "seo", "severity": "medium", "title": "Missing page title",
            "affected_url": base, "source_url": base, "detail": "The homepage has no <title> element.",
            "evidence": {}, "fix": "Add a unique, descriptive <title> to the page head."})
    if not page["meta_description"]:
        result["issues_raw"].append({"category": "seo", "severity": "low", "title": "Missing meta description",
            "affected_url": base, "source_url": base, "detail": "The homepage has no meta description.",
            "evidence": {}, "fix": "Add <meta name=\"description\" content=\"...\"> with a short summary of the page."})
    if not page["canonical"]:
        result["issues_raw"].append({"category": "seo", "severity": "low", "title": "Missing canonical link",
            "affected_url": base, "source_url": base, "detail": "The homepage has no rel=canonical link.",
            "evidence": {}, "fix": f"Add <link rel=\"canonical\" href=\"{base}\"> to the head."})
    result["page"] = {k: page.get(k) for k in ("title", "meta_description", "canonical", "h1_count")}
    result["score"] = compute_score(facts)
    return result
