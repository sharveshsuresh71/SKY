"""Notifications, email delivery and duplicate suppression.

Every notification has a dedupe_key that is unique per recipient. Re-running a
job (retry, double scheduling, worker restart) cannot create or email the same
alert twice."""

import logging
import smtplib
from email.message import EmailMessage

from sqlalchemy.orm import Session

from app.config import settings
from app.models import Membership, Notification, NotificationPreference, Organization, User, Website

log = logging.getLogger("sky.notify")
SEVERITY_RANK = {"low": 1, "informational": 0, "medium": 2, "high": 3, "critical": 4}


def send_email(to: str, subject: str, body: str) -> bool:
    if not settings.smtp_host:
        log.info("EMAIL (no SMTP configured) to=%s subject=%s\n%s", to, subject, body)
        return True
    msg = EmailMessage()
    msg["From"] = settings.email_from
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
            smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            smtp.send_message(msg)
        return True
    except (smtplib.SMTPException, OSError) as exc:
        log.warning("email failed to=%s: %s", to, exc)
        return False


def _prefs(db: Session, user_id: str) -> NotificationPreference:
    pref = db.get(NotificationPreference, user_id)
    if pref is None:
        pref = NotificationPreference(user_id=user_id)
        db.add(pref)
        db.flush()
    return pref


def recipients(db: Session, org_id: str) -> list[User]:
    rows = (
        db.query(User).join(Membership, Membership.user_id == User.id)
        .filter(Membership.organization_id == org_id).all()
    )
    return rows


def notify_org(db: Session, org_id: str, *, kind: str, title: str, body: str, dedupe_key: str,
               min_severity: str | None = None) -> int:
    """Create one notification per member. Returns how many were newly created."""
    created = 0
    for user in recipients(db, org_id):
        exists = db.query(Notification).filter_by(user_id=user.id, dedupe_key=dedupe_key).first()
        if exists:
            continue  # duplicate suppressed
        pref = _prefs(db, user.id)
        if not pref.alerts_enabled and kind != "weekly_summary":
            continue
        if kind == "weekly_summary" and not pref.weekly_summary:
            continue
        note = Notification(organization_id=org_id, user_id=user.id, kind=kind, title=title, body=body,
                            dedupe_key=dedupe_key)
        db.add(note)
        db.flush()
        if pref.email_enabled:
            note.emailed = send_email(user.email, f"[SKY] {title}", body)
        created += 1
    db.commit()
    return created


def severity_passes(pref_min: str, severity: str) -> bool:
    return SEVERITY_RANK.get(severity, 0) >= SEVERITY_RANK.get(pref_min, 3)
