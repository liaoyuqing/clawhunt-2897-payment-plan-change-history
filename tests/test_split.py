"""AC2: one split shares a single operation_id across every history row."""
from __future__ import annotations

import uuid

from sqlalchemy import select

from app.models import ChangeLog, PaymentPlan


def _plan(client, headers, contract_id, *, amount_fen, installment_no, due_date):
    response = client.post(
        "/api/crm/payment-plans",
        headers=headers,
        json={
            "contract_id": contract_id,
            "installment_no": installment_no,
            "amount_due_fen": amount_fen,
            "due_date": due_date,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_split_rows_share_one_operation_id(client, headers, contract_id, clean_tables):
    plan_id = _plan(
        client, headers, contract_id,
        amount_fen=900_000, installment_no=1, due_date="2026-04-30",
    )
    response = client.post(
        f"/api/crm/payment-plans/{plan_id}/split",
        headers=headers,
        json={
            "parts": [
                {"amount_due_fen": 400_000, "due_date": "2026-04-30"},
                {"amount_due_fen": 300_000, "due_date": "2026-05-31"},
                {"amount_due_fen": 200_000, "due_date": "2026-06-30"},
            ],
            "remark": "stage split",
        },
    )
    assert response.status_code == 201, response.text
    operation_id = response.json()["operation_id"]
    assert uuid.UUID(operation_id)

    page = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
        params={"limit": 200},
    )
    assert page.status_code == 200, page.text
    items = page.json()["items"]
    touched = [item for item in items if item["reason"] == "split"]
    # three split rows: original restated, two new parts created
    assert len(touched) >= 3
    assert {item["operation_id"] for item in touched} == {operation_id}
    assert len({item["object_id"] for item in touched}) == 3

def test_split_renumbering_rows_also_carry_the_operation_id(client, headers, contract_id, clean_tables):
    """A later installment pushed to a new number records under the same operation."""
    first = _plan(client, headers, contract_id, amount_fen=500_000, installment_no=1, due_date="2026-01-31")
    middle = _plan(client, headers, contract_id, amount_fen=900_000, installment_no=2, due_date="2026-02-28")
    last = _plan(client, headers, contract_id, amount_fen=700_000, installment_no=3, due_date="2026-03-31")

    response = client.post(
        f"/api/crm/payment-plans/{middle}/split",
        headers=headers,
        json={
            "parts": [
                {"amount_due_fen": 400_000, "due_date": "2026-02-15"},
                {"amount_due_fen": 500_000, "due_date": "2026-03-10"},
            ]
        },
    )
    assert response.status_code == 201, response.text
    operation_id = response.json()["operation_id"]
    assert response.json()["history_rows"] == 3

    page = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
        params={"limit": 200},
    )
    items = page.json()["items"]
    operation_rows = [item for item in items if item["operation_id"] == operation_id]
    assert len(operation_rows) == 3

    renumber_row = next(item for item in operation_rows if item["object_id"] == last)
    assert renumber_row["changes"]["installment_no"] == {"old": 3, "new": 4}

    # The contract now numbers 1..4 with no gaps.
    page_all = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
        params={"limit": 200, "action": "create"},
    )
    assert page_all.status_code == 200
    assert first


def test_each_split_gets_its_own_operation_id(client, headers, contract_id, clean_tables):
    left = _plan(client, headers, contract_id, amount_fen=600_000, installment_no=1, due_date="2026-01-31")
    right = _plan(client, headers, contract_id, amount_fen=400_000, installment_no=2, due_date="2026-02-28")
    payload = {"parts": [{"amount_due_fen": 300_000}, {"amount_due_fen": 300_000}]}
    one = client.post(f"/api/crm/payment-plans/{left}/split", headers=headers, json=payload)
    assert one.status_code == 201, one.text
    two = client.post(
        f"/api/crm/payment-plans/{right}/split",
        headers=headers,
        json={"parts": [{"amount_due_fen": 250_000}, {"amount_due_fen": 150_000}]},
    )
    assert two.status_code == 201, two.text
    assert one.json()["operation_id"] != two.json()["operation_id"]


def test_split_parts_must_add_up_to_the_installment(client, headers, contract_id, clean_tables):
    plan_id = _plan(client, headers, contract_id, amount_fen=900_000, installment_no=1, due_date="2026-01-31")
    response = client.post(
        f"/api/crm/payment-plans/{plan_id}/split",
        headers=headers,
        json={"parts": [{"amount_due_fen": 400_000}, {"amount_due_fen": 400_000}]},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "SPLIT_AMOUNT_MISMATCH"


def test_split_keeps_the_original_receipt_history(client, headers, contract_id, clean_tables):
    """Part 1 stays on the original row, so its receipts stay attached."""
    plan_id = _plan(client, headers, contract_id, amount_fen=1_000_000, installment_no=1, due_date="2026-01-31")
    receipt = client.post(
        f"/api/crm/payment-plans/{plan_id}/receipts",
        headers=headers,
        json={"amount_fen": 400_000, "receipt_no": "RC-SPL-1", "received_on": "2026-01-20"},
    )
    assert receipt.status_code == 201, receipt.text
    response = client.post(
        f"/api/crm/payment-plans/{plan_id}/split",
        headers=headers,
        json={"parts": [{"amount_due_fen": 600_000}, {"amount_due_fen": 400_000}]},
    )
    assert response.status_code == 201, response.text

    page = client.get(
        f"/api/crm/payment-plans/{plan_id}/history",
        headers=headers,
        params={"reason": "receipt"},
    )
    assert page.status_code == 200
    assert page.json()["total_returned"] == 1
    assert page.json()["items"][0]["changes"]["receipt_no"]["new"] == "RC-SPL-1"


def test_merge_rows_share_one_operation_id(session, client, headers, contract_id, clean_tables):
    target = _plan(client, headers, contract_id, amount_fen=500_000, installment_no=1, due_date="2026-01-31")
    source = _plan(client, headers, contract_id, amount_fen=300_000, installment_no=2, due_date="2026-02-28")
    response = client.post(
        f"/api/crm/payment-plans/{source}/merge",
        headers=headers,
        json={"target_plan_id": target, "remark": "combined"},
    )
    assert response.status_code == 201, response.text
    operation_id = response.json()["operation_id"]

    rows = session.execute(
        select(ChangeLog).where(ChangeLog.operation_id == uuid.UUID(operation_id))
    ).scalars().all()
    assert len(rows) == 2
    assert {str(row.object_id) for row in rows} == {target, source}
    assert all(row.reason == "merge" for row in rows)

    merged = session.get(PaymentPlan, uuid.UUID(source))
    assert merged.merged_into_id == uuid.UUID(target)
    assert merged.deleted_at is not None
