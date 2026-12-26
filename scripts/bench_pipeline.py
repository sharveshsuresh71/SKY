"""Measures the pipeline's own overhead (database, parsing, batching), with the
network replaced by an instant synthetic site. Real scans are slower by the
network round-trip per page, which this script does not measure.

    cd backend && python ../scripts/bench_pipeline.py 3000
"""

import os
import sys
import tempfile
import time
import uuid

os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mktemp(suffix='.db')}"
os.environ["RATE_LIMITS_ENABLED"] = "false"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

cfg = Config(os.path.join(os.path.dirname(__file__), "..", "backend", "alembic.ini"))
cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "backend", "migrations"))
command.upgrade(cfg, "head")

from app.db import SessionLocal  # noqa: E402
from app.models import Membership, Organization, Scan, User, Website  # noqa: E402
from app.scanner import jobs, pipeline  # noqa: E402
from app.security.fetcher import FetchResult  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
LINKS_PER_PAGE = 30


def page_html(i: int) -> str:
    links = "".join(f'<a href="/p/{(i * 31 + k) % N}">x</a>' for k in range(LINKS_PER_PAGE))
    return (f"<html><head><title>Page {i}</title><meta name='description' content='d'>"
            f"<link rel='canonical' href='https://8.8.8.8/p/{i}'></head><body><h1>h</h1>{links}</body></html>")


async def fake_fetch(url, want_body=False, timeout=10.0):
    path = url.replace("https://8.8.8.8", "") or "/"
    if path in ("/robots.txt", "/sitemap.xml"):
        return FetchResult(url=url, status=404, final_url=url, elapsed_ms=0.1)
    if path == "/":
        body = page_html(0)
    elif path.startswith("/p/"):
        i = int(path[3:])
        if i >= N:
            return FetchResult(url=url, status=404, final_url=url, elapsed_ms=0.1)
        body = page_html(i)
    else:
        return FetchResult(url=url, status=404, final_url=url, elapsed_ms=0.1)
    return FetchResult(url=url, status=200, final_url=url, elapsed_ms=0.1,
                       headers={"content-type": "text/html"}, body=body.encode())


pipeline.safe_fetch = fake_fetch
jobs.check_tls = lambda *a: {"valid": True, "days_left": 300, "issuer": "x", "expires_at": "2099", "error": None}

db = SessionLocal()
org = Organization(name="bench")
user = User(email=f"b-{uuid.uuid4().hex[:6]}@x.io", name="b", password_hash="x")
db.add_all([org, user])
db.flush()
db.add(Membership(organization_id=org.id, user_id=user.id, role="owner"))
site = Website(organization_id=org.id, url="https://8.8.8.8", host="8.8.8.8", created_by=user.id)
db.add(site)
db.flush()
scan = Scan(website_id=site.id, status="queued", phase="queued")
db.add(scan)
db.commit()
sid = scan.id
db.close()

start = time.perf_counter()
steps = 0
while not jobs.advance(sid):
    steps += 1
elapsed = time.perf_counter() - start

db = SessionLocal()
s = db.get(Scan, sid)
pages = s.pages_crawled
db.close()
rate = pages / elapsed
print(f"pages={pages} steps={steps} seconds={elapsed:.1f} pages_per_second={rate:.0f} coverage={s.summary['crawl']['coverage']}")
print(f"overhead-only projection: 100k pages = {100000 / rate / 60:.1f} min, 250k pages = {250000 / rate / 60:.1f} min")
print("Network time is NOT included. Real scans add round-trip time per page; see the estimate in the summary.")
