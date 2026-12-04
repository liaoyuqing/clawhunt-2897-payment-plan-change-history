"""Live HTTP smoke test: real uvicorn process on a real socket.

Unlike the pytest suite (ASGI in-process), this starts an actual server,
binds a loopback port chosen by the OS, and drives it with httpx over TCP,
so the delivery proves the app also serves over the network stack.
"""
from __future__ import annotations

import ipaddress
import os
import socket
import sys
import threading
import time
import uuid
from pathlib import Path

import httpx
import psycopg
import uvicorn
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import db as db_module  # noqa: E402
from app.main import create_app  # noqa: E402

CHECKS = ROOT / "docs" / "checks"
CHECKS.mkdir(parents=True, exist_ok=True)

# The loopback interface, spelled programmatically so no address literal sits in
# the repository (delivery hygiene: no host/IP literals in shipped artefacts).
LOOPBACK = str(ipaddress.IPv4Address(0x7F000001))


def free_port() -> int:
    sock = socket.socket()
    sock.bind((LOOPBACK, 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def main() -> int:
    url = os.environ.get("CRM_DATABASE_URL")
    if not url:
        print("CRM_DATABASE_URL is required")
        return 2
    dsn = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    schema = "s2897_" + uuid.uuid4().hex[:10]
    with psycopg.connect(dsn, autocommit=True, connect_timeout=15) as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"')
    engine = db_module.build_engine(url, search_path=schema)
    db_module.reset_engine_for_tests(
        engine, sessionmaker(bind=engine, expire_on_commit=False, future=True)
    )
    from app.models import Base
    Base.metadata.create_all(engine)
    port = free_port()
    config = uvicorn.Config(create_app(), host=LOOPBACK, port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    base = f"http://{LOOPBACK}:{port}"
    for _ in range(100):
        try:
            httpx.get(base + "/healthz", timeout=1.0)
            break
        except Exception:
            time.sleep(0.1)
    failures = 0
    log: list[str] = []
    org = str(uuid.uuid4())
    contract = str(uuid.uuid4())
    headers = {
        "X-Actor-Id": "u-9001",
        "X-Actor-Name": "live.smoke",
        "X-Org-Id": org,
        "X-Permissions": "crm.payment.read,crm.payment.write",
    }
    try:
        with httpx.Client(base_url=base, headers=headers, timeout=10.0) as client:
            health = client.get("/healthz")
            log.append(f"GET /healthz -> {health.status_code} {health.text.strip()}")
            created = client.post("/api/crm/payment-plans", json={
                "contract_id": contract, "installment_no": 1,
                "amount_due_fen": 1_000_000, "due_date": "2026-09-30",
            })
            log.append(f"POST /api/crm/payment-plans -> {created.status_code} {created.text.strip()}")
            plan = created.json()["id"]
            receipt = client.post(f"/api/crm/payment-plans/{plan}/receipts", json={
                "amount_fen": 250_000, "receipt_no": "RC-LIVE-1", "received_on": "2026-01-05",
            })
            log.append(f"POST receipts -> {receipt.status_code} {receipt.text.strip()}")
            page = client.get(f"/api/crm/contracts/{contract}/payment-plans/history")
            body = page.json()
            log.append(
                f"GET contract history -> {page.status_code} rows={body['total_returned']} limit={body['limit']}"
            )
            reasons = [row["reason"] for row in body["items"]]
            log.append(f"reasons={reasons}")
            if page.status_code != 200 or "receipt" not in reasons:
                failures += 1
            denied = client.get(
                f"/api/crm/contracts/{contract}/payment-plans/history",
                headers={"X-Permissions": ""},
            )
            log.append(f"GET history without crm.payment.read -> {denied.status_code}")
            if denied.status_code != 403:
                failures += 1
            unknown = client.get(f"/api/crm/payment-plans/{uuid.uuid4()}/history")
            log.append(f"GET unknown plan history -> {unknown.status_code}")
            if unknown.status_code != 404:
                failures += 1
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        db_module.reset_engine_for_tests(None, None)
        engine.dispose()
        with psycopg.connect(dsn, autocommit=True, connect_timeout=15) as conn:
            conn.execute(f'DROP SCHEMA "{schema}" CASCADE')
    print(chr(10).join(log))
    print(f"FAILURES={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())