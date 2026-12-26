"""Scheduled uptime checks, incident alerts and weekly summaries."""

import asyncio
from datetime import timedelta

from sqlalchemy import or_

from app.db import SessionLocal
from app.models import Issue, Organization, Scan, UptimeCheck, Website, utcnow
from app.notify import notify_org
from app.queue import enqueue
from app.security.fetcher import safe_fetch


def run_uptime_check(website_id: str) -> dict:
    db = SessionLocal()
    try:
        site = db.get(Website, website_id)
        if site is None or site.deleted_at is not None or site.status != "active":
            return {"skipped": True}
        res = asyncio.run(safe_fetch(site.url, want_body=False, timeout=10.0))
        is_up = res.status is not None and 200 <= res.status < 400
        now = utcnow()
        db.add(UptimeCheck(website_id=site.id, checked_at=now, is_up=is_up, status_code=res.status,
                           response_ms=res.elapsed_ms, error=res.error))
        site.last_uptime_check_at = now
        if not is_up and not site.is_down:
            site.is_down = True
            site.incident_started_at = now
            notify_org(db, site.organization_id, kind="downtime",
                       title=f"{site.host} is down",
                       body=f"{site.url} did not respond normally (status {res.status or res.error}) at {now:%Y-%m-%d %H:%M} UTC.",
                       dedupe_key=f"downtime:{site.id}:{site.incident_started_at.isoformat()}")
        elif is_up and site.is_down:
            started = site.incident_started_at
            site.is_down = False
            site.incident_started_at = None
            notify_org(db, site.organization_id, kind="recovery",
                       title=f"{site.host} is back up",
                       body=f"{site.url} responded normally again at {now:%Y-%m-%d %H:%M} UTC.",
                       dedupe_key=f"recovery:{site.id}:{started.isoformat() if started else now.isoformat()}")
        db.commit()
        return {"is_up": is_up, "status_code": res.status, "response_ms": res.elapsed_ms}
    finally:
        db.close()


def enqueue_due_uptime_checks() -> int:
    """Called by the scheduler every minute. Only enqueues sites whose interval has passed."""
    db = SessionLocal()
    try:
        now = utcnow()
        sites = db.query(Website).filter(Website.deleted_at.is_(None), Website.status == "active").all()
        count = 0
        for s in sites:
            interval = timedelta(minutes=s.uptime_interval_minutes)
            if s.last_uptime_check_at is None or now - _aware(s.last_uptime_check_at) >= interval:
                enqueue(run_uptime_check, s.id)
                count += 1
        return count
    finally:
        db.close()


def _aware(dt):
    return dt if dt.tzinfo else dt.replace(tzinfo=utcnow().tzinfo)


def send_weekly_summaries() -> int:
    db = SessionLocal()
    try:
        week = utcnow().strftime("%G-W%V")
        orgs = db.query(Organization).all()
        sent = 0
        for org in orgs:
            sites = db.query(Website).filter(Website.organization_id == org.id, Website.deleted_at.is_(None)).all()
            if not sites:
                continue
            lines = []
            for s in sites:
                latest = db.query(Scan).filter_by(website_id=s.id, status="completed").order_by(Scan.created_at.desc()).first()
                open_count = db.query(Issue).filter_by(website_id=s.id, status="open").count()
                score = latest.health_score if latest and latest.health_score is not None else "not scanned"
                lines.append(f"- {s.url}: score {score}, open issues {open_count}")
            body = "Your weekly SKY summary:\n\n" + "\n".join(lines) + "\n\nOpen SKY to review the details."
            sent += notify_org(db, org.id, kind="weekly_summary", title=f"Weekly website health summary ({week})",
                               body=body, dedupe_key=f"weekly:{org.id}:{week}")
        return sent
    finally:
        db.close()
