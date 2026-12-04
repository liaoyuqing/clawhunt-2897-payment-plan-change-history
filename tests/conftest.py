from __future__ import annotations

import os
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app import db as db_module
from app.config import get_settings
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[1]


def _database_url() -> str:
    url = os.environ.get("CRM_DATABASE_URL")
    if not url:
        pytest.skip("CRM_DATABASE_URL is not set; point it at a PostgreSQL 16 database", allow_module_level=True)
    return url


def _dsn() -> str:
    """Plain libpq DSN derived from the SQLAlchemy URL (driver suffix stripped)."""
    return make_url(_database_url()).set(drivername="postgresql").render_as_string(hide_password=False)


def _connect(**kwargs):
    return psycopg.connect(_dsn(), connect_timeout=15, **kwargs)


@pytest.fixture(scope="session")
def schema_name() -> str:
    """One throwaway schema per test session so runs never collide."""
    name = "t2897_" + uuid.uuid4().hex[:10]
    url = _database_url()
    with _connect(autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(f'CREATE SCHEMA "{name}"')
    yield name
    with _connect(autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(f'DROP SCHEMA "{name}" CASCADE')


@pytest.fixture(scope="session")
def engine(schema_name: str):
    url = _database_url()
    eng = db_module.build_engine(url, search_path=schema_name)
    db_module.reset_engine_for_tests(eng, sessionmaker(bind=eng, expire_on_commit=False, future=True))
    env = os.environ.copy()
    env["CRM_DATABASE_URL"] = url
    # alembic reads CRM_DATABASE_URL; search_path is applied through PGOPTIONS
    env["PGOPTIONS"] = f"-csearch_path={schema_name}"
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(f"alembic upgrade failed: {result.stderr}")
    (REPO_ROOT / "docs" / "checks").mkdir(parents=True, exist_ok=True)
    (REPO_ROOT / "docs" / "checks" / "alembic-upgrade.log").write_text(
        result.stdout + result.stderr, encoding="utf-8"
    )
    yield eng
    db_module.reset_engine_for_tests(None, None)
    eng.dispose()


@pytest.fixture()
def session(engine):
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    sess = factory()
    try:
        yield sess
    finally:
        sess.rollback()
        sess.close()


@pytest.fixture()
def clean_tables(engine):
    with engine.begin() as conn:
        conn.exec_driver_sql("DELETE FROM crm_change_log")
        conn.exec_driver_sql("DELETE FROM crm_payment_receipt")
        conn.exec_driver_sql("DELETE FROM crm_payment_plan")
    yield


@pytest.fixture()
def client(engine):
    _ = engine
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture()
def org_id() -> str:
    return str(uuid.uuid4())


@pytest.fixture()
def contract_id() -> str:
    return str(uuid.uuid4())


@pytest.fixture()
def headers(org_id):
    return {
        "X-Actor-Id": "u-2026001",
        "X-Actor-Name": "controller.a",
        "X-Org-Id": org_id,
        "X-Permissions": "crm.payment.read,crm.payment.write",
    }


@pytest.fixture()
def read_headers(org_id):
    return {
        "X-Actor-Id": "u-2026002",
        "X-Actor-Name": "auditor.b",
        "X-Org-Id": org_id,
        "X-Permissions": "crm.payment.read",
    }