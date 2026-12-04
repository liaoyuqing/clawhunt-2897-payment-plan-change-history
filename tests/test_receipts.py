"""AC1: two receipts on one installment leave two reason=receipt rows."""
from __future__ import annotations

from sqlalchemy import select

from app.models import ChangeLog, PaymentReceipt


def _create_plan(client, headers, contract_id, *, amount_fen=1_200_000, installment_no=1):
    response = client.post(
        "/api/crm/payment-plans",
        headers=headers,
        json={
            "contract_id": contract_id,
            "installment_no": installment_no,
            "amount_due_fen": amount_fen,
            "due_date": "2026-03-31",
            "remark": "first installment",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]

def test_two_receipts_write_two_receipt_rows_with_matching_amounts(
    client, headers, contract_id, clean_tables
):
    plan_id = _create_plan(client, headers, contract_id)

    first = client.post(
        f"/api/crm/payment-plans/{plan_id}/receipts",
        headers=headers,
        json={
            "amount_fen": 500_000,
            "receipt_no": "RC-2026-0001",
            "received_on": "2026-01-15",
            "channel": "bank_transfer",
        },
    )
    assert first.status_code == 201, first.text
    second = client.post(
        f"/api/crm/payment-plans/{plan_id}/receipts",
        headers=headers,
        json={
            "amount_fen": 300_000,
            "receipt_no": "RC-2026-0002",
            "received_on": "2026-02-10",
            "channel": "acceptance_bill",
        },
    )
    assert second.status_code == 201, second.text

    page = client.get(
        f"/api/crm/payment-plans/{plan_id}/history",
        headers=headers,
        params={"reason": "receipt"},
    )
    assert page.status_code == 200, page.text
    items = page.json()["items"]
    assert len(items) == 2, "two receipts must leave two receipt rows"
    assert all(item["action"] == "event" for item in items)
    assert all(item["reason"] == "receipt" for item in items)

    amounts = [item["changes"]["amount_received_fen"] for item in items]
    assert [row["new"] for row in amounts] == [800_000, 500_000]
    assert [row["old"] for row in amounts] == [500_000, 0]

    receipt_ids = [item["changes"]["receipt_id"]["new"] for item in items]
    assert len(set(receipt_ids)) == 2


def test_receipt_amounts_match_receipt_lines(session, client, headers, contract_id, clean_tables):
    """Every reason=receipt row reports the amount of the receipt it carries."""
    plan_id = _create_plan(client, headers, contract_id)
    for amount, number, day in ((450_000, "RC-A-1", "2026-01-05"), (550_000, "RC-A-2", "2026-02-05")):
        response = client.post(
            f"/api/crm/payment-plans/{plan_id}/receipts",
            headers=headers,
            json={
                "amount_fen": amount,
                "receipt_no": number,
                "received_on": day,
            },
        )
        assert response.status_code == 201, response.text

    receipts = {
        str(row.id): row.amount_fen
        for row in session.execute(select(PaymentReceipt)).scalars().all()
    }
    entries = session.execute(
        select(ChangeLog).where(ChangeLog.reason == "receipt").order_by(ChangeLog.seq.asc())
    ).scalars().all()
    assert len(entries) == 2
    for entry in entries:
        receipt_id = entry.after["receipt_id"]
        delta = entry.after["amount_received_fen"] - entry.before["amount_received_fen"]
        assert delta == receipts[receipt_id]
        assert entry.after["receipt_amount_fen"] == receipts[receipt_id]


def test_receipt_rejects_duplicate_receipt_no(client, headers, contract_id, clean_tables):
    plan_id = _create_plan(client, headers, contract_id)
    payload = {
        "amount_fen": 100_000,
        "receipt_no": "RC-DUP-1",
        "received_on": "2026-01-01",
    }
    first = client.post(f"/api/crm/payment-plans/{plan_id}/receipts", headers=headers, json=payload)
    assert first.status_code == 201
    again = client.post(f"/api/crm/payment-plans/{plan_id}/receipts", headers=headers, json=payload)
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "RECEIPT_DUPLICATE"


def test_receipt_amount_must_be_positive(client, headers, contract_id, clean_tables):
    plan_id = _create_plan(client, headers, contract_id)
    response = client.post(
        f"/api/crm/payment-plans/{plan_id}/receipts",
        headers=headers,
        json={"amount_fen": 0, "receipt_no": "RC-ZERO", "received_on": "2026-01-01"},
    )
    assert response.status_code == 422
