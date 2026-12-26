"""Job queue. With REDIS_URL set, jobs go to RQ and run in `python -m app.worker`.
Without it (development and tests), jobs run inline so the app still works."""

import logging
from collections.abc import Callable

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
        func(*args, **kwargs)
        return "inline"
    job = q.enqueue(func, *args, job_timeout=900, result_ttl=3600, **kwargs)
    return job.id
