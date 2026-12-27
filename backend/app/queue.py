"""Job queue. With REDIS_URL set, jobs go to RQ and run in `python -m app.worker`.
Without it, jobs run in a background thread so HTTP requests stay responsive."""

import logging
from collections.abc import Callable
from threading import Thread
import uuid

from app.config import settings

log = logging.getLogger("sky.queue")
_queue = None


def _get_queue():
    global _queue
    if _queue is None and settings.redis_url:
        from redis import Redis
        from rq import Queue

        _queue = Queue("sky", connection=Redis.from_url(settings.redis_url))
    return _queue


def enqueue(func: Callable, *args, **kwargs) -> str:
    q = _get_queue()
    if q is None:
        return _enqueue_thread(func, *args, **kwargs)
    try:
        job = q.enqueue(func, *args, job_timeout=900, result_ttl=3600, **kwargs)
        return job.id
    except Exception:
        # Keep scans usable if Redis is configured but temporarily unavailable.
        log.exception("Redis enqueue failed; falling back to a background thread")
        return _enqueue_thread(func, *args, **kwargs)


def _enqueue_thread(func: Callable, *args, **kwargs) -> str:
    # Never run a full-site crawl inside the HTTP request. It can exceed proxy
    # timeouts and make the Scan button appear broken.
    job_id = str(uuid.uuid4())
    thread = Thread(target=func, args=args, kwargs=kwargs, name=f"sky-job-{job_id[:8]}", daemon=True)
    thread.start()
    return job_id
