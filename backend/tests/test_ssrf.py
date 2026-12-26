import pytest

from app.security.ssrf import UnsafeURL, is_public_address, normalize_url, validate_target


@pytest.mark.parametrize("raw", [
    "file:///etc/passwd", "ftp://example.com", "gopher://example.com",
    "http://user:pass@8.8.8.8", "https://8.8.8.8:22", "http://localhost", "https://api.localhost",
    "http://metadata.google.internal", "", "   ",
])
def test_normalize_rejects_unsafe_input(raw):
    with pytest.raises(UnsafeURL):
        normalize_url(raw)


@pytest.mark.parametrize("raw", [
    "http://127.0.0.1", "http://127.0.0.1:8080", "http://10.0.0.5", "http://192.168.1.10",
    "http://172.16.0.1", "http://169.254.169.254/latest/meta-data", "http://[::1]",
    "http://[::ffff:127.0.0.1]", "http://[fe80::1]", "http://100.64.0.1", "http://0.0.0.0",
])
def test_validate_blocks_internal_addresses(raw):
    with pytest.raises(UnsafeURL):
        validate_target(raw)


def test_public_literal_is_allowed_without_dns():
    target = validate_target("https://8.8.8.8/")
    assert target.ip == "8.8.8.8"
    assert target.scheme == "https"


def test_ipv4_mapped_private_is_blocked():
    assert is_public_address("::ffff:10.0.0.1") is False
    assert is_public_address("::ffff:8.8.8.8") is True


def test_default_scheme_is_https_and_path_kept():
    assert normalize_url("8.8.8.8/a?b=1") == "https://8.8.8.8/a?b=1"
