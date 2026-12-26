"""Scan workflow: homepage, robots/sitemap, bounded same-host crawl, link and
resource checks, TLS, security headers, SEO, issues and score."""

import asyncio
from urllib.parse import urljoin, urlsplit

from app.config import settings
from app.plans import limits_for
from app.scanner.analysis import SECURITY_HEADERS, analyze_html, classify_status, compute_score, same_host, seo_checks
from app.scanner.crawler import crawl, normalize
from app.scanner.tls import check_tls
from app.security.fetcher import FetchResult, safe_fetch
from app.security.ssrf import UnsafeURL, validate_target

INTERNAL_LIMIT = 500
EXTERNAL_LIMIT = 100
RESOURCE_LIMIT = 300
CONCURRENCY = 8
EVIDENCE_SOURCES = 10


async def _check(url: str, kind: str, cache: dict, sem: asyncio.Semaphore) -> FetchResult:
    key = normalize(url)
    if key not in cache:
        async with sem:
            cache[key] = await safe_fetch(url, want_body=False, timeout=8.0)
    return cache[key]


async def run_scan(site_url: str, max_pages: int | None = None, plan: str = "free") -> dict:
    try:
        target = validate_target(site_url)
    except UnsafeURL as exc:
        return {"fatal": str(exc), "homepage": None}
    max_pages = max_pages or limits_for(plan)["crawl_pages"]

    home = await safe_fetch(site_url, want_body=True, timeout=12.0)
    base = home.final_url or site_url
    result: dict = {
        "homepage": {"status": home.status, "final_url": home.final_url, "response_ms": home.elapsed_ms,
                     "error": home.error, "redirect_chain": home.chain},
        "links": [], "issues_raw": [], "facts": {},
    }
    facts = result["facts"]
    facts["homepage_status"] = home.status
    facts["response_ms"] = home.elapsed_ms if home.status is not None else None
    facts["homepage_up"] = home.status is not None and 200 <= home.status < 400

    if home.status is None:
        result["issues_raw"].append({
            "category": "availability", "severity": "critical", "title": "Homepage is not reachable",
            "affected_url": site_url, "source_url": site_url,
            "detail": f"The homepage request failed: {home.error}.",
            "evidence": {"error": home.error, "elapsed_ms": home.elapsed_ms},
            "fix": "Check that the server is running, DNS points to the right host and the firewall allows HTTP(S).",
        })
        for key in ("links_checked", "broken_links", "https", "tls_valid", "days_to_expiry",
                    "missing_security_headers", "seo_passed"):
            facts[key] = None
        result["pages_crawled"] = 0
        result["score"] = compute_score(facts)
        return result

    if home.status >= 500:
        result["issues_raw"].append({
            "category": "availability", "severity": "critical", "title": f"Homepage returned HTTP {home.status}",
            "affected_url": base, "source_url": base, "detail": "The homepage responded with a server error.",
            "evidence": {"status": home.status, "final_url": base},
            "fix": "Check server logs for the failing request and recent deployments.",
        })
    if home.status in (401, 403, 429):
        result["issues_raw"].append({
            "category": "availability", "severity": "informational", "title": f"Homepage returned HTTP {home.status}",
            "affected_url": base, "source_url": base,
            "detail": "This may be intentional bot protection. SKY reports the observed status and does not treat it as broken.",
            "evidence": {"status": home.status},
            "fix": "If this is unexpected, allow the SKY user agent or check your WAF rules.",
        })

    html = home.body.decode("utf-8", errors="replace") if "html" in home.headers.get("content-type", "html") else ""
    page = analyze_html(base, html) if html else {"title": "", "meta_description": "", "canonical": "",
                                                    "links": [], "resources": [], "h1_count": 0}

    robots, sitemap = await asyncio.gather(
        safe_fetch(urljoin(base, "/robots.txt"), want_body=True, timeout=8.0),
        safe_fetch(urljoin(base, "/sitemap.xml"), want_body=True, timeout=8.0),
    )
    robots_ok = robots.status == 200
    sitemap_ok = sitemap.status == 200 and (b"<urlset" in sitemap.body or b"<sitemapindex" in sitemap.body)

    async def fetch_page(u: str) -> FetchResult:
        return await safe_fetch(u, want_body=True, timeout=8.0)

    crawl_result = await crawl(base, html, robots.body if robots_ok else b"", fetch_page, max_pages=max_pages)
    pages = crawl_result["pages"]
    result["pages_crawled"] = crawl_result["pages_crawled"]
    result["crawl"] = {"max_pages": max_pages, "skipped_robots": crawl_result["skipped_robots"],
                       "truncated": crawl_result["truncated"], "links_not_followed": crawl_result["links_not_followed"]}

    # Gather unique link destinations with the first page each one was found on.
    internal: dict[str, str] = {}
    external: dict[str, str] = {}
    resources: dict[str, str] = {}
    for page_url, data in pages.items():
        for link in data["links"]:
            if same_host(link, base):
                internal.setdefault(normalize(link), (link, page_url))
            else:
                external.setdefault(normalize(link), (link, page_url))
        for res in data["resources"]:
            resources.setdefault(normalize(res), (res, page_url))
    internal_items = list(internal.values())[:INTERNAL_LIMIT]
    external_items = list(external.values())[:EXTERNAL_LIMIT]
    resource_items = list(resources.values())[:RESOURCE_LIMIT]

    cache: dict[str, FetchResult] = {}
    sem = asyncio.Semaphore(CONCURRENCY)

    async def check(item: tuple[str, str], kind: str) -> dict:
        url, source = item
        f = await _check(url, kind, cache, sem)
        had_redirect = bool(f.chain)
        return {
            "source_url": source, "destination_url": url, "kind": kind, "status_code": f.status,
            "redirect_to": f.final_url if had_redirect else None, "response_ms": f.elapsed_ms,
            "classification": classify_status(f.status, f.error, had_redirect), "error": f.error,
        }

    rows = await asyncio.gather(
        *[check(i, "internal") for i in internal_items],
        *[check(i, "external") for i in external_items],
        *[check(i, "resource") for i in resource_items],
    )
    result["links"] = rows
    link_rows = [r for r in rows if r["kind"] != "resource"]
    facts["links_checked"] = len(link_rows)

    # One issue per broken destination, with every page that links to it as evidence.
    broken_by_dest: dict[str, list[dict]] = {}
    for r in link_rows:
        if r["classification"] == "broken":
            broken_by_dest.setdefault(r["destination_url"], []).append(r)
    facts["broken_links"] = len(broken_by_dest)
    for dest, rs in broken_by_dest.items():
        first = rs[0]
        sources = [r["source_url"] for r in rs][:EVIDENCE_SOURCES]
        result["issues_raw"].append({
            "category": "broken_link", "severity": "high" if first["kind"] == "internal" else "medium",
            "title": f"Broken {first['kind']} link (HTTP {first['status_code'] or first['error']})",
            "affected_url": dest, "source_url": first["source_url"],
            "detail": f"{len(rs)} page(s) link to {dest}, which returned {first['status_code'] or first['error']}.",
            "evidence": {"linking_pages": sources, "status_code": first["status_code"], "error": first["error"],
                         "response_ms": first["response_ms"], "pages_linking": len(rs)},
            "fix": ("Update or remove these links, or add a redirect from the old path to the new page."
                    if first["kind"] == "internal" else "Replace the external link with a working destination or remove it."),
        })

    missing_res: dict[str, list[dict]] = {}
    for r in rows:
        if r["kind"] == "resource" and r["classification"] == "broken":
            missing_res.setdefault(r["destination_url"], []).append(r)
    for dest, rs in missing_res.items():
        result["issues_raw"].append({
            "category": "missing_resource", "severity": "medium",
            "title": f"Missing resource (HTTP {rs[0]['status_code'] or rs[0]['error']})",
            "affected_url": dest, "source_url": rs[0]["source_url"],
            "detail": f"{len(rs)} page(s) reference {dest}, which could not be loaded.",
            "evidence": {"referencing_pages": [r["source_url"] for r in rs][:EVIDENCE_SOURCES],
                         "status_code": rs[0]["status_code"], "error": rs[0]["error"]},
            "fix": "Restore the file, correct the path, or remove the reference.",
        })

    if urlsplit(base).scheme == "https":
        insecure = [r for r in rows if r["destination_url"].startswith("http://")]
        if insecure:
            result["issues_raw"].append({
                "category": "mixed_content", "severity": "medium",
                "title": f"{len(insecure)} insecure resource(s) on an HTTPS page",
                "affected_url": insecure[0]["destination_url"], "source_url": insecure[0]["source_url"],
                "detail": "Browsers may block or warn about HTTP resources loaded by an HTTPS page.",
                "evidence": {"examples": [r["destination_url"] for r in insecure[:5]]},
                "fix": "Change these references to https:// or protocol-relative URLs.",
            })

    if urlsplit(base).scheme == "https":
        facts["https"] = True
        tls = await asyncio.to_thread(check_tls, target.ip, target.host, target.port)
        result["tls"] = tls
        facts["tls_valid"] = tls.get("valid")
        facts["days_to_expiry"] = tls.get("days_left") if tls.get("valid") else None
        if not tls.get("valid"):
            result["issues_raw"].append({
                "category": "ssl", "severity": "critical", "title": "SSL certificate verification failed",
                "affected_url": base, "source_url": base, "detail": tls.get("error") or "The certificate could not be verified.",
                "evidence": tls, "fix": "Renew or correct the certificate chain and make sure it covers this hostname.",
            })
        elif tls["days_left"] < 30:
            sev = "critical" if tls["days_left"] < 7 else "high"
            result["issues_raw"].append({
                "category": "ssl", "severity": sev, "title": f"SSL certificate expires in {tls['days_left']} days",
                "affected_url": base, "source_url": base,
                "detail": f"The certificate from {tls['issuer']} expires {tls['expires_at']}.",
                "evidence": tls, "fix": "Renew the certificate. If you use automatic renewal, check that the last renewal succeeded.",
            })
    else:
        facts["https"] = False
        facts["tls_valid"] = None
        facts["days_to_expiry"] = None
        result["issues_raw"].append({
            "category": "ssl", "severity": "high", "title": "Site is served without HTTPS",
            "affected_url": base, "source_url": base, "detail": "The homepage was loaded over plain HTTP.",
            "evidence": {"final_url": base}, "fix": "Enable HTTPS with a free certificate and redirect HTTP to HTTPS.",
        })

    missing = [h for h in SECURITY_HEADERS if h not in home.headers]
    facts["missing_security_headers"] = len(missing)
    result["missing_headers"] = missing
    for h in missing:
        result["issues_raw"].append({
            "category": "security_header", "severity": "low", "title": f"Missing {h} header",
            "affected_url": base, "source_url": base,
            "detail": f"The homepage response does not include the {h} header.",
            "evidence": {"headers_present": sorted(home.headers.keys())[:40]}, "fix": SECURITY_HEADERS[h],
        })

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
            "category": "seo", "severity": "low", "title": "sitemap.xml missing or invalid",
            "affected_url": sitemap.url, "source_url": base,
            "detail": f"sitemap.xml returned {sitemap.status or sitemap.error} or had no valid sitemap root.",
            "evidence": {"status": sitemap.status, "error": sitemap.error},
            "fix": "Publish a sitemap.xml listing your canonical URLs and reference it from robots.txt.",
        })
    seo = seo_checks(pages, base, robots_ok, sitemap_ok)
    facts["seo_passed"] = seo["score_points"]
    result["issues_raw"].extend(seo["issues"])
    result["seo"] = {"pages_checked": len(pages)}

    result["page"] = {k: page.get(k) for k in ("title", "meta_description", "canonical", "h1_count")}
    result["page"]["pages_checked"] = len(pages)
    result["score"] = compute_score(facts)
    return result
