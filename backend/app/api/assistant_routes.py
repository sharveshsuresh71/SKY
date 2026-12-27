"""Evidence-grounded SKY assistant for website health and release context."""
from datetime import timedelta
from urllib.parse import urlparse
import json
import re

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth import get_current_user, membership_for
from app.db import get_db
from app.models import Issue, Scan, UptimeCheck, User, Website, utcnow
from app.config import settings

router = APIRouter(prefix="/api/assistant", tags=["assistant"])


class AssistantMessage(BaseModel):
    website_id: str
    message: str = Field(min_length=2, max_length=4000)
    repository_url: str | None = Field(default=None, max_length=500)


def _github_context(repository_url: str | None) -> dict:
    if not repository_url:
        return {"connected": False, "note": "No GitHub repository was supplied. Commit and CI details are unavailable."}
    parsed = urlparse(repository_url.strip())
    if parsed.scheme != "https" or parsed.hostname not in {"github.com", "www.github.com"}:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Use a public GitHub repository URL (github.com/owner/repo).")
    parts = [p for p in parsed.path.strip("/").split("/") if p]
    if len(parts) < 2 or not re.fullmatch(r"[A-Za-z0-9_.-]+", parts[0]) or not re.fullmatch(r"[A-Za-z0-9_.-]+", parts[1]):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Repository URL must look like https://github.com/owner/repo.")
    owner, repo = parts[0], parts[1].removesuffix(".git")
    base = f"https://api.github.com/repos/{owner}/{repo}"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "SKY-Website-Health"}
    try:
        with httpx.Client(timeout=8.0, follow_redirects=False, headers=headers) as client:
            commits_res = client.get(f"{base}/commits", params={"per_page": 5})
            if commits_res.status_code == 404:
                return {"connected": False, "repository": f"{owner}/{repo}", "note": "Repository not found or not public."}
            commits_res.raise_for_status()
            commits = commits_res.json()
            recent = [{"sha": c.get("sha", "")[:8], "message": (c.get("commit", {}).get("message", "").splitlines() or [""])[0][:180],
                       "author": (c.get("commit", {}).get("author") or {}).get("name", "Unknown"),
                       "date": (c.get("commit", {}).get("author") or {}).get("date", "")}
                      for c in commits[:5]]
            checks = []
            if commits:
                sha = commits[0].get("sha")
                if sha:
                    check_res = client.get(f"{base}/commits/{sha}/check-runs")
                    if check_res.status_code == 200:
                        checks = [{"name": x.get("name"), "status": x.get("status"), "conclusion": x.get("conclusion"),
                                   "url": x.get("html_url")} for x in check_res.json().get("check_runs", [])[:12]]
        return {"connected": True, "repository": f"{owner}/{repo}", "recent_commits": recent,
                "latest_commit_checks": checks, "note": "Public GitHub API data; checks may be absent if the repository does not publish them."}
    except httpx.HTTPError:
        return {"connected": False, "repository": f"{owner}/{repo}", "note": "GitHub could not be reached or rate-limited this request; no commit facts are available."}


def _make_answer(question: str, context: dict) -> tuple[str, str]:
    system = ("You are SKY, a practical website reliability assistant. Use only facts in the supplied JSON evidence. "
              "Never invent commits, failures, URLs, metrics, causes, or claim a fix was applied. Clearly separate observed facts from hypotheses. "
              "Explain the site's purpose using the scan's title, description, headings and profile; if unavailable say it has not been identified yet. "
              "Prioritize urgent downtime and critical/high issues, explain recent changes and CI checks only when present, and give concrete repair steps. "
              "If the evidence is insufficient, say what scan or integration is needed. Do not claim to modify the user's website. Keep the answer readable and concise.")
    payload = json.dumps({"question": question, "evidence": context}, default=str, ensure_ascii=False)
    try:
        if settings.ai_provider == "groq" and settings.groq_api_key:
            r = httpx.post("https://api.groq.com/openai/v1/chat/completions",
                           headers={"Authorization": f"Bearer {settings.groq_api_key}"},
                           json={"model": settings.groq_model, "temperature": 0.2,
                                 "messages": [{"role": "system", "content": system}, {"role": "user", "content": payload}]}, timeout=25)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"].strip(), "groq"
        if settings.ai_provider == "gemini" and settings.gemini_api_key:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"
            r = httpx.post(url, params={"key": settings.gemini_api_key},
                           json={"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"parts": [{"text": payload}]}]}, timeout=25)
            r.raise_for_status()
            return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip(), "gemini"
    except (httpx.HTTPError, KeyError, IndexError, ValueError):
        pass

    profile = context.get("website_profile") or {}
    issues = context.get("open_issues") or []
    scans = context.get("recent_scans") or []
    commits = (context.get("github") or {}).get("recent_commits") or []
    lines = [f"**{context['website']['name']}** ({context['website']['url']})"]
    if profile.get("purpose"):
        lines.append(f"**What it does:** {profile.get('purpose')} (detected as {profile.get('site_type', 'website')}; confidence: {profile.get('confidence', 'unknown')}).")
    else:
        lines.append("**What it does:** I don't have a completed scan profile yet. Run a scan so I can inspect its title, description and headings.")
    if scans:
        latest = scans[0]
        lines.append(f"**Latest scan:** {latest['status']}; health score {latest.get('health_score') if latest.get('health_score') is not None else 'not available'}; HTTP {latest.get('homepage_status') or 'not recorded'}; response {latest.get('response_ms') or 'not recorded'} ms.")
    if issues:
        lines.append(f"**Open issues ({len(issues)} shown):**")
        for issue in issues[:5]:
            lines.append(f"- [{issue['severity']}] {issue['title']}: {issue.get('detail') or issue.get('recommended_fix') or 'Review scan evidence.'}")
    else:
        lines.append("**Open issues:** none are currently recorded for this site.")
    uptime = context.get("recent_uptime") or []
    if uptime:
        failures = [x for x in uptime if not x["is_up"]]
        lines.append(f"**Recent uptime:** {len(failures)} failure(s) in the {len(uptime)} most recent checks.")
        for item in failures[:3]:
            lines.append(f"- {item.get('checked_at')}: HTTP {item.get('status_code') or 'no status'}; {item.get('error') or 'request failed'}")
    if commits:
        lines.append("**Recent GitHub commits:**")
        lines.extend([f"- `{c['sha']}` {c['message']} ({c.get('date', '')})" for c in commits[:5]])
        checks = (context.get("github") or {}).get("latest_commit_checks") or []
        failed_checks = [x for x in checks if x.get("conclusion") in {"failure", "timed_out", "cancelled", "action_required"}]
        if failed_checks:
            lines.append("**Latest commit checks with problems:**")
            lines.extend([f"- {x.get('name')}: {x.get('conclusion')}" for x in failed_checks])
        elif checks:
            lines.append(f"**Latest commit checks:** {len(checks)} check(s) returned; no failed conclusion was reported.")
    elif context.get("github", {}).get("note"):
        lines.append(f"**GitHub:** {context['github']['note']}")
    lines.append("**Next step:** Fix critical/high issues first, then rerun a scan to verify whether they are resolved. SKY reports findings and recommendations; it does not change your website code.")
    return "\n\n".join(lines), "evidence-template"


@router.post("/chat")
def assistant_chat(body: AssistantMessage, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    site = db.get(Website, body.website_id)
    if site is None or site.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Website not found.")
    membership_for(db, user, site.organization_id)
    scans_db = db.query(Scan).filter_by(website_id=site.id).order_by(Scan.created_at.desc()).limit(5).all()
    issues_db = db.query(Issue).filter_by(website_id=site.id, status="open").order_by(
        Issue.severity.asc(), Issue.last_seen.desc()).limit(20).all()
    uptime_db = db.query(UptimeCheck).filter_by(website_id=site.id).order_by(UptimeCheck.checked_at.desc()).limit(20).all()
    latest_completed = next((s for s in scans_db if s.status == "completed"), None)
    profile = ((latest_completed.summary or {}).get("website_profile") if latest_completed else None) or {}
    context = {
        "website": {"name": site.name, "url": site.url, "host": site.host, "status": site.status, "is_down": site.is_down},
        "website_profile": profile,
        "recent_scans": [{"status": s.status, "created_at": s.created_at.isoformat(), "health_score": s.health_score,
                          "homepage_status": s.homepage_status, "response_ms": s.response_ms, "error": s.error,
                          "pages_crawled": s.pages_crawled} for s in scans_db],
        "open_issues": [{"title": i.title, "severity": i.severity, "category": i.category, "affected_url": i.affected_url,
                         "detail": i.detail, "recommended_fix": i.recommended_fix, "evidence": i.evidence} for i in issues_db],
        "recent_uptime": [{"checked_at": x.checked_at.isoformat(), "is_up": x.is_up, "status_code": x.status_code,
                           "response_ms": x.response_ms, "error": x.error} for x in uptime_db],
        "github": _github_context(body.repository_url),
    }
    answer, provider = _make_answer(body.message, context)
    return {"answer": answer, "provider": provider, "evidence": {
        "scan_count": len(scans_db), "open_issue_count": len(issues_db), "uptime_checks": len(uptime_db),
        "github_connected": context["github"].get("connected", False), "website_profile_available": bool(profile),
    }}
