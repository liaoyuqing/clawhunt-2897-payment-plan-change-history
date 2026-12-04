"""Environment report for the delivery evidence pack (no credentials printed)."""
from __future__ import annotations

import importlib.metadata as md
import os
import platform
import sys

import psycopg
from sqlalchemy.engine import make_url


def main() -> int:
    print("python", sys.version.split()[0])
    print("platform", platform.platform())
    for pkg in ("fastapi", "starlette", "sqlalchemy", "alembic", "psycopg",
                "pytest", "httpx", "pydantic", "pydantic-settings", "uvicorn"):
        try:
            print(pkg, md.version(pkg))
        except md.PackageNotFoundError:
            print(pkg, "missing")
    url = os.environ.get("CRM_DATABASE_URL")
    if not url:
        print("database not configured")
        return 0
    dsn = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    with psycopg.connect(dsn, connect_timeout=15) as conn:
        print("server", conn.execute("show server_version").fetchone()[0])
        row = conn.execute("select version()").fetchone()[0]
        print("version", row.split(",")[0])
        exts = conn.execute("select extname, extversion from pg_extension order by extname").fetchall()
        print("extensions", "; ".join(f"{n} {v}" for n, v in exts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
