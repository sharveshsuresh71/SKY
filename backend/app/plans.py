"""Plan limits. A website limit of 0 means unlimited monitored websites.
Scan volume and team size remain protected by plan quotas."""

PLANS: dict[str, dict[str, int]] = {
    "free": {"websites": 0, "scans_per_day": 1000, "crawl_pages": 250000, "uptime_min_interval": 60, "members": 1},
    "pro": {"websites": 0, "scans_per_day": 5000, "crawl_pages": 250000, "uptime_min_interval": 5, "members": 5},
    "agency": {"websites": 0, "scans_per_day": 10000, "crawl_pages": 250000, "uptime_min_interval": 5, "members": 25},
    "enterprise": {"websites": 0, "scans_per_day": 100000, "crawl_pages": 250000, "uptime_min_interval": 1, "members": 1000},
}


def limits_for(plan: str) -> dict[str, int]:
    return PLANS.get(plan, PLANS["free"])
