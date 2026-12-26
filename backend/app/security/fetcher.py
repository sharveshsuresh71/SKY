"""Safe HTTP fetching: every hop is validated, connections are pinned to the
validated IP, redirects are followed manually, and bodies are size-capped."""

import time
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlunsplit

import httpx

from app.config import settings
from app.security.ssrf import UnsafeURL, validate_target

MAX_REDIRECTS = 5
MAX_BODY_BYTES = 2_000_000
REDIRECT_CODES = {301, 302, 303, 307, 308}


@dataclass
class FetchResult:
    url: str
    status: int | None = None
    final_url: str = ""
    chain: list[dict] = field(default_factory=list)
    elapsed_ms: float = 0.0
    error: str | None = None          # "timeout", "blocked: ...", "dns: ...", "connection: ...", "redirect loop"
    headers: dict = field(default_factory=dict)
    body: bytes = b""
    ip: str | None = None


async def safe_fetch(url: str, *, want_body: bool = False, timeout: float = 10.0) -> FetchResult:
    started = time.perf_counter()

    def elapsed() -> float:
        return round((time.perf_counter() - started) * 1000, 1)

    chain: list[dict] = []
    seen: set[str] = set()
    current = url
    timeout_cfg = httpx.Timeout(connect=5.0, read=timeout, write=5.0, pool=5.0)

    async with httpx.AsyncClient(
        timeout=timeout_cfg,
        follow_redirects=False,
        headers={"User-Agent": settings.scanner_user_agent, "Accept": "text/html,*/*;q=0.8"},
    ) as client:
        for _ in range(MAX_REDIRECTS + 1):
            if current in seen:
                return FetchResult(url, None, current, chain, elapsed(), "redirect loop detected")
            seen.add(current)
            try:
                target = validate_target(current)
            except UnsafeURL as exc:
                msg = str(exc)
                prefix = "dns" if "resolved" in msg or "DNS" in msg else "blocked"
                return FetchResult(url, None, current, chain, elapsed(), f"{prefix}: {msg}")

            pinned = urlunsplit((target.scheme, target.ip_netloc, target.path, "", ""))
            extensions = {} if target.is_ip_literal else {"sni_hostname": target.host}
            try:
                async with client.stream(
                    "GET", pinned, headers={"Host": target.host_header}, extensions=extensions
                ) as resp:
                    status = resp.status_code
                    headers = {k.lower(): v for k, v in resp.headers.items()}
                    if status in REDIRECT_CODES and "location" in headers:
                        nxt = urljoin(current, headers["location"])
                        chain.append({"from": current, "to": nxt, "status": status})
                        current = nxt
                        continue
                    body = b""
                    if want_body:
                        async for chunk in resp.aiter_bytes():
                            body += chunk
                            if len(body) > MAX_BODY_BYTES:
                                break
                    return FetchResult(
                        url=url, status=status, final_url=current, chain=chain,
                        elapsed_ms=elapsed(), headers=headers, body=body, ip=target.ip,
                    )
            except httpx.TimeoutException:
                return FetchResult(url, None, current, chain, elapsed(), "timeout")
            except httpx.HTTPError as exc:
                return FetchResult(url, None, current, chain, elapsed(), f"connection: {type(exc).__name__}")
    return FetchResult(url, None, current, chain, elapsed(), "too many redirects")
