"""Scan jobs: drive the pipeline one step at a time, finalize results into issues
and a score, and send alerts. Each step is idempotent, so a retried job is safe."""

import hashlib

from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.models import CrawlPage, Issue, LinkCheck, Organization, Scan, Website, utcnow
from app.notify import notify_org
from app.queue import enqueue
from app.scanner import pipeline
from app.scanner.analysis import SECURITY_HEADERS, compute_score, seo_checks
from app.scanner.tls import check_tls
from app.security.ssrf import UnsafeURL

EVIDENCE = 20


def fingerprint(category: str, key: str, affected: str, source: str) -> str:
    """Identity of an issue within a website. `key` separates checks that share a
    category and URL, such as two missing security headers on the homepage."""
    return hashlib.sha256(f"{category}|{key}|{affected}|{source}".encode()).hexdigest()


def persist_issues(db: Session, site: Website, raw_list: list[dict], now) -> None:
    seen: set[str] = set()
    alerts: list[dict] = []
    for raw in raw_list:
        fp = fingerprint(raw["category"], raw.get("key") or raw["title"], raw["affected_url"], raw["source_url"])
        seen.add(fp)
        issue = db.query(Issue).filter_by(website_id=site.id, fingerprint=fp).first()
        new_episode = False
        if issue is None:
            issue = Issue(website_id=site.id, fingerprint=fp, first_seen=now)
            db.add(issue)
            new_episode = True
        elif issue.status in ("needs_verification", "resolved"):
            issue.status = "open"
            issue.reopen_count += 1
            new_episode = True
        issue.category = raw["category"]
        issue.severity = raw["severity"]
        issue.title = raw["title"][:255]
        issue.affected_url = raw["affected_url"][:2048]
        issue.source_url = raw["source_url"][:2048]
        issue.detail = raw["detail"]
        issue.evidence = raw.get("evidence")
        issue.recommended_fix = raw["fix"]
        issue.last_seen = now
        db.flush()
        if new_episode and raw["severity"] in ("critical", "high"):
            alerts.append({"fp": fp, "reopen": issue.reopen_count, "title": raw["title"],
                           "severity": raw["severity"], "url": raw["affected_url"]})
    for issue in db.query(Issue).filter_by(website_id=site.id, status="open").all():
        if issue.fingerprint not in seen:
            issue.status = "needs_verification"
    db.flush()
    for a in alerts:
        notify_org(db, site.organization_id, kind="issue",
                   title=f"{a['severity'].title()} issue on {site.host}: {a['title']}",
                   body=f"Website: {site.url}\nIssue: {a['title']}\nAffected: {a['url']}\nView details in SKY.",
                   dedupe_key=f"issue:{a['fp']}:{a['reopen']}")


def finalize(db: Session, scan: Scan) -> None:
    site = db.get(Website, scan.website_id)
    s = scan.summary
    home = s["homepage"]
    base = s["base"]
    now = utcnow()
    issues: list[dict] = []

    if home["status"] is None:
        issues.append({"category": "availability", "severity": "critical", "title": "Homepage is not reachable",
                       "affected_url": base, "source_url": base,
                       "detail": f"The homepage request failed: {home['error']}.",
                       "evidence": {"error": home["error"]},
                       "fix": "Check that the server is running, DNS points to the right host and the firewall allows HTTP(S)."})
        facts = {k: None for k in ("links_checked", "broken_links", "https", "tls_valid", "days_to_expiry",
                                   "missing_security_headers", "seo_passed", "response_ms")}
        facts.update({"homepage_status": None, "homepage_up": False})
        return _complete(db, scan, site, issues, facts, now, tls=None, pages_crawled=0, page={})

    facts = {"homepage_status": home["status"], "response_ms": home["response_ms"], "homepage_up": 200 <= home["status"] < 400}
    if home["status"] >= 500:
        issues.append({"category": "availability", "severity": "critical", "title": f"Homepage returned HTTP {home['status']}",
                       "affected_url": base, "source_url": base, "detail": "The homepage responded with a server error.",
                       "evidence": {"status": home["status"]},
                       "fix": "Check server logs for the failing request and recent deployments."})
    if home["status"] in (401, 403, 429):
        issues.append({"category": "availability", "severity": "informational", "title": f"Homepage returned HTTP {home['status']}",
                       "affected_url": base, "source_url": base,
                       "detail": "This may be intentional bot protection. SKY reports the observed status and does not treat it as broken.",
                       "evidence": {"status": home["status"]},
                       "fix": "If this is unexpected, allow the SKY user agent or check your WAF rules."})

    link_q = db.query(LinkCheck).filter(LinkCheck.scan_id == scan.id)
    facts["links_checked"] = link_q.filter(LinkCheck.kind != "resource").count()
    broken_links = link_q.filter(LinkCheck.kind != "resource", LinkCheck.classification == "broken").all()
    facts["broken_links"] = len(broken_links)
    for r in broken_links:
        issues.append({
            "category": "broken_link", "severity": "high" if r.kind == "internal" else "medium",
            "title": f"Broken {r.kind} link (HTTP {r.status_code or r.error})",
            "affected_url": r.dest_url, "source_url": (r.sources or [base])[0],
            "detail": f"{r.source_count} page(s) link to {r.dest_url}, which returned {r.status_code or r.error}.",
            "evidence": {"linking_pages": r.sources, "linking_page_count": r.source_count,
                         "status_code": r.status_code, "error": r.error, "response_ms": r.response_ms},
            "fix": ("Update or remove these links, or add a redirect from the old path to the new page."
                    if r.kind == "internal" else "Replace the external link with a working destination or remove it."),
        })

    for r in link_q.filter(LinkCheck.kind == "resource", LinkCheck.classification == "broken").all():
        issues.append({
            "category": "missing_resource", "severity": "medium",
            "title": f"Missing resource (HTTP {r.status_code or r.error})",
            "affected_url": r.dest_url, "source_url": (r.sources or [base])[0],
            "detail": f"{r.source_count} page(s) reference {r.dest_url}, which could not be loaded.",
            "evidence": {"referencing_pages": r.sources, "referencing_page_count": r.source_count,
                         "status_code": r.status_code, "error": r.error},
            "fix": "Restore the file, correct the path, or remove the reference.",
        })

    tls = None
    if s["scheme"] == "https":
        facts["https"] = True
        insecure = link_q.filter(LinkCheck.dest_url.like("http://%")).all()
        if insecure:
            issues.append({"category": "mixed_content", "severity": "medium",
                           "title": f"{len(insecure)} insecure resource(s) on an HTTPS page",
                           "affected_url": insecure[0].dest_url, "source_url": (insecure[0].sources or [base])[0],
                           "detail": "Browsers may block or warn about HTTP resources loaded by an HTTPS page.",
                           "evidence": {"examples": [r.dest_url for r in insecure[:5]]},
                           "fix": "Change these references to https:// or protocol-relative URLs."})
        tls = check_tls(s["ip"], s["host"], s["port"])
        facts["tls_valid"] = tls.get("valid")
        facts["days_to_expiry"] = tls.get("days_left") if tls.get("valid") else None
        if not tls.get("valid"):
            issues.append({"category": "ssl", "severity": "critical", "title": "SSL certificate verification failed",
                           "affected_url": base, "source_url": base,
                           "detail": tls.get("error") or "The certificate could not be verified.", "evidence": tls,
                           "fix": "Renew or correct the certificate chain and make sure it covers this hostname."})
        elif tls["days_left"] < 30:
            issues.append({"category": "ssl", "severity": "critical" if tls["days_left"] < 7 else "high",
                           "title": f"SSL certificate expires in {tls['days_left']} days", "affected_url": base,
                           "source_url": base, "detail": f"The certificate from {tls['issuer']} expires {tls['expires_at']}.",
                           "evidence": tls, "fix": "Renew the certificate. If you use automatic renewal, check that the last renewal succeeded."})
    else:
        facts.update({"https": False, "tls_valid": None, "days_to_expiry": None})
        issues.append({"category": "ssl", "severity": "high", "title": "Site is served without HTTPS",
                       "affected_url": base, "source_url": base, "detail": "The homepage was loaded over plain HTTP.",
                       "evidence": {"final_url": base}, "fix": "Enable HTTPS with a free certificate and redirect HTTP to HTTPS."})

    present = set(home.get("headers_present", []))
    missing = [h for h in SECURITY_HEADERS if h not in present]
    facts["missing_security_headers"] = len(missing)
    for h in missing:
        issues.append({"category": "security_header", "severity": "low", "title": f"Missing {h} header",
                       "affected_url": base, "source_url": base,
                       "detail": f"The homepage response does not include the {h} header.",
                       "evidence": {"headers_present": sorted(present)[:40]}, "fix": SECURITY_HEADERS[h]})

    if not s["robots_ok"]:
        issues.append({"category": "seo", "severity": "low",
                       "title": "robots.txt not found" if s["robots_status"] == 404 else "robots.txt could not be read",
                       "affected_url": urljoin_safe(base, "/robots.txt"), "source_url": base,
                       "detail": f"Requesting robots.txt returned {s['robots_status'] or s['robots_error']}.",
                       "evidence": {"status": s["robots_status"], "error": s["robots_error"]},
                       "fix": "Add a robots.txt file at the site root, even if it only allows all crawlers."})
    if not s["sitemap_ok"]:
        issues.append({"category": "seo", "severity": "low", "title": "sitemap.xml missing or invalid",
                       "affected_url": urljoin_safe(base, "/sitemap.xml"), "source_url": base,
                       "detail": f"sitemap.xml returned {s['sitemap_status'] or s['sitemap_error']} or had no valid sitemap root.",
                       "evidence": {"status": s["sitemap_status"], "error": s["sitemap_error"]},
                       "fix": "Publish a sitemap.xml listing your canonical URLs and reference it from robots.txt."})

    pages: dict[str, dict] = {}
    done_html = (db.query(CrawlPage).filter(CrawlPage.scan_id == scan.id, CrawlPage.state == "done",
                                            CrawlPage.is_html.is_(True)).yield_per(1000))
    for cp in done_html:
        pages[cp.final_url or cp.url] = {"title": cp.title,
                                         "meta_description": "x" if cp.has_meta_description else "",
                                         "canonical": cp.canonical, "h1_count": cp.h1_count}
    seo = seo_checks(pages, base, s["robots_ok"], s["sitemap_ok"])
    facts["seo_passed"] = seo["score_points"]
    issues.extend(seo["issues"])
    page_summary = {"title": pages.get(base, {}).get("title"), "pages_checked": len(pages)}
    return _complete(db, scan, site, issues, facts, now, tls=tls,
                     pages_crawled=db.query(CrawlPage).filter_by(scan_id=scan.id, state="done").count(),
                     page=page_summary)


def urljoin_safe(base: str, path: str) -> str:
    from urllib.parse import urljoin
    return urljoin(base, path)


def _complete(db, scan, site, issues, facts, now, *, tls, pages_crawled, page) -> None:
    score = compute_score(facts)
    persist_issues(db, site, issues, now)
    crawl = scan.summary.get("crawl", {})
    coverage = "safety_ceiling" if crawl.get("truncated") else "full"
    scan.summary = {**scan.summary, "tls": tls, "facts": facts, "page": page,
                    "missing_headers": [], "coverage": coverage,
                    "crawl": {**crawl, "coverage": coverage}}
    scan.health_score = score["overall"]
    scan.provisional = score["provisional"]
    scan.score_breakdown = score
    scan.homepage_status = facts.get("homepage_status")
    scan.response_ms = facts.get("response_ms")
    scan.pages_crawled = pages_crawled
    scan.links_checked = facts.get("links_checked") or 0
    scan.status = "completed"
    scan.phase = "done"
    scan.finished_at = now


def advance(scan_id: str) -> bool:
    """Run one pipeline step. Returns True when the scan is finished (or failed)."""
    db = SessionLocal()
    try:
        scan = db.get(Scan, scan_id)
        if scan is None or scan.status in ("completed", "failed"):
            return True
        scan.status = "running"
        try:
            if scan.phase == "queued":
                pipeline.start(db, scan)
            elif scan.phase == "crawl":
                if not pipeline.crawl_step(db, scan):
                    scan.phase = "check"
            elif scan.phase == "check":
                if not pipeline.check_step(db, scan):
                    scan.phase = "finalize"
            elif scan.phase == "finalize":
                finalize(db, scan)
            db.commit()
            return scan.phase == "done"
        except UnsafeURL as exc:
            db.rollback()
            _fail(db, scan_id, str(exc))
            return True
        except Exception as exc:  # noqa: BLE001 - recorded on the scan for the user
            db.rollback()
            _fail(db, scan_id, str(exc))
            return True
    finally:
        db.close()


def _fail(db, scan_id: str, message: str) -> None:
    scan = db.get(Scan, scan_id)
    if scan is not None:
        scan.status = "failed"
        scan.error = message[:500]
        scan.finished_at = utcnow()
        db.commit()


def run_scan_job(scan_id: str) -> None:
    """Runs one step, then queues the next. Without Redis it loops in its worker thread."""
    while True:
        if advance(scan_id):
            return
        if settings.redis_url:
            enqueue(run_scan_job, scan_id)
            return
