from app.scanner.analysis import CATEGORY_WEIGHTS, classify_status, compute_score, uptime_summary


def test_weights_sum_to_100():
    assert sum(CATEGORY_WEIGHTS.values()) == 100


def test_perfect_site_scores_100_and_is_not_provisional_when_all_measured():
    facts = {"homepage_up": True, "homepage_status": 200, "links_checked": 10, "broken_links": 0,
             "https": True, "tls_valid": True, "days_to_expiry": 120, "missing_security_headers": 0,
             "response_ms": 200, "seo_passed": 5}
    result = compute_score(facts)
    assert result["overall"] == 100.0
    assert result["provisional"] is False


def test_unmeasured_categories_are_not_penalized():
    facts = {"homepage_up": True, "homepage_status": 200, "links_checked": None, "broken_links": 0,
             "https": None, "response_ms": None, "seo_passed": None}
    result = compute_score(facts)
    assert result["categories"]["links_http"] is None
    assert result["categories"]["performance"] is None
    assert result["overall"] == 100.0  # only availability measured, and it passed
    assert result["provisional"] is True


def test_site_down_drops_availability_to_zero():
    facts = {"homepage_up": False, "homepage_status": None, "links_checked": None, "https": None,
             "response_ms": None, "seo_passed": None}
    result = compute_score(facts)
    assert result["categories"]["availability"] == 0.0
    assert result["overall"] == 0.0


def test_expiring_certificate_lowers_ssl_category():
    facts = {"homepage_up": True, "https": True, "tls_valid": True, "days_to_expiry": 10,
             "missing_security_headers": 0}
    assert compute_score(facts)["categories"]["ssl_security"] == 65.0  # avg of 30 (expiry) and 100 (headers)


def test_classification_never_marks_auth_or_rate_limit_as_broken():
    assert classify_status(403, None, False) == "forbidden"
    assert classify_status(401, None, False) == "forbidden"
    assert classify_status(429, None, False) == "rate_limited"
    assert classify_status(404, None, False) == "broken"
    assert classify_status(503, None, False) == "broken"
    assert classify_status(200, None, True) == "redirected"
    assert classify_status(None, "timeout", False) == "timeout"
    assert classify_status(None, "blocked: private address", False) == "unknown"


def test_uptime_is_computed_from_observations_only():
    assert uptime_summary([])["percent"] is None
    summary = uptime_summary([True, True, True, False])
    assert summary["percent"] == 75.0
    assert summary["checks"] == 4
