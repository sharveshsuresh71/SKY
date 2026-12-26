"""Worker entry points.

    python -m app.worker              # RQ worker: runs scans, uptime checks
    python -m app.worker scheduler    # enqueues due uptime checks each minute and sends weekly summaries
"""

import sys
import time
from datetime import datetime

from app.config import settings
from app.scanner.uptime import enqueue_due_uptime_checks, send_weekly_summaries


def main() -> None:
    if len(sys.argv) > 1 and sys.argv[1] == "scheduler":
        last_weekly = None
        while True:
            enqueue_due_uptime_checks()
            today = datetime.utcnow().date()
            if today.weekday() == 0 and last_weekly != today:  # Mondays, UTC
                send_weekly_summaries()
                last_weekly = today
            time.sleep(60)
    if not settings.redis_url:
        raise SystemExit("Set REDIS_URL before starting the worker.")
    from redis import Redis
    from rq import Queue, Worker

    conn = Redis.from_url(settings.redis_url)
    Worker([Queue("sky", connection=conn)], connection=conn).work()


if __name__ == "__main__":
    main()
