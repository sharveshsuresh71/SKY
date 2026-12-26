"""SSRF protection for every outbound request SKY makes on behalf of a user.

Rules enforced here:
- Only http/https schemes, only approved ports, no embedded credentials.
- Every hostname is resolved; EVERY resolved address must be public.
- Loopback, private, link-local, reserved, multicast, unspecified and
  cloud-metadata addresses are rejected (IPv4 and IPv6, including
  IPv4-mapped IPv6 such as ::ffff:127.0.0.1).
- The connection is pinned to the validated IP (callers connect to `ip`
  and send the original Host / SNI), which defeats DNS rebinding between
  validation and connection.
Callers must call validate_target() again for every redirect hop.
"""

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_PORTS = {80, 443, 8080, 8443}
BLOCKED_HOSTNAMES = {"localhost", "localhost.localdomain", "metadata", "metadata.google.internal", "instance-data"}
METADATA_ADDRESSES = {"169.254.169.254", "169.254.170.2", "100.100.100.200", "fd00:ec2::254"}
EXTRA_BLOCKED_NETS = [
    ipaddress.ip_network("100.64.0.0/10"),   # carrier-grade NAT
    ipaddress.ip_network("192.0.0.0/24"),    # IETF protocol assignments
    ipaddress.ip_network("198.18.0.0/15"),   # benchmarking
    ipaddress.ip_network("240.0.0.0/4"),     # reserved
]


class UnsafeURL(ValueError):
    """Raised when a URL or resolved address must not be fetched."""


@dataclass(frozen=True)
class SafeTarget:
    url: str
    scheme: str
    host: str          # original hostname (used for Host header and SNI)
    port: int
    ip: str            # validated address to connect to
    path: str          # path + query

    @property
    def host_header(self) -> str:
        default = 443 if self.scheme == "https" else 80
        return self.host if self.port == default else f"{self.host}:{self.port}"

    @property
    def ip_netloc(self) -> str:
        ip = ipaddress.ip_address(self.ip)
        base = f"[{self.ip}]" if ip.version == 6 else self.ip
        return f"{base}:{self.port}"

    @property
    def is_ip_literal(self) -> bool:
        try:
            ipaddress.ip_address(self.host)
            return True
        except ValueError:
            return False


def is_public_address(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if address in METADATA_ADDRESSES or str(ip) in METADATA_ADDRESSES:
        return False
    blocked = (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )
    if blocked:
        return False
    if isinstance(ip, ipaddress.IPv4Address) and any(ip in net for net in EXTRA_BLOCKED_NETS):
        return False
    return True


def normalize_url(raw: str) -> str:
    """Return a canonical http(s) URL or raise UnsafeURL. No network access."""
    value = (raw or "").strip()
    if not value:
        raise UnsafeURL("Enter a website address.")
    if "://" not in value:
        value = "https://" + value
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError as exc:
        raise UnsafeURL("That address is not a valid URL.") from exc
    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise UnsafeURL("Only http and https addresses can be monitored.")
    if parts.username or parts.password:
        raise UnsafeURL("Addresses with embedded credentials are not allowed.")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeURL("The address has no hostname.")
    if port is not None and port not in ALLOWED_PORTS:
        raise UnsafeURL(f"Port {port} is not allowed. Use 80, 443, 8080 or 8443.")
    if host in BLOCKED_HOSTNAMES or host.endswith(".localhost") or host.endswith(".internal"):
        raise UnsafeURL("That hostname is not allowed.")
    path = parts.path or "/"
    query = f"?{parts.query}" if parts.query else ""
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and port != (443 if scheme == "https" else 80):
        netloc = f"{netloc}:{port}"
    return f"{scheme}://{netloc}{path}{query}"


def resolve_public_ip(host: str, port: int) -> str:
    """Resolve host and require every returned address to be public."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURL("The domain could not be resolved (DNS failure).") from exc
    addresses = []
    for info in infos:
        addr = info[4][0].split("%")[0]  # strip IPv6 zone id
        if addr not in addresses:
            addresses.append(addr)
    if not addresses:
        raise UnsafeURL("The domain did not resolve to any address.")
    for addr in addresses:
        if not is_public_address(addr):
            raise UnsafeURL("The domain resolves to a private or reserved address and cannot be monitored.")
    # Prefer IPv4 for predictable connections.
    for addr in addresses:
        if ipaddress.ip_address(addr).version == 4:
            return addr
    return addresses[0]


def validate_target(raw_url: str) -> SafeTarget:
    """Full validation including DNS. Call again for every redirect hop."""
    canonical = normalize_url(raw_url)
    parts = urlsplit(canonical)
    scheme = parts.scheme
    host = (parts.hostname or "").lower()
    port = parts.port or (443 if scheme == "https" else 80)
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if not is_public_address(str(literal)):
            raise UnsafeURL("Private, loopback and reserved addresses cannot be monitored.")
        ip = str(literal)
    else:
        ip = resolve_public_ip(host, port)
    return SafeTarget(
        url=canonical,
        scheme=scheme,
        host=host,
        port=port,
        ip=ip,
        path=(parts.path or "/") + (f"?{parts.query}" if parts.query else ""),
    )


def validate_public_host_for_storage(raw_url: str) -> SafeTarget:
    """Used when adding a website: same checks as validate_target."""
    return validate_target(raw_url)
