"""Migration round-trip: upgrade head, downgrade base, upgrade head again.

Runs in its own throwaway schema so it never touches existing data.
"""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / "docs" / "checks"
CHECKS.mkdir(parents=True, exist_ok=True)


def run(cmd: list[str], env: dict[str, str]) -> tuple[int, str]:
    result = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True)
    return result.returncode, result.stdout + result.stderr


def main() -> int:
    url = os.environ.get("CRM_DATABASE_URL")
    if not url:
        print("CRM_DATABASE_URL is required")
        return 2
    dsn = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    schema = "m2897_" + uuid.uuid4().hex[:10]
    with psycopg.connect(dsn, autocommit=True, connect_timeout=15) as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"')
    env = os.environ.copy()
    env["CRM_DATABASE_URL"] = url
    env["PGOPTIONS"] = f"-csearch_path={schema}"
    log: list[str] = []
    failures = 0
    try:
        steps = [["upgrade", "head"], ["downgrade", "base"], ["upgrade", "head"]]
        for step in steps:
            code, out = run([sys.executable, "-m", "alembic"] + step, env)
            log.append("$ alembic " + " ".join(step) + "  -> exit " + str(code))
            log.append(out.strip())
            if code != 0:
                failures += 1
        with psycopg.connect(dsn, connect_timeout=15) as conn:
            conn.execute(f'SET search_path TO "{schema}"')
            rows = conn.execute(
                "select table_name from information_schema.tables where table_schema = %s",
                (schema,),
            ).fetchall()
            tables = sorted(row[0] for row in rows)
            log.append("tables after the final upgrade: " + str(tables))
            expected = ["alembic_version", "crm_change_log", "crm_payment_plan", "crm_payment_receipt"]
            ok = tables == expected
            log.append("expected " + str(expected) + " -> " + ("OK" if ok else "MISMATCH"))
            if not ok:
                failures += 1
    finally:
        with psycopg.connect(dsn, autocommit=True, connect_timeout=15) as conn:
            conn.execute(f'DROP SCHEMA "{schema}" CASCADE')
    text = chr(10).join(log)
    print(text)
    print(f"FAILURES={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())