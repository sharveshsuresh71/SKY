import hashlib
import json
import secrets
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, EmailStr
from sqlalchemy.orm import Session

from app.ai import get_provider
from app.auth import get_current_user, membership_for, require_role
from app.billing import apply_event, create_checkout_session, verify_signature
from app.config import settings
from app.db import get_db
from app.models import (
    AuditLog, Invitation, Issue, Membership, Notification, NotificationPreference, Organization, Report, Scan, User, Website, utcnow,
)
from app.notify import send_email
from app.plans import limits_for
from app.ratelimit import client_key, limit
from app.reports import scan_issues_csv, scan_pdf

router = APIRouter(prefix="/api", tags=["team-alerts-reports-billing"])
ROLES = {"admin", "developer", "viewer"}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _org_id(org_id: str = Query(..., min_length=36, max_length=36)) -> str:
    return org_id


# ---------- plan ----------

@router.get("/plan")
def plan_info(org_id: str = Depends(_org_id), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    membership_for(db, user, org_id)
    org = db.get(Organization, org_id)
    used_sites = db.query(Website).filter(Website.organization_id == org_id, Website.deleted_at.is_(None)).count()
    members = db.query(Membership).filter_by(organization_id=org_id).count()
    return {"plan": org.plan, "limits": limits_for(org.plan), "usage": {"websites": used_sites, "members": members}}


# ---------- team ----------

@router.get("/members")
def list_members(org_id: str = Depends(_org_id), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    membership_for(db, user, org_id)
    rows = db.query(Membership, User).join(User, User.id == Membership.user_id).filter(Membership.organization_id == org_id).all()
    invites = db.query(Invitation).filter(Invitation.organization_id == org_id, Invitation.accepted_at.is_(None)).all()
    return {
        "members": [{"user_id": u.id, "email": u.email, "name": u.name, "role": m.role} for m, u in rows],
        "pending_invitations": [{"id": i.id, "email": i.email, "role": i.role, "expires_at": i.expires_at.isoformat()} for i in invites],
    }


class InviteIn(BaseModel):
    email: EmailStr
    role: str


@router.post("/invitations", status_code=201)
def invite(body: InviteIn, request: Request, org_id: str = Depends(_org_id),
           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m = membership_for(db, user, org_id)
    require_role(m, "admin")
    if body.role not in ROLES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Role must be admin, developer or viewer.")
    limit(client_key(request, f"invite:{user.id}"), max_hits=20, window_seconds=3600)
    org = db.get(Organization, org_id)
    members = db.query(Membership).filter_by(organization_id=org_id).count()
    if members >= limits_for(org.plan)["members"]:
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED,
                            f"Your {org.plan.title()} plan allows {limits_for(org.plan)['members']} member(s). Upgrade to invite your team.")
    email = body.email.lower()
    token = secrets.token_urlsafe(32)
    inv = Invitation(organization_id=org_id, email=email, role=body.role, token_hash=_hash(token),
                     invited_by=user.id, expires_at=utcnow() + timedelta(days=7))
    db.add(inv)
    db.add(AuditLog(organization_id=org_id, user_id=user.id, action="invitation.sent", target=email))
    db.commit()
    link = f"{settings.app_base_url}/invite?token={token}"
    send_email(email, f"You're invited to {org.name} on SKY",
               f"{user.name or user.email} invited you to join {org.name} on SKY as {body.role}.\n\n"
               f"Accept within 7 days, signing in with {email}:\n{link}\n")
    return {"id": inv.id, "email": email, "role": body.role}


class AcceptIn(BaseModel):
    token: str


@router.post("/invitations/accept")
def accept_invitation(body: AcceptIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    inv = db.query(Invitation).filter_by(token_hash=_hash(body.token)).first()
    if inv is None or inv.accepted_at is not None or _expired(inv.expires_at):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This invitation is invalid or has expired.")
    if inv.email != user.email.lower():
        # Only the invited address may accept, so a forwarded link is useless to others.
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sign in with the email address this invitation was sent to.")
    if db.query(Membership).filter_by(organization_id=inv.organization_id, user_id=user.id).first() is None:
        org = db.get(Organization, inv.organization_id)
        if db.query(Membership).filter_by(organization_id=org.id).count() >= limits_for(org.plan)["members"]:
            raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, "This workspace has reached its member limit.")
        db.add(Membership(organization_id=inv.organization_id, user_id=user.id, role=inv.role))
    inv.accepted_at = utcnow()
    db.add(AuditLog(organization_id=inv.organization_id, user_id=user.id, action="invitation.accepted", target=user.id))
    db.commit()
    return {"organization_id": inv.organization_id, "role": inv.role}


def _expired(expires_at: datetime) -> bool:
    now = utcnow()
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=now.tzinfo)
    return expires_at < now


@router.delete("/members/{user_id}", status_code=204)
def remove_member(user_id: str, org_id: str = Depends(_org_id), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m = membership_for(db, user, org_id)
    require_role(m, "admin")
    target = db.query(Membership).filter_by(organization_id=org_id, user_id=user_id).first()
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    if target.role == "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "The owner cannot be removed.")
    db.delete(target)
    db.add(AuditLog(organization_id=org_id, user_id=user.id, action="member.removed", target=user_id))
    db.commit()
    return Response(status_code=204)


# ---------- notifications ----------

@router.get("/notifications")
def list_notifications(org_id: str = Depends(_org_id), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    membership_for(db, user, org_id)
    rows = (db.query(Notification).filter_by(user_id=user.id, organization_id=org_id)
            .order_by(Notification.created_at.desc()).limit(100).all())
    return [{"id": n.id, "kind": n.kind, "title": n.title, "body": n.body, "emailed": n.emailed,
             "read": n.read_at is not None, "created_at": n.created_at.isoformat()} for n in rows]


@router.post("/notifications/{note_id}/read")
def mark_read(note_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    n = db.get(Notification, note_id)
    if n is None or n.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    n.read_at = utcnow()
    db.commit()
    return {"read": True}


class PrefsIn(BaseModel):
    email_enabled: bool
    alerts_enabled: bool
    weekly_summary: bool
    min_severity: str


@router.get("/notifications/preferences")
def get_prefs(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.get(NotificationPreference, user.id)
    if p is None:
        return {"email_enabled": True, "alerts_enabled": True, "weekly_summary": True, "min_severity": "high"}
    return {"email_enabled": p.email_enabled, "alerts_enabled": p.alerts_enabled,
            "weekly_summary": p.weekly_summary, "min_severity": p.min_severity}


@router.put("/notifications/preferences")
def set_prefs(body: PrefsIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if body.min_severity not in ("critical", "high", "medium", "low"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose critical, high, medium or low.")
    p = db.get(NotificationPreference, user.id) or NotificationPreference(user_id=user.id)
    p.email_enabled, p.alerts_enabled = body.email_enabled, body.alerts_enabled
    p.weekly_summary, p.min_severity = body.weekly_summary, body.min_severity
    db.merge(p)
    db.commit()
    return body.model_dump()


# ---------- AI explanations ----------

@router.post("/issues/{issue_id}/explain")
def explain_issue(issue_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    issue = db.get(Issue, issue_id)
    if issue is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    site = db.get(Website, issue.website_id)
    membership_for(db, user, site.organization_id)
    if not issue.ai_explanation:
        provider = get_provider()
        payload = {"title": issue.title, "severity": issue.severity, "category": issue.category,
                   "affected_url": issue.affected_url, "detail": issue.detail,
                   "evidence": issue.evidence, "recommended_fix": issue.recommended_fix}
        try:
            text = provider.explain(payload)
        except Exception:  # provider outage: fall back to the grounded template
            from app.ai import TemplateProvider
            text = TemplateProvider().explain(payload)
            provider = TemplateProvider()
        issue.ai_explanation = text
        db.commit()
    return {"explanation": issue.ai_explanation, "provider": get_provider().name,
            "label": "AI-generated explanation based only on SKY's stored scan evidence. Verify before acting."}


# ---------- reports (generated once, stored, reused) ----------

def _store_report(db: Session, *, org_id: str, website_id: str, scan_id: str | None, kind: str,
                  params_key: str, filename: str, content_type: str, data: bytes, user_id: str) -> Report:
    report = Report(organization_id=org_id, website_id=website_id, scan_id=scan_id, kind=kind,
                    params_key=params_key, filename=filename, content_type=content_type,
                    size_bytes=len(data), content=data, created_by=user_id)
    db.add(report)
    db.commit()
    return report


def _report_response(report: Report) -> Response:
    return Response(content=report.content, media_type=report.content_type,
                    headers={"Content-Disposition": f'attachment; filename="{report.filename}"',
                             "X-Report-Id": report.id})


@router.get("/scans/{scan_id}/report.pdf")
def scan_report_pdf(scan_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    scan = db.get(Scan, scan_id)
    if scan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    site = db.get(Website, scan.website_id)
    require_role(membership_for(db, user, site.organization_id), "viewer")
    if scan.status != "completed":
        raise HTTPException(status.HTTP_409_CONFLICT, "Reports are available once the scan has completed.")
    existing = db.query(Report).filter_by(scan_id=scan.id, kind="pdf").first()
    if existing:
        return _report_response(existing)
    issues = db.query(Issue).filter_by(website_id=site.id).order_by(Issue.severity).all()
    data = scan_pdf(site.url, scan, issues)
    report = _store_report(db, org_id=site.organization_id, website_id=site.id, scan_id=scan.id, kind="pdf",
                           params_key="", filename=f"sky-report-{scan.id[:8]}.pdf",
                           content_type="application/pdf", data=data, user_id=user.id)
    return _report_response(report)


@router.get("/websites/{site_id}/report.csv")
def website_report_csv(site_id: str, start: str | None = None, end: str | None = None,
                       user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    site = db.get(Website, site_id)
    if site is None or site.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    require_role(membership_for(db, user, site.organization_id), "viewer")
    try:
        start_dt = datetime.fromisoformat(start) if start else None
        end_dt = datetime.fromisoformat(end) if end else None
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Dates must be ISO format, e.g. 2026-01-31.")
    params_key = hashlib.sha256(f"{start}|{end}".encode()).hexdigest()[:64]
    existing = db.query(Report).filter_by(website_id=site.id, kind="csv", params_key=params_key).order_by(Report.created_at.desc()).first()
    if existing and (utcnow() - _aware(existing.created_at)) < timedelta(hours=1):
        return _report_response(existing)
    scans_q = db.query(Scan).filter(Scan.website_id == site.id, Scan.status == "completed")
    issues_q = db.query(Issue).filter(Issue.website_id == site.id)
    if start_dt:
        scans_q = scans_q.filter(Scan.created_at >= start_dt)
        issues_q = issues_q.filter(Issue.last_seen >= start_dt)
    if end_dt:
        scans_q = scans_q.filter(Scan.created_at <= end_dt)
        issues_q = issues_q.filter(Issue.first_seen <= end_dt)
    csv_text = scan_issues_csv(site.url, scans_q.order_by(Scan.created_at).all(), issues_q.order_by(Issue.severity).all())
    report = _store_report(db, org_id=site.organization_id, website_id=site.id, scan_id=None, kind="csv",
                           params_key=params_key, filename=f"sky-{site.host}.csv", content_type="text/csv",
                           data=csv_text.encode("utf-8"), user_id=user.id)
    return _report_response(report)


@router.get("/websites/{site_id}/reports")
def list_reports(site_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    site = db.get(Website, site_id)
    if site is None or site.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    require_role(membership_for(db, user, site.organization_id), "viewer")
    rows = db.query(Report).filter_by(website_id=site.id).order_by(Report.created_at.desc()).limit(100).all()
    return [{"id": r.id, "kind": r.kind, "filename": r.filename, "size_bytes": r.size_bytes,
             "scan_id": r.scan_id, "created_at": r.created_at.isoformat()} for r in rows]


@router.get("/reports/{report_id}")
def download_report(report_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    report = db.get(Report, report_id)
    if report is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    require_role(membership_for(db, user, report.organization_id), "viewer")
    return _report_response(report)


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=utcnow().tzinfo)


# ---------- billing ----------

class CheckoutIn(BaseModel):
    plan: str


@router.post("/billing/checkout")
def checkout(body: CheckoutIn, org_id: str = Depends(_org_id), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m = membership_for(db, user, org_id)
    require_role(m, "owner")
    if body.plan not in ("pro", "agency"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Choose pro or agency.")
    org = db.get(Organization, org_id)
    try:
        url = create_checkout_session(org, body.plan,
                                      success_url=f"{settings.app_base_url}/app/settings?billing=success",
                                      cancel_url=f"{settings.app_base_url}/app/settings?billing=cancelled")
    except RuntimeError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc))
    return {"url": url}


@router.post("/billing/webhook")
async def stripe_webhook(request: Request, db: Session = Depends(get_db)):
    payload = await request.body()
    if not verify_signature(payload, request.headers.get("stripe-signature", ""), settings.stripe_webhook_secret):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid signature.")
    event = json.loads(payload)
    result = apply_event(db, event)
    return {"received": True, "result": result}
