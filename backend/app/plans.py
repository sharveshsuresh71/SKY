"""Legacy scanner configuration with no subscription tiers or quotas.

The `plan` argument remains accepted by the legacy scanner interface for
backwards compatibility, but it never changes website, scan, member or crawl
settings. The page ceiling is an operational safety bound per scan.
"""

UNLIMITED = 2_000_000_000
_WORKSPACE_LIMITS = {
    "websites": 0,  # 0 means unlimited
    "scans_per_day": UNLIMITED,
    "crawl_pages": 250_000,
    "uptime_min_interval": 1,
    "members": 0,  # 0 means unlimited
}


def limits_for(_legacy_plan: str = "") -> dict[str, int]:
    return dict(_WORKSPACE_LIMITS)
