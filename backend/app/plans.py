"""Plan limits. Crawl coverage is the same on every plan: full-site scans for all.
Quotas that remain are websites, members, scans per day and uptime frequency."""

PLANS: dict[str, dict[str, int]] = {
    "free": {"websites": 25, "scans_per_day": 10, "crawl_pages": 250000, "uptime_min_interval": 60, "members": 1},
    "pro": {"websites": 100, "scans_per_day": 200, "crawl_pages": 250000, "uptime_min_interval": 5, "members": 5},
    "agency": {"websites": 500, "scans_per_day": 1000, "crawl_pages": 250000, "uptime_min_interval": 5, "members": 25},
    "enterprise": {"websites": 10000, "scans_per_day": 100000, "crawl_pages": 250000, "uptime_min_interval": 1, "members": 1000},
}


def limits_for(plan: str) -> dict[str, int]:
    return PLANS.get(plan, PLANS["free"])
