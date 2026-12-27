"""Full-site scan pipeline.

A scan is a sequence of small steps, each one batch of work saved to the
database: start -> crawl batches -> link check batches -> finalize. Steps can
run in separate jobs and resume after a worker restart, so a scan of any size
completes without holding the whole site in memory or hitting a job timeout.

The only ceiling is settings.crawl_hard_limit (a safety bound). If a site ever
exceeds it, the scan says so instead of silently stopping."""

import asyncio
import functools
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from sqlalchemy.orm import Session

from app.config import settings
from app.models import CrawlPage, LinkCheck, Scan, Website, utcnow
from app.scanner.analysis import SECURITY_HEADERS, analyze_html, classify_status, compute_score, seo_checks, describe_website
from app.scanner.crawler import ASSET_EXTENSIONS, normalize
from app.scanner.tls import check_tls
from app.security.fetcher import FetchResult, safe_fetch
from app.security.ssrf import validate_target

BATCH_PAGES = 40
BATCH_CHECKS = 80
FETCH_CONCURRENCY = 8
EVIDENCE_LIMIT = 20
ROBOTS_MAX_BYTES = 200_000
IN_CHUNK = 300
# Issue persistence is in app.scanner.jobs; imported lazily to avoid a cycle.


@functools.lru_cache(maxsize=16)
def _parse_robots(text: str) -> RobotFileParser:
    rp = RobotFileParser()
    rp.parse(text.splitlines())
    return rp


def _allowed(robots_text: str, url: str) -> bool:
    if not robots_text:
        return True
    return _parse_robots(robots_text).can_fetch("SKYBot", url)


def _crawlable(url: str, host: str) -> bool:
    parts = urlsplit(url)
    return (parts.hostname or "").lower() == host and not parts.path.lower().endswith(ASSET_EXTENSIONS)


async def _fetch_many(urls: list[str], *, want_body: bool, timeout: float) -> list[FetchResult]:
    sem = asyncio.Semaphore(FETCH_CONCURRENCY)

    async def one(u: str) -> FetchResult:
        async with sem:
            return await safe_fetch(u, want_body=want_body, timeout=timeout)

    return list(await asyncio.gather(*(one(u) for u in urls)))


def _ctx(scan: Scan) -> dict:
    s = scan.summary
    return {"host": s["host"], "robots": s.get("robots_text", ""), "crawl": dict(s["crawl"]), "page_url": s["base"]}


def _touch_link(db: Session, scan_id: str, seen: dict, key: str, url: str, kind: str, source: str) -> None:
    row = seen.get(key)
    if row is None:
        row = LinkCheck(scan_id=scan_id, dest_key=key, dest_url=url, kind=kind, state="pending",
                        sources=[source], source_count=1)
        db.add(row)
        seen[key] = row
        return
    row.source_count += 1
    if len(row.sources) < EVIDENCE_LIMIT and source not in row.sources:
        row.sources = [*row.sources, source]


def _discover(db: Session, scan: Scan, depth: int, analysis: dict, ctx: dict) -> None:
    keys = {normalize(u) for u in analysis["links"] + analysis["resources"]}
    if not keys:
        return
    key_list = list(keys)
    seen_pages: set[str] = set()
    seen_links: dict[str, LinkCheck] = {}
    for i in range(0, len(key_list), IN_CHUNK):
        chunk = key_list[i:i + IN_CHUNK]
        seen_pages.update(k for (k,) in db.query(CrawlPage.url_key).filter(
            CrawlPage.scan_id == scan.id, CrawlPage.url_key.in_(chunk)).all())
        for row in db.query(LinkCheck).filter(LinkCheck.scan_id == scan.id, LinkCheck.dest_key.in_(chunk)).all():
            seen_links[row.dest_key] = row
    source = ctx["page_url"]
    host = ctx["host"]
    crawl = ctx["crawl"]
    for url in analysis["links"]:
        key = normalize(url)
        internal = (urlsplit(url).hostname or "").lower() == host
        if internal and key not in seen_pages and _crawlable(url, host) and _allowed(ctx["robots"], url) \
                and depth + 1 <= settings.crawl_max_depth:
            if crawl["pages_total"] >= settings.crawl_hard_limit:
                crawl["links_not_followed"] += 1
                crawl["truncated"] = True
            else:
                db.add(CrawlPage(scan_id=scan.id, url=url, url_key=key, depth=depth + 1, state="queued"))
                crawl["pages_total"] += 1
                seen_pages.add(key)
        _touch_link(db, scan.id, seen_links, key, url, "internal" if internal else "external", source)
    for url in analysis["resources"]:
        _touch_link(db, scan.id, seen_links, normalize(url), url, "resource", source)
    db.flush()


def _record(db: Session, scan: Scan, row: CrawlPage, res: FetchResult, ctx: dict) -> None:
    row.status_code = res.status
    row.final_url = res.final_url or row.url
    row.had_redirect = bool(res.chain)
    row.error = res.error
    row.fetched_at = utcnow()
    row.state = "done" if res.status is not None else "failed"
    ctype = res.headers.get("content-type", "")
    if res.status is not None and 200 <= res.status < 300 and ("html" in ctype.lower() or "xhtml" in ctype.lower()):
        a = analyze_html(row.final_url, res.body.decode("utf-8", errors="replace"))
        row.is_html = True
        row.title = a["title"][:500]
        row.has_meta_description = bool(a["meta_description"])
        row.canonical = a["canonical"][:2048]
        row.h1_count = a["h1_count"]
        if row.depth == 0:
            scan.summary = {**(scan.summary or {}), "website_profile": describe_website(
                a["title"], a["meta_description"], a.get("headings", []), a.get("text_sample", "")
            )}
        ctx["page_url"] = row.final_url
        _discover(db, scan, row.depth, a, ctx)


def _apply_check(r: LinkCheck, status, final, had_redirect: bool, error, ms) -> None:
    r.status_code = status
    r.redirect_to = final if had_redirect else None
    r.response_ms = ms
    r.error = error
    r.classification = classify_status(status, error, bool(had_redirect))
    r.state = "done"


async def _start_fetch(url: str):
    home = await safe_fetch(url, want_body=True, timeout=12.0)
    base = home.final_url or url
    robots, sitemap = await asyncio.gather(
        safe_fetch(urljoin(base, "/robots.txt"), want_body=True, timeout=8.0),
        safe_fetch(urljoin(base, "/sitemap.xml"), want_body=True, timeout=8.0),
    )
    return home, robots, sitemap


def start(db: Session, scan: Scan) -> None:
    site = db.get(Website, scan.website_id)
    target = validate_target(site.url)  # UnsafeURL here marks the scan failed
    home, robots, sitemap = asyncio.run(_start_fetch(site.url))
    base = home.final_url or site.url
    robots_text = robots.body[:ROBOTS_MAX_BYTES].decode("utf-8", errors="replace") if robots.status == 200 else ""
    sitemap_ok = sitemap.status == 200 and (b"<urlset" in sitemap.body or b"<sitemapindex" in sitemap.body)
    scan.summary = {
        "host": target.host, "scheme": target.scheme, "port": target.port, "ip": target.ip, "base": base,
        "homepage": {"status": home.status, "response_ms": home.elapsed_ms, "final_url": home.final_url,
                     "error": home.error, "redirect_chain": home.chain,
                     "headers_present": sorted(home.headers.keys())[:60]},
        "robots_ok": robots.status == 200, "robots_status": robots.status, "robots_error": robots.error,
        "sitemap_ok": sitemap_ok, "sitemap_status": sitemap.status, "sitemap_error": sitemap.error,
        "robots_text": robots_text,
        "crawl": {"pages_total": 0, "truncated": False, "links_not_followed": 0},
    }
    if home.status is None:
        scan.phase = "finalize"  # unreachable: finalize reports it
        return
    ctx = _ctx(scan)
    # Treat only www/non-www redirects as the same site. Do not silently expand
    # the crawl to an unrelated host reached through a cross-domain redirect.
    final_host = (urlsplit(base).hostname or target.host).lower()
    original_root = target.host.removeprefix("www.")
    final_root = final_host.removeprefix("www.")
    if final_root == original_root:
        final_target = validate_target(base)
        ctx["host"] = final_host
        scan.summary = {**scan.summary, "host": final_target.host, "scheme": final_target.scheme,
                        "port": final_target.port, "ip": final_target.ip}
    else:
        ctx["host"] = target.host
    row = CrawlPage(scan_id=scan.id, url=base, url_key=normalize(base), depth=0, state="queued")
    row.url = base
    ctx["crawl"]["pages_total"] += 1
    db.add(row)
    db.flush()
    _record(db, scan, row, home, ctx)
    # Use sitemap URLs as additional discovery seeds; many production sites do not
    # expose every important page through homepage navigation.
    if sitemap_ok:
        try:
            root = ET.fromstring(sitemap.body[:2_000_000])
            locs = [el.text.strip() for el in root.iter() if el.tag.rsplit("}", 1)[-1].lower() == "loc" and el.text]
            candidates: dict[str, str] = {}
            for loc in locs:
                parts = urlsplit(loc)
                if (parts.scheme in ("http", "https") and (parts.hostname or "").lower() == ctx["host"]
                        and _crawlable(loc, ctx["host"]) and _allowed(robots_text, loc)):
                    candidates.setdefault(normalize(loc), loc)
            candidate_keys = list(candidates)
            existing_keys: set[str] = set()
            for offset in range(0, len(candidate_keys), IN_CHUNK):
                chunk = candidate_keys[offset:offset + IN_CHUNK]
                existing_keys.update(k for (k,) in db.query(CrawlPage.url_key).filter(
                    CrawlPage.scan_id == scan.id, CrawlPage.url_key.in_(chunk)).all())
            for key, loc in candidates.items():
                if key in existing_keys:
                    continue
                if ctx["crawl"]["pages_total"] < settings.crawl_hard_limit:
                    db.add(CrawlPage(scan_id=scan.id, url=loc, url_key=key, depth=1, state="queued"))
                    ctx["crawl"]["pages_total"] += 1
                else:
                    ctx["crawl"]["truncated"] = True
                    ctx["crawl"]["links_not_followed"] += 1
        except (ET.ParseError, ValueError):
            # A malformed sitemap should not fail an otherwise usable homepage scan.
            pass
    scan.summary = {**scan.summary, "crawl": ctx["crawl"]}
    scan.phase = "crawl"


def crawl_step(db: Session, scan: Scan) -> bool:
    """Fetch one batch of queued pages. Returns True while more pages are queued."""
    rows = (db.query(CrawlPage).filter_by(scan_id=scan.id, state="queued")
            .order_by(CrawlPage.depth, CrawlPage.id).limit(BATCH_PAGES).all())
    if not rows:
        return False
    ctx = _ctx(scan)
    results = asyncio.run(_fetch_many([r.url for r in rows], want_body=True, timeout=8.0))
    for row, res in zip(rows, results):
        _record(db, scan, row, res, ctx)
    scan.summary = {**scan.summary, "crawl": ctx["crawl"]}
    return db.query(CrawlPage.id).filter_by(scan_id=scan.id, state="queued").first() is not None


def check_step(db: Session, scan: Scan) -> bool:
    """Check one batch of link destinations. Returns True while more are pending."""
    rows = (db.query(LinkCheck).filter_by(scan_id=scan.id, state="pending")
            .order_by(LinkCheck.id).limit(BATCH_CHECKS).all())
    if not rows:
        return False
    robots_text = scan.summary.get("robots_text", "")
    internal_keys = [r.dest_key for r in rows if r.kind == "internal"]
    crawled: dict[str, CrawlPage] = {}
    if internal_keys:
        for cp in db.query(CrawlPage).filter(CrawlPage.scan_id == scan.id,
                                             CrawlPage.url_key.in_(internal_keys)).all():
            crawled[cp.url_key] = cp
    to_fetch: list[LinkCheck] = []
    for r in rows:
        cp = crawled.get(r.dest_key) if r.kind == "internal" else None
        if cp is not None and cp.state in ("done", "failed"):
            _apply_check(r, cp.status_code, cp.final_url, cp.had_redirect, cp.error, None)
        elif not _allowed(robots_text, r.dest_url):
            r.state, r.classification, r.error = "done", "unknown", "robots_disallowed"
        else:
            to_fetch.append(r)
    if to_fetch:
        results = asyncio.run(_fetch_many([r.dest_url for r in to_fetch], want_body=False, timeout=8.0))
        for r, res in zip(to_fetch, results):
            _apply_check(r, res.status, res.final_url, bool(res.chain), res.error, res.elapsed_ms)
    db.flush()
    return db.query(LinkCheck.id).filter_by(scan_id=scan.id, state="pending").first() is not None


def progress(db: Session, scan_id: str) -> dict:
    return {
        "pages_checked": db.query(CrawlPage).filter_by(scan_id=scan_id, state="done").count(),
        "pages_queued": db.query(CrawlPage).filter_by(scan_id=scan_id, state="queued").count(),
        "links_checked": db.query(LinkCheck).filter_by(scan_id=scan_id, state="done").count(),
        "links_pending": db.query(LinkCheck).filter_by(scan_id=scan_id, state="pending").count(),
    }
