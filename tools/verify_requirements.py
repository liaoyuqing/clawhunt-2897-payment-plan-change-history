"""Requirement-driven verification round (round 1).

Walks every acceptance criterion against a live PostgreSQL database through the
real FastAPI app, prints an AC -> operation -> expected -> actual table, and
writes the machine-readable log docs/checks/ac-states.log plus the full
transcript docs/checks/verify-requirements.log.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import date
from pathlib import Path

import psycopg
from fastapi.testclient import TestClient
from sqlalchemy import make_url
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import db as db_module  # noqa: E402
from app.main import create_app  # noqa: E402

CHECKS_DIR = ROOT / "docs" / "checks"
CHECKS_DIR.mkdir(parents=True, exist_ok=True)

transcript: list[str] = []
rows: list[tuple[str, str, str, str, str]] = []


def log(line: str = "") -> None:
    print(line)
    transcript.append(line)


def record(ac: str, item: str, expected: str, actual: str, evidence: str) -> None:
    """One row of ac-states.log: expected equals actual or the run fails."""
    rows.append((ac, item, expected, actual, evidence))
    status = "PASS" if expected == actual else "FAIL"
    log(f"[{status}] {ac} | {item} | expected={expected!r} | actual={actual!r}")


def main() -> int:
    url = os.environ.get("CRM_DATABASE_URL")
    if not url:
        print("CRM_DATABASE_URL is required")
        return 2
    dsn = make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)
    schema = "v2897_" + uuid.uuid4().hex[:10]
    with psycopg.connect(dsn, autocommit=True, connect_timeout=15) as conn:
        conn.execute(f'CREATE SCHEMA "{schema}"')
    env = os.environ.copy()
    env["CRM_DATABASE_URL"] = url
    env["PGOPTIONS"] = f"-csearch_path={schema}"
    migration = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=str(ROOT), env=env, capture_output=True, text=True,
    )
    if migration.returncode != 0:
        log("alembic upgrade failed:")
        log(migration.stdout + migration.stderr)
        return 1

    engine = db_module.build_engine(url, search_path=schema)
    db_module.reset_engine_for_tests(engine, sessionmaker(bind=engine, expire_on_commit=False, future=True))
    app = create_app()

    org = str(uuid.uuid4())
    contract = str(uuid.uuid4())
    headers = {"X-Actor-Id": "u-3001", "X-Actor-Name": "controller", "X-Org-Id": org,
               "X-Site-Id": str(uuid.uuid4()), "X-Permissions": "crm.payment.read,crm.payment.write"}
    try:
        with TestClient(app) as client:
            run_ac1(client, headers, contract)
            run_ac2(client, headers)
            run_ac3(client, headers)
    finally:
        db_module.reset_engine_for_tests(None, None)
        engine.dispose()
    with psycopg.connect(dsn, autocommit=True, connect_timeout=15) as conn:
        conn.execute(f'DROP SCHEMA "{schema}" CASCADE')

    log("")
    log("AC | state item | expected | actual | evidence")
    failures = 0
    for ac, item, expected, actual, evidence in rows:
        if expected != actual:
            failures += 1
        log(f"{ac} | {item} | {expected} | {actual} | {evidence}")
    out = CHECKS_DIR / "ac-states.log"
    out.write_text(
        "# AC | state item | expected | actual | evidence\n"
        + "\n".join(" | ".join(r) for r in rows) + "\n",
        encoding="utf-8",
    )
    # The full transcript is captured by the caller's stdout redirect, so it is
    # not written again here (writing to the same file would collide).
    log(f"rows={len(rows)} mismatches={failures}")
    return 0 if failures == 0 else 1


def _new_plan(client, headers, contract, *, amount_fen: int, installment_no: int, due: str) -> str:
    response = client.post(
        "/api/crm/payment-plans",
        headers=headers,
        json={
            "contract_id": contract,
            "installment_no": installment_no,
            "amount_due_fen": amount_fen,
            "due_date": due,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def run_ac1(client, headers, contract) -> None:
    log("== AC1: two receipts -> two reason=receipt rows, amounts equal the receipt lines ==")
    plan = _new_plan(client, headers, contract, amount_fen=1_200_000, installment_no=1, due="2026-03-31")
    for amount, number, day in ((500_000, "RC-2026-0001", "2026-01-15"), (300_000, "RC-2026-0002", "2026-02-10")):
        response = client.post(
            f"/api/crm/payment-plans/{plan}/receipts",
            headers=headers,
            json={"amount_fen": amount, "receipt_no": number, "received_on": day},
        )
        assert response.status_code == 201, response.text
        log(f"registered receipt {number} amount_fen={amount}")
    page = client.get(
        f"/api/crm/payment-plans/{plan}/history",
        headers=headers,
        params={"reason": "receipt"},
    ).json()
    items = page["items"]
    record("AC1", "receipt history rows", "2", str(len(items)), "docs/checks/ac1-receipts.log")
    record(
        "AC1", "actions",
        "event,event", ",".join(item["action"] for item in items), "docs/checks/ac1-receipts.log",
    )
    record(
        "AC1", "amount_received_fen old->new, newest first",
        "500000->800000,0->500000",
        ",".join(
            f"{item['changes']['amount_received_fen']['old']}->{item['changes']['amount_received_fen']['new']}"
            for item in items
        ),
        "docs/checks/ac1-receipts.log",
    )
    record(
        "AC1", "receipt amounts carried by the rows",
        "500000,300000",
        ",".join(str(item["changes"]["receipt_amount_fen"]["new"]) for item in reversed(items)),
        "docs/checks/ac1-receipts.log",
    )
    record(
        "AC1", "distinct receipt_id values", "2",
        str(len({item["changes"]["receipt_id"]["new"] for item in items})), "docs/checks/ac1-receipts.log",
    )
    log(json.dumps(items, indent=2, ensure_ascii=False)[:1200])
    (CHECKS_DIR / "ac1-receipts.log").write_text(
        json.dumps({"plan_id": plan, "items": items}, indent=2, ensure_ascii=False), encoding="utf-8"
    )

def run_ac2(client, headers) -> None:
    log("== AC2: every history row of one split shares one operation_id ==")
    contract = str(uuid.uuid4())
    first = _new_plan(client, headers, contract, amount_fen=500_000, installment_no=1, due="2026-01-31")
    middle = _new_plan(client, headers, contract, amount_fen=900_000, installment_no=2, due="2026-02-28")
    last = _new_plan(client, headers, contract, amount_fen=700_000, installment_no=3, due="2026-03-31")
    log(f"contract {contract}: installments {first}, {middle}, {last}")
    response = client.post(
        f"/api/crm/payment-plans/{middle}/split",
        headers=headers,
        json={
            "parts": [
                {"amount_due_fen": 400_000, "due_date": "2026-02-15"},
                {"amount_due_fen": 500_000, "due_date": "2026-03-10"},
            ],
            "remark": "split for staged delivery",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    operation_id = body["operation_id"]
    log(f"split accepted, operation_id={operation_id}, rows written={body['history_rows']}")

    page = client.get(
        f"/api/crm/contracts/{contract}/payment-plans/history",
        headers=headers,
        params={"limit": 200},
    ).json()
    items = page["items"]
    operation_rows = [item for item in items if item["operation_id"] == operation_id]
    record("AC2", "rows written by the split", "3", str(len(operation_rows)), "docs/checks/ac2-split.log")
    record(
        "AC2", "distinct operation_id on those rows", "1",
        str(len({item["operation_id"] for item in operation_rows})), "docs/checks/ac2-split.log",
    )
    record(
        "AC2", "installments touched", "3",
        str(len({item["object_id"] for item in operation_rows})), "docs/checks/ac2-split.log",
    )
    record(
        "AC2", "actions on those rows, oldest first", "event,create,event",
        ",".join(item["action"] for item in reversed(operation_rows)), "docs/checks/ac2-split.log",
    )
    record(
        "AC2", "reasons on those rows", "split,split,split",
        ",".join(item["reason"] for item in reversed(operation_rows)), "docs/checks/ac2-split.log",
    )
    renumber = [item for item in operation_rows if item["object_id"] == last]
    record(
        "AC2", "renumbered installment old->new", "3->4",
        f"{renumber[0]['changes']['installment_no']['old']}->{renumber[0]['changes']['installment_no']['new']}"
        if renumber else "missing",
        "docs/checks/ac2-split.log",
    )
    closing = client.get(
        f"/api/crm/contracts/{contract}/payment-plans/history",
        headers=headers,
        params={"limit": 200, "action": "create"},
    ).json()
    record(
        "AC2", "installments that exist after the split", "4",
        str(closing["total_returned"]), "docs/checks/ac2-split.log",
    )
    log(json.dumps(operation_rows, indent=2, ensure_ascii=False)[:1600])
    (CHECKS_DIR / "ac2-split.log").write_text(
        json.dumps(
            {"operation_id": operation_id, "history_rows": operation_rows, "contract_id": contract},
            indent=2, ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def run_ac3(client, headers) -> None:
    log("== AC3: contract history keeps the rows of a merged installment ==")
    contract = str(uuid.uuid4())
    keeper = _new_plan(client, headers, contract, amount_fen=800_000, installment_no=1, due="2026-04-30")
    absorbed = _new_plan(client, headers, contract, amount_fen=200_000, installment_no=2, due="2026-05-31")
    receipt = client.post(
        f"/api/crm/payment-plans/{absorbed}/receipts",
        headers=headers,
        json={"amount_fen": 50_000, "receipt_no": "RC-3-1", "received_on": "2026-01-10"},
    )
    assert receipt.status_code == 201, receipt.text
    merged = client.post(
        f"/api/crm/payment-plans/{absorbed}/merge",
        headers=headers,
        json={"target_plan_id": keeper, "remark": "absorbed before signing"},
    )
    assert merged.status_code == 201, merged.text
    merge_operation = merged.json()["operation_id"]
    log(f"merged {absorbed} into {keeper}, operation_id={merge_operation}")

    page = client.get(
        f"/api/crm/contracts/{contract}/payment-plans/history",
        headers=headers,
        params={"limit": 200},
    ).json()
    items = page["items"]
    object_ids = {item["object_id"] for item in items}
    record(
        "AC3", "merged installment present in contract history", "true",
        str(absorbed in object_ids).lower(), "docs/checks/ac3-merged.log",
    )
    record(
        "AC3", "installments spanned by the contract history", "2",
        str(page["installment_count"]), "docs/checks/ac3-merged.log",
    )
    absorbed_rows = [item for item in items if item["object_id"] == absorbed]
    record(
        "AC3", "history rows still readable for the merged row", "3",
        str(len(absorbed_rows)), "docs/checks/ac3-merged.log",
    )
    merge_rows = [item for item in absorbed_rows if item["operation_id"] == merge_operation]
    record(
        "AC3", "merged_into_id recorded", keeper,
        merge_rows[0]["changes"]["merged_into_id"]["new"] if merge_rows else "missing",
        "docs/checks/ac3-merged.log",
    )
    record(
        "AC3", "rows ordered newest first", "true",
        str([i["seq"] for i in items] == sorted((i["seq"] for i in items), reverse=True)).lower(),
        "docs/checks/ac3-merged.log",
    )
    single = client.get(f"/api/crm/payment-plans/{absorbed}/history", headers=headers)
    record(
        "AC3", "single-plan history of a merged row", "200",
        str(single.status_code), "docs/checks/ac3-merged.log",
    )
    log(json.dumps(items, indent=2, ensure_ascii=False)[:1600])
    (CHECKS_DIR / "ac3-merged.log").write_text(
        json.dumps({"items": items, "installment_count": page["installment_count"]},
                   indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


if __name__ == "__main__":
    raise SystemExit(main())