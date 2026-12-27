"""Pure HTML and scoring logic. No network access, so it is easy to test."""

from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

SECURITY_HEADERS = {
    "strict-transport-security": "Add a Strict-Transport-Security header to force HTTPS.",
    "content-security-policy": "Add a Content-Security-Policy header to limit script and resource sources.",
    "x-content-type-options": "Add 'X-Content-Type-Options: nosniff'.",
    "x-frame-options": "Add 'X-Frame-Options: DENY' or a CSP frame-ancestors directive.",
}


def same_host(a: str, b: str) -> bool:
    return urlsplit(a).hostname == urlsplit(b).hostname


def analyze_html(base_url: str, html: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    meta_desc_tag = soup.find("meta", attrs={"name": "description"})
    meta_description = (meta_desc_tag.get("content") or "").strip() if meta_desc_tag else ""
    canonical_tag = soup.find("link", rel=lambda v: v and "canonical" in [x.lower() for x in (v if isinstance(v, list) else [v])])
    canonical = urljoin(base_url, canonical_tag["href"]) if canonical_tag and canonical_tag.get("href") else ""

    links: list[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
            continue
        absolute = urljoin(base_url, href)
        if urlsplit(absolute).scheme in ("http", "https"):
            links.append(absolute)

    resources: list[str] = []
    for tag, attr in (("img", "src"), ("script", "src")):
        for el in soup.find_all(tag, **{attr: True}):
            resources.append(urljoin(base_url, el[attr].strip()))
    for el in soup.find_all("link", rel=True, href=True):
        rels = el["rel"] if isinstance(el["rel"], list) else [el["rel"]]
        if any(r.lower() == "stylesheet" for r in rels):
            resources.append(urljoin(base_url, el["href"].strip()))

    def unique(items: list[str]) -> list[str]:
        seen, out = set(), []
        for item in items:
            if item not in seen:
                seen.add(item)
                out.append(item)
        return out

    links = unique(links)
    resources = unique(resources)
    return {
        "title": title,
        "meta_description": meta_description,
        "canonical": canonical,
        "h1_count": len(soup.find_all("h1")),
        "headings": [h.get_text(" ", strip=True)[:180] for h in soup.find_all(["h1", "h2"])[:12] if h.get_text(" ", strip=True)],
        "text_sample": " ".join(soup.get_text(" ", strip=True).split())[:5000],
        "links": links,
        "resources": resources,
    }


def describe_website(title: str, description: str, headings: list[str], text_sample: str) -> dict:
    """Infer a plain-language site purpose from visible homepage evidence only."""
    corpus = " ".join([title, description, *headings, text_sample]).lower()
    rules = [
        ("E-commerce", ("add to cart", "shopping cart", "checkout", "shop now", "product price", "buy now"), "This website appears to sell products or accept online orders."),
        ("SaaS / Web application", ("sign in", "dashboard", "get started", "workspace", "subscription", "free trial", "create account"), "This website appears to provide an online software product or web application."),
        ("Documentation", ("documentation", "api reference", "getting started", "installation", "developer guide"), "This website appears to provide product or developer documentation."),
        ("Blog / Publication", ("latest articles", "blog", "read more", "published", "author"), "This website appears to publish articles, updates, or editorial content."),
        ("News / Media", ("breaking news", "latest news", "newsroom", "live updates", "reporting"), "This website appears to publish news or media coverage."),
        ("Education", ("courses", "lessons", "enroll", "students", "learning", "curriculum"), "This website appears to provide educational content, courses, or learning resources."),
        ("Portfolio", ("portfolio", "selected work", "my projects", "case studies", "hire me"), "This website appears to showcase a person’s work, projects, or professional services."),
        ("Community", ("community", "forum", "discussions", "members", "join the conversation"), "This website appears to host a community or discussion space."),
        ("Nonprofit / Cause", ("donate", "volunteer", "our mission", "make a difference", "nonprofit"), "This website appears to support a cause, nonprofit, or community initiative."),
    ]
    scored = []
    for label, terms, purpose in rules:
        hits = [term for term in terms if term in corpus]
        if hits:
            scored.append((len(hits), label, purpose, hits))
    scored.sort(reverse=True)
    if scored:
        score, label, purpose, hits = scored[0]
        confidence = "high" if score >= 3 else "medium" if score == 2 else "low"
        signals = hits[:5]
    else:
        label = "Business / Informational website"
        purpose = "This appears to be an informational or business website. Its exact purpose is not clear from the publicly visible homepage text."
        confidence = "low"
        signals = []
    return {
        "site_type": label, "purpose": purpose, "confidence": confidence,
        "title": title[:300], "meta_description": description[:500],
        "main_headings": headings[:8], "evidence_terms": signals,
        "note": "Automated estimate based on publicly visible homepage content; verify with the site owner."
    }


def classify_status(status: int | None, error: str | None, had_redirect: bool) -> str:
    """Classification per the SKY spec. 401/403/429 are never labelled broken."""
    if error:
        if error == "timeout":
            return "timeout"
        if error.startswith("blocked") or error.startswith("dns") or error.startswith("connection") or error == "redirect loop detected":
            return "broken" if not error.startswith("blocked") else "unknown"
        return "unknown"
    if status is None:
        return "unknown"
    if 200 <= status < 300:
        return "redirected" if had_redirect else "healthy"
    if 300 <= status < 400:
        return "unknown"
    if status in (401, 403):
        return "forbidden"
    if status == 429:
        return "rate_limited"
    if status in (404, 410) or status >= 500:
        return "broken"
    return "unknown"


CATEGORY_WEIGHTS = {"availability": 30, "links_http": 25, "ssl_security": 20, "performance": 15, "seo": 10}


def compute_score(facts: dict) -> dict:
    """Weighted 0-100 score built only from measured categories.

    facts keys (None = not measured):
      homepage_up: bool | None
      homepage_status: int | None
      links_checked: int | None
      broken_links: int
      https: bool | None
      tls_valid: bool | None
      days_to_expiry: int | None
      missing_security_headers: int | None   (out of 4)
      response_ms: float | None
      seo_passed: int | None                 (out of 5)
    """
    parts: dict[str, float | None] = {}

    up = facts.get("homepage_up")
    parts["availability"] = None if up is None else (100.0 if up else 0.0)

    checked = facts.get("links_checked")
    if checked is None:
        parts["links_http"] = None
    else:
        penalty = facts.get("broken_links", 0) * 10
        if facts.get("homepage_status") and facts["homepage_status"] >= 500:
            penalty += 25
        parts["links_http"] = max(0.0, 100.0 - penalty)

    https = facts.get("https")
    if https is None:
        parts["ssl_security"] = None
    else:
        pieces = []
        if https is False:
            pieces.append(0.0)
        else:
            tls_valid = facts.get("tls_valid")
            days = facts.get("days_to_expiry")
            if tls_valid is None:
                pieces.append(None)
            elif not tls_valid or days is None:
                pieces.append(0.0)
            elif days >= 30:
                pieces.append(100.0)
            elif days >= 14:
                pieces.append(60.0)
            elif days > 0:
                pieces.append(30.0)
            else:
                pieces.append(0.0)
        missing = facts.get("missing_security_headers")
        if missing is not None:
            pieces.append(max(0.0, 100.0 - 25.0 * missing))
        measured = [p for p in pieces if p is not None]
        parts["ssl_security"] = sum(measured) / len(measured) if measured else None

    ms = facts.get("response_ms")
    if ms is None:
        parts["performance"] = None
    elif ms <= 500:
        parts["performance"] = 100.0
    elif ms <= 1500:
        parts["performance"] = 70.0
    elif ms <= 3000:
        parts["performance"] = 40.0
    else:
        parts["performance"] = 10.0

    seo = facts.get("seo_passed")
    parts["seo"] = None if seo is None else seo / 5 * 100.0

    measured_weight = sum(CATEGORY_WEIGHTS[k] for k, v in parts.items() if v is not None)
    if measured_weight == 0:
        overall = None
    else:
        overall = round(sum(CATEGORY_WEIGHTS[k] * v for k, v in parts.items() if v is not None) / measured_weight, 1)
    return {
        "overall": overall,
        "categories": {k: (None if v is None else round(v, 1)) for k, v in parts.items()},
        "weights": CATEGORY_WEIGHTS,
        "provisional": any(v is None for v in parts.values()),
    }


def uptime_summary(results: list[bool]) -> dict:
    total = len(results)
    if total == 0:
        return {"percent": None, "checks": 0, "note": "No uptime observations yet."}
    up = sum(1 for r in results if r)
    return {
        "percent": round(up / total * 100, 3),
        "checks": total,
        "note": f"Based on {total} observed checks. Uptime reflects only the moments SKY checked.",
    }


PAGE_CHECKS = ("title", "meta_description", "canonical", "h1")
EVIDENCE_LIMIT = 10


def seo_checks(pages: dict[str, dict], base: str, robots_ok: bool, sitemap_ok: bool) -> dict:
    """SEO and metadata checks across every crawled HTML page.

    Score: 80% page-level pass rate (each page, each check), 20% site-level
    (robots.txt and sitemap.xml). Returned as points out of 5 so the weighted
    scorer keeps its existing scale. None means nothing could be measured."""
    if not pages:
        return {"score_points": None, "issues": []}
    failing: dict[str, list[str]] = {c: [] for c in PAGE_CHECKS}
    for url, p in pages.items():
        if not p.get("title"):
            failing["title"].append(url)
        if not p.get("meta_description"):
            failing["meta_description"].append(url)
        if not p.get("canonical"):
            failing["canonical"].append(url)
        if p.get("h1_count", 0) != 1:
            failing["h1"].append(url)
    n = len(pages)
    page_fraction = 1 - sum(len(v) for v in failing.values()) / (n * len(PAGE_CHECKS))
    site_fraction = (int(robots_ok) + int(sitemap_ok)) / 2
    points = round((0.8 * page_fraction + 0.2 * site_fraction) * 5, 3)

    issues: list[dict] = []

    def add(key: str, severity: str, title: str, urls: list[str], detail: str, fix: str, extra: dict | None = None) -> None:
        issues.append({
            "key": key, "category": "seo", "severity": severity, "title": title,
            "affected_url": urls[0], "source_url": urls[0], "detail": detail,
            "evidence": {"pages": urls[:EVIDENCE_LIMIT], "page_count": len(urls), **(extra or {})},
            "fix": fix,
        })

    if failing["title"]:
        add("seo:title-missing", "medium", f"Missing page title on {len(failing['title'])} page(s)",
            failing["title"], "These pages have no <title> element.",
            "Add a unique, descriptive <title> to the head of each page.")
    if failing["meta_description"]:
        add("seo:meta-description-missing", "low", f"Missing meta description on {len(failing['meta_description'])} page(s)",
            failing["meta_description"], "These pages have no meta description.",
            'Add <meta name="description" content="..."> with a short summary of each page.')
    if failing["canonical"]:
        add("seo:canonical-missing", "low", f"Missing canonical link on {len(failing['canonical'])} page(s)",
            failing["canonical"], "These pages have no rel=canonical link.",
            'Add <link rel="canonical" href="..."> pointing at the preferred URL of each page.')
    if failing["h1"]:
        add("seo:h1", "low", f"{len(failing['h1'])} page(s) without exactly one H1 heading",
            failing["h1"], "A page should have one H1 that describes its main topic.",
            "Use exactly one <h1> per page.")

    by_title: dict[str, list[str]] = {}
    for url, p in pages.items():
        if p.get("title"):
            by_title.setdefault(p["title"].strip().lower(), []).append(url)
    dupes = [urls for urls in by_title.values() if len(urls) > 1]
    if dupes:
        flat = [u for group in dupes for u in group]
        add("seo:duplicate-title", "low", f"Duplicate page titles on {len(flat)} page(s)", flat,
            "Several pages share the same title, which weakens search snippets.",
            "Give each page a unique title that describes its content.",
            {"groups": len(dupes)})
    return {"score_points": points, "issues": issues}
