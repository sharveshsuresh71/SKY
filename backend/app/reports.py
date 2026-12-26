"""CSV and PDF report generation. Reports are generated on request from stored data."""

import csv
import io
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def scan_issues_csv(site_url: str, scans: list, issues: list) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["website", site_url])
    w.writerow(["coverage_note", "Scores and issues cover only the pages checked by each scan; see pages_crawled and crawl_truncated."])
    w.writerow([])
    w.writerow(["scan_id", "scan_date", "health_score", "provisional", "status", "pages_crawled", "crawl_truncated"])
    for s in scans:
        truncated = bool(((s.summary or {}).get("crawl") or {}).get("truncated"))
        w.writerow([s.id, s.created_at.isoformat(), s.health_score, s.provisional, s.status, s.pages_crawled, truncated])
    w.writerow([])
    w.writerow(["issue_title", "category", "severity", "status", "affected_url", "source_url", "first_seen", "last_seen", "recommended_fix"])
    for i in issues:
        w.writerow([i.title, i.category, i.severity, i.status, i.affected_url, i.source_url,
                    i.first_seen.isoformat(), i.last_seen.isoformat(), i.recommended_fix])
    return buf.getvalue()


def scan_pdf(site_url: str, scan, issues: list) -> bytes:
    styles = getSampleStyleSheet()
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, title="SKY health report", author="SKY")
    story = [
        Paragraph("SKY website health report", styles["Title"]),
        Paragraph(f"Website: {site_url}", styles["Normal"]),
        Paragraph(f"Scan date: {scan.created_at:%Y-%m-%d %H:%M} UTC", styles["Normal"]),
        Spacer(1, 12),
        Paragraph(f"Overall health score: {scan.health_score if scan.health_score is not None else 'not available'}", styles["Heading2"]),
    ]
    if scan.provisional:
        story.append(Paragraph("Provisional: some categories were not measured and are excluded from the score.", styles["Italic"]))
    crawl = ((scan.summary or {}).get("crawl") or {})
    if crawl:
        if crawl.get("truncated"):
            coverage = (f"Partial coverage: the scan reached the platform safety ceiling after {scan.pages_crawled} page(s). "
                        f"Links not followed: {crawl.get('links_not_followed', 0)}.")
        else:
            coverage = f"Full coverage: all {scan.pages_crawled} reachable same-host page(s) were checked, following every internal link allowed by robots.txt."
        story.append(Paragraph(_esc(coverage), styles["Normal"]))
    breakdown = (scan.score_breakdown or {}).get("categories", {})
    if breakdown:
        rows = [["Category", "Score"]] + [[k.replace("_", " ").title(), "Not measured" if v is None else str(v)] for k, v in breakdown.items()]
        t = Table(rows, hAlign="LEFT")
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#8fc6e8")),
                               ("GRID", (0, 0), (-1, -1), 0.25, colors.grey)]))
        story += [Spacer(1, 8), t]
    story.append(Spacer(1, 12))
    story.append(Paragraph(f"Issues ({len(issues)})", styles["Heading2"]))
    for i in issues[:200]:
        story.append(Paragraph(f"<b>[{i.severity.upper()}] {_esc(i.title)}</b> - {_esc(i.status)}", styles["Normal"]))
        story.append(Paragraph(_esc(i.affected_url), styles["Small"] if "Small" in styles else styles["Normal"]))
        story.append(Paragraph(f"Fix: {_esc(i.recommended_fix)}", styles["Normal"]))
        story.append(Spacer(1, 6))
    story.append(Spacer(1, 12))
    story.append(Paragraph("Scores and issues reflect only the checks SKY performed at the scan time shown above.", styles["Italic"]))
    doc.build(story)
    return buf.getvalue()


def _esc(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
