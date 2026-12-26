"""Every test database is built by running the real Alembic migrations, so the
migrations themselves are exercised on each test run."""

import os
import tempfile

_db_file = tempfile.mktemp(suffix=".db")
os.environ["DATABASE_URL"] = f"sqlite:///{_db_file}"
os.environ["JWT_SECRET"] = "test-secret-with-enough-length-0123456789"
os.environ["REDIS_URL"] = ""
os.environ["SMTP_HOST"] = ""
os.environ["RATE_LIMITS_ENABLED"] = "false"  # tests share one client IP; limiter has its own test

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

_cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
_cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "migrations"))
command.upgrade(_cfg, "head")
