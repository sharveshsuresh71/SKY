import hashlib
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth import get_current_user, membership_for, require_role
from app.ai import get_provider
from app.db import get_db
from app.queue import enqueue
from app.models import AuditLog, Issue, LinkCheck, Membership, Scan, UptimeCheck, User, Website, utcnow
from app.schemas import WebsiteIn, WebsiteOut
from app.scanner.analysis import uptime_summary
from app.scanner.jobs import run_scan_job
from app.scanner import pipeline
from app.scanner.uptime import run_uptime_check
from app.security.ssrf import UnsafeURL, normalize_url, validate_target

router = APIRouter(prefix="/api", tags=["websites"])


def _org_for(db: Session, user: User, org_id: str) -> Membership:
    return membership_for(db, user, org_id)


def _org_id_from_query(org_id: str = Query(..., min_length=36, max_length=36)) -> str:
    return org_id


@router.get("/websites", response_model=list[WebsiteOut])
def list_websites(org_id: str = Depends(_org_id_from_query), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _org_for(db, user, org_id)
    sites = db.query(Website).filter(Website.organization_id == org_id, Website.deleted_at.is_(None)).order_by(Website.created_at.desc()).all()
    out = []
    for s in sites:
        latest_any = db.query(Scan).filter_by(website_id=s.id).order_by(Scan.created_at.desc()).first()
        latest = db.query(Scan).filter_by(website_id=s.id, status="completed").order_by(Scan.created_at.desc()).first()
        open_count = db.query(func.count(Issue.id)).filter(Issue.website_id == s.id, Issue.status == "open").scalar() or 0
        out.append(WebsiteOut(
            id=s.id, url=s.url, host=s.host, name=s.name, status=s.status, created_at=s.created_at,
            latest_score=latest.health_score if latest else None,
            latest_scan_status=latest_any.status if latest_any else None,
            latest_scan_at=latest_any.created_at if latest_any else None,
            open_issues=open_count,
            pages_crawled=latest.pages_crawled if latest else 0,
            links_checked=latest.links_checked if latest else 0,
            broken_links=(db.query(func.count(LinkCheck.id)).filter(
                LinkCheck.scan_id == latest.id, LinkCheck.classification == "broken", LinkCheck.kind != "resource"
            ).scalar() or 0) if latest else 0,
            health_status=("healthy" if latest and latest.health_score is not None and latest.health_score >= 80 else
                           "warning" if latest and latest.health_score is not None and latest.health_score >= 50 else
                           "critical" if latest and latest.health_score is not None else "not_scanned"),
        ))
    return out


@router.post("/websites", response_model=WebsiteOut, status_code=201)
def add_website(body: WebsiteIn, org_id: str = Depends(_org_id_from_query),
                user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m = _org_for(db, user, org_id)
    require_role(m, "developer")
    try:
        normalized = normalize_url(body.url)
        validate_target(normalized)  # DNS + address checks before storing
    except UnsafeURL as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))

    host = normalized.split("://", 1)[1].split("/", 1)[0].lower()
    existing = db.query(Website).filter_by(organization_id=org_id, url=normalized, deleted_at=None).first()
    if existing:
        raise HTTPException(status.HTTP_409_CONFLICT, "This website is already in your workspace.")
    site = Website(organization_id=org_id, url=normalized, host=host, name=body.name.strip() or host, created_by=user.id)
    db.add(site)
    db.add(AuditLog(organization_id=org_id, user_id=user.id, action="website.created", target=site.id))
    db.commit()
    return WebsiteOut(id=site.id, url=site.url, host=site.host, name=site.name, status=site.status, created_at=site.created_at)


def _site_or_404(db: Session, site_id: str, org_id: str | None = None) -> Website:
    site = db.get(Website, site_id)
    if site is None or site.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    return site


@router.get("/websites/{site_id}")
def get_website(site_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    site = _site_or_404(db, site_id)
    membership_for(db, user, site.organization_id)
    return {"id": site.id, "url": site.url, "host": site.host, "name": site.name, "status": site.status,
            "scan_interval_minutes": None, "created_at": site.created_at.isoformat()}


@router.delete("/websites/{site_id}", status_code=204)
def delete_website(site_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    site = _site_or_404(db, site_id)
    m = membership_for(db, user, site.organization_id)
    require_role(m, "admin")
    site.deleted_at = utcnow()
    db.add(AuditLog(organization_id=site.organization_id, user_id=user.id, action="website.deleted", target=site.id))
    db.commit()


@router.post("/websites/{site_id}/scan", status_code=202)
def start_scan(site_id: str,
               user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    site = _site_or_404(db, site_id)
    m = membership_for(db, user, site.organization_id)
    require_role(m, "developer")
    running = db.query(Scan).filter(Scan.website_id == site.id, Scan.status.in_(["queued", "running"])).first()
    if running:
        return {"scan_id": running.id, "status": running.status}
    scan = Scan(website_id=site.id, status="queued")
    db.add(scan)
    db.commit()
    enqueue(run_scan_job, scan.id)
    return {"scan_id": scan.id, "status": "queued"}


@router.get("/websites/{site_id}/scans")
def list_scans(site_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    site = _site_or_404(db, site_id)
    membership_for(db, user, site.organization_id)
    scans = db.query(Scan).filter_by(website_id=site.id).order_by(Scan.created_at.desc()).limit(50).all()
    return [{"id": s.id, "status": s.status, "created_at": s.created_at.isoformat(),
             "finished_at": s.finished_at.isoformat() if s.finished_at else None,
             "health_score": s.health_score, "provisional": s.provisional, "error": s.error} for s in scans]


@router.get("/scans/{scan_id}")
def get_scan(scan_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    scan = db.get(Scan, scan_id)
    if scan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    site = _site_or_404(db, scan.website_id)
    membership_for(db, user, site.organization_id)
    links = db.query(LinkCheck).filter_by(scan_id=scan.id).order_by(LinkCheck.source_count.desc()).limit(500).all()
    issues = db.query(Issue).filter_by(website_id=site.id).order_by(Issue.severity, Issue.last_seen.desc()).all()
    return {
        "id": scan.id, "website_id": site.id, "status": scan.status, "error": scan.error,
        "created_at": scan.created_at.isoformat(),
        "finished_at": scan.finished_at.isoformat() if scan.finished_at else None,
        "homepage_status": scan.homepage_status, "response_ms": scan.response_ms,
        "health_score": scan.health_score, "provisional": scan.provisional,
        "score_breakdown": scan.score_breakdown,
        "summary": {k: v for k, v in (scan.summary or {}).items() if k not in ("robots_text", "homepage")},
        "website_profile": (scan.summary or {}).get("website_profile"),
        "pages_crawled": scan.pages_crawled,
        "links_checked": scan.links_checked,
        "broken_links": db.query(func.count(LinkCheck.id)).filter(
            LinkCheck.scan_id == scan.id, LinkCheck.kind != "resource", LinkCheck.classification == "broken"
        ).scalar() or 0,
        "coverage": {"full": not bool(((scan.summary or {}).get("crawl") or {}).get("truncated")),
                     "truncated": bool(((scan.summary or {}).get("crawl") or {}).get("truncated")),
                     "pages_crawled": scan.pages_crawled},
        "links": [{"source_url": (l.sources or [""])[0], "destination_url": l.dest_url, "kind": l.kind,
                   "status_code": l.status_code, "redirect_to": l.redirect_to, "response_ms": l.response_ms,
                   "classification": l.classification, "error": l.error, "linking_pages": l.source_count}
                  for l in links],
        "progress": pipeline.progress(db, scan.id),
        "phase": scan.phase,
        "issues": [{"id": i.id, "category": i.category, "severity": i.severity, "title": i.title,
                    "affected_url": i.affected_url, "source_url": i.source_url, "detail": i.detail,
                    "evidence": i.evidence, "recommended_fix": i.recommended_fix, "status": i.status,
                    "first_seen": i.first_seen.isoformat(), "last_seen": i.last_seen.isoformat()} for i in issues],
    }


@router.post("/websites/{site_id}/uptime-check", status_code=202)
def uptime_check_now(site_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    site = _site_or_404(db, site_id)
    m = membership_for(db, user, site.organization_id)
    require_role(m, "developer")
    enqueue(run_uptime_check, site.id)
    return {"queued": True}


@router.patch("/websites/{site_id}")
def update_website(site_id: str, body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    site = _site_or_404(db, site_id)
    m = membership_for(db, user, site.organization_id)
    require_role(m, "developer")
    if "uptime_interval_minutes" in body:
        minutes = int(body["uptime_interval_minutes"])
        if minutes < 1 or minutes > 10080:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Uptime interval must be between 1 minute and 7 days.")
        site.uptime_interval_minutes = minutes
    if "scan_interval_minutes" in body:
        site.scan_interval_minutes = max(60, int(body["scan_interval_minutes"]))
    if "status" in body:
        if body["status"] not in ("active", "paused"):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Status must be active or paused.")
        site.status = body["status"]
    db.add(AuditLog(organization_id=site.organization_id, user_id=user.id, action="website.updated", target=site.id))
    db.commit()
    return {"id": site.id, "status": site.status, "uptime_interval_minutes": site.uptime_interval_minutes,
            "scan_interval_minutes": site.scan_interval_minutes}


@router.get("/websites/{site_id}/uptime")
def uptime(site_id: str, days: int = Query(30, ge=1, le=90), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    site = _site_or_404(db, site_id)
    membership_for(db, user, site.organization_id)
    since = utcnow() - timedelta(days=days)
    checks = db.query(UptimeCheck).filter(UptimeCheck.website_id == site.id, UptimeCheck.checked_at >= since).order_by(UptimeCheck.checked_at).all()
    summary = uptime_summary([c.is_up for c in checks])
    incidents, start = [], None
    for c in checks:
        if not c.is_up and start is None:
            start = c.checked_at
        if c.is_up and start is not None:
            incidents.append({"started_at": start.isoformat(), "recovered_at": c.checked_at.isoformat()})
            start = None
    if start is not None:
        incidents.append({"started_at": start.isoformat(), "recovered_at": None})
    return {"window_days": days, "period_start": since.isoformat(), "period_end": utcnow().isoformat(),
            **summary, "incidents": incidents,
            "history": [{"at": c.checked_at.isoformat(), "up": c.is_up, "ms": c.response_ms} for c in checks[-200:]]}


@router.get("/dashboard")
def dashboard(org_id: str = Depends(_org_id_from_query), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    membership_for(db, user, org_id)
    sites = db.query(Website).filter(Website.organization_id == org_id, Website.deleted_at.is_(None)).all()
    site_ids = [s.id for s in sites]
    healthy = warning = critical = 0
    scores = []
    for s in sites:
        latest = db.query(Scan).filter_by(website_id=s.id, status="completed").order_by(Scan.created_at.desc()).first()
        if latest is None or latest.health_score is None:
            continue
        scores.append(latest.health_score)
        if latest.health_score >= 80:
            healthy += 1
        elif latest.health_score >= 50:
            warning += 1
        else:
            critical += 1
    open_issues = db.query(func.count(Issue.id)).filter(Issue.website_id.in_(site_ids), Issue.status == "open").scalar() if site_ids else 0
    broken = db.query(func.count(LinkCheck.id)).join(Scan, Scan.id == LinkCheck.scan_id).filter(
        Scan.website_id.in_(site_ids), LinkCheck.kind != "resource", LinkCheck.classification == "broken").scalar() if site_ids else 0
    recent_issues = db.query(Issue).filter(Issue.website_id.in_(site_ids)).order_by(Issue.last_seen.desc()).limit(8).all() if site_ids else []
    activity = db.query(AuditLog).filter_by(organization_id=org_id).order_by(AuditLog.created_at.desc()).limit(10).all()
    return {
        "total_websites": len(sites),
        "scored_websites": len(scores),
        "healthy": healthy, "warning": warning, "critical": critical,
        "open_issues": open_issues or 0,
        "broken_links": broken or 0,
        "average_score": round(sum(scores) / len(scores), 1) if scores else None,
        "recent_issues": [{"id": i.id, "website_id": i.website_id, "title": i.title, "severity": i.severity, "status": i.status, "last_seen": i.last_seen.isoformat()} for i in recent_issues],
        "activity": [{"action": a.action, "target": a.target, "at": a.created_at.isoformat()} for a in activity],
    }


@router.get("/issues")
def list_issues(org_id: str = Depends(_org_id_from_query), status_filter: str = Query("open", alias="status"),
                user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    membership_for(db, user, org_id)
    site_ids = [s.id for s in db.query(Website).filter(Website.organization_id == org_id, Website.deleted_at.is_(None)).all()]
    q = db.query(Issue).filter(Issue.website_id.in_(site_ids)) if site_ids else db.query(Issue).filter(False)
    if status_filter != "all":
        q = q.filter(Issue.status == status_filter)
    return [{"id": i.id, "website_id": i.website_id, "title": i.title, "category": i.category, "severity": i.severity,
             "status": i.status, "affected_url": i.affected_url, "last_seen": i.last_seen.isoformat()}
            for i in q.order_by(Issue.last_seen.desc()).limit(200).all()]


@router.patch("/issues/{issue_id}")
def update_issue(issue_id: str, status_value: str = Query(..., alias="status"), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if status_value not in {"open", "ignored", "needs_verification", "resolved"}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown status.")
    issue = db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    site = _site_or_404(db, issue.website_id)
    m = membership_for(db, user, site.organization_id)
    require_role(m, "developer")
    if status_value == "resolved":
        # A resolved issue is only final after a rescan confirms it is gone.
        status_value = "needs_verification"
    issue.status = status_value
    db.add(AuditLog(organization_id=site.organization_id, user_id=user.id, action=f"issue.{status_value}", target=issue.id))
    db.commit()
    return {"id": issue.id, "status": issue.status}


@router.post("/issues/{issue_id}/explain")
def explain_issue(issue_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    issue = db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    site = _site_or_404(db, issue.website_id)
    membership_for(db, user, site.organization_id)
    if not issue.ai_explanation:
        payload = {"title": issue.title, "severity": issue.severity, "category": issue.category,
                   "affected_url": issue.affected_url, "detail": issue.detail,
                   "evidence": issue.evidence, "recommended_fix": issue.recommended_fix}
        try:
            issue.ai_explanation = get_provider().explain(payload)
            db.commit()
        except Exception:
            db.rollback()
            return {"explanation": f"{issue.detail}\n\nRecommended next step: {issue.recommended_fix}"}
    return {"explanation": issue.ai_explanation}
