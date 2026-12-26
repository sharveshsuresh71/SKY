import datetime as dt
import socket
import ssl


def check_tls(ip: str, hostname: str, port: int = 443) -> dict:
    """Verify the certificate chain and hostname, connecting to the validated IP."""
    ctx = ssl.create_default_context()
    now = dt.datetime.now(dt.timezone.utc)
    try:
        with socket.create_connection((ip, port), timeout=8) as sock:
            with ctx.wrap_socket(sock, server_hostname=hostname) as ssock:
                cert = ssock.getpeercert()
    except ssl.SSLCertVerificationError as exc:
        return {"valid": False, "hostname_match": "hostname" not in str(exc).lower(), "error": str(exc.verify_message or exc)[:300]}
    except (OSError, ssl.SSLError) as exc:
        return {"valid": False, "hostname_match": None, "error": f"TLS connection failed: {type(exc).__name__}"}
    not_after = dt.datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=dt.timezone.utc)
    issuer_fields = dict(item[0] for item in cert.get("issuer", ()))
    days_left = (not_after - now).days
    return {
        "valid": True,
        "hostname_match": True,
        "issuer": issuer_fields.get("organizationName", "Unknown"),
        "expires_at": not_after.isoformat(),
        "days_left": days_left,
        "error": None,
    }
