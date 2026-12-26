"""Runs a scan and persists the results. Invoked from a background task today;
move this function behind a Redis queue (RQ/Celery) worker on Render next."""

import asyncio
import hashlib

from app.db import SessionLocal
from app.models import Issue, Scan, ScanLink, Website, utcnow
from app.scanner.engine import run_scan


def _fingerprint(category: str, affected: str, source: str) -> str:
    return hashlib.sha256(f"{category}|{affected}|{source}".encode()).hexdigest()


def run_scan_job(scan_id: str) -> None:
    db = SessionLocal()
    try:
        scan = db.get(Scan, scan_id)
        if scan is None:
            return
        site = db.get(Website, scan.website_id)
        scan.status = "running"
        db.commit()
        try:
            data = asyncio.run(run_scan(site.url))
            if data.get("fatal") or data.get("homepage") is None:
                raise RuntimeError(data.get("fatal", "scan could not start"))
            facts = data["facts"]
            score = data["score"]
            scan.homepage_status = data["homepage"]["status"]
            scan.response_ms = data["homepage"]["response_ms"]
            scan.health_score = score["overall"]
            scan.provisional = score["provisional"]
            scan.score_breakdown = score
            scan.links_checked = facts.get("links_checked") or 0
            scan.summary = {"page": data.get("page"), "tls": data.get("tls"),
                            "missing_headers": data.get("missing_headers"), "facts": facts}
            for row in data["links"][:2000]:
                db.add(ScanLink(scan_id=scan.id, **row))

            now = utcnow()
            seen: set[str] = set()
            for raw in data["issues_raw"]:
                fp = _fingerprint(raw["category"], raw["affected_url"], raw["source_url"])
                seen.add(fp)
                issue = db.query(Issue).filter_by(website_id=site.id, fingerprint=fp).first()
                if issue is None:
                    issue = Issue(website_id=site.id, fingerprint=fp, first_seen=now)
                    db.add(issue)
                elif issue.status == "needs_verification" or issue.status == "resolved":
                    issue.status = "open"  # recurring issue reopens
                issue.category = raw["category"]
                issue.severity = raw["severity"]
                issue.title = raw["title"][:255]
                issue.affected_url = raw["affected_url"][:2048]
                issue.source_url = raw["source_url"][:2048]
                issue.detail = raw["detail"]
                issue.evidence = raw.get("evidence")
                issue.recommended_fix = raw["fix"]
                issue.last_seen = now
            # Issues absent from this scan must be verified before they count as fixed.
            for issue in db.query(Issue).filter_by(website_id=site.id, status="open").all():
                if issue.fingerprint not in seen:
                    issue.status = "needs_verification"
            scan.status = "completed"
        except Exception as exc:  # noqa: BLE001 - recorded on the scan for the user
            scan.status = "failed"
            scan.error = str(exc)[:500]
        scan.finished_at = utcnow()
        db.commit()
    finally:
        db.close()
