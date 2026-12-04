"""AC3: contract history keeps the rows of merged installments."""
from __future__ import annotations

from app.history import encode_cursor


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

def test_contract_history_includes_merged_installments(session, client, headers, contract_id, clean_tables):
    keeper = _plan(client, headers, contract_id, amount_fen=800_000, installment_no=1, due_date="2026-01-31")
    absorbed = _plan(client, headers, contract_id, amount_fen=200_000, installment_no=2, due_date="2026-02-28")

    merged = client.post(
        f"/api/crm/payment-plans/{absorbed}/merge",
        headers=headers,
        json={"target_plan_id": keeper, "remark": "absorbed into installment 1"},
    )
    assert merged.status_code == 201, merged.text
    operation_id = merged.json()["operation_id"]

    page = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
        params={"limit": 200},
    )
    assert page.status_code == 200, page.text
    body = page.json()
    items = body["items"]

    object_ids = {item["object_id"] for item in items}
    assert absorbed in object_ids, "merged installment must still show in contract history"
    assert keeper in object_ids
    assert body["installment_count"] == 2

    absorbed_rows = [item for item in items if item["object_id"] == absorbed]
    assert absorbed_rows
    merge_row = next(item for item in absorbed_rows if item["operation_id"] == operation_id)
    assert merge_row["changes"]["merged_into_id"]["new"] == keeper

    # Newest first.
    seqs = [item["seq"] for item in items]
    assert seqs == sorted(seqs, reverse=True)


def test_contract_history_orders_by_time_descending_and_pages_by_cursor(client, headers, contract_id, clean_tables):
    plan_id = _plan(client, headers, contract_id, amount_fen=300_000, installment_no=1, due_date="2026-05-31")
    for index in range(7):
        response = client.post(
            f"/api/crm/payment-plans/{plan_id}/receipts",
            headers=headers,
            json={
                "amount_fen": 10_000,
                "receipt_no": f"RC-PAGE-{index}",
                "received_on": "2026-01-15",
            },
        )
        assert response.status_code == 201, response.text

    first = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
        params={"limit": 3},
    )
    assert first.status_code == 200
    page_one = first.json()
    assert page_one["limit"] == 3
    assert page_one["total_returned"] == 3
    assert page_one["has_more"] is True
    assert page_one["next_cursor"]

    second = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
        params={"limit": 3, "cursor": page_one["next_cursor"]},
    )
    page_two = second.json()
    assert page_two["total_returned"] == 3
    assert {i["id"] for i in page_one["items"]}.isdisjoint({i["id"] for i in page_two["items"]})

    third = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
        params={"limit": 3, "cursor": page_two["next_cursor"]},
    )
    page_three = third.json()
    assert page_three["has_more"] is False
    assert page_three["next_cursor"] is None

    everything = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
        params={"limit": 200},
    ).json()["items"]
    assert len(everything) == 8
    assert [i["seq"] for i in everything] == sorted((i["seq"] for i in everything), reverse=True)


def test_contract_history_filters_by_action_and_reason(client, headers, contract_id, clean_tables):
    plan_id = _plan(client, headers, contract_id, amount_fen=900_000, installment_no=1, due_date="2026-05-31")
    client.post(
        f"/api/crm/payment-plans/{plan_id}/receipts",
        headers=headers,
        json={"amount_fen": 100_000, "receipt_no": "RC-F-1", "received_on": "2026-01-01"},
    )
    client.post(
        f"/api/crm/payment-plans/{plan_id}/write-off",
        headers=headers,
        json={"reason_text": "counterparty dissolved, board approved waiver"},
    )

    receipts = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
        params={"reason": "receipt"},
    ).json()
    assert receipts["total_returned"] == 1
    assert receipts["items"][0]["reason"] == "receipt"

    write_off_rows = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
        params={"reason": "write_off"},
    ).json()
    assert write_off_rows["total_returned"] == 1
    assert write_off_rows["items"][0]["changes"]["write_off_reason"]["new"] == "counterparty dissolved, board approved waiver"

    creates = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
        params={"action": "create"},
    ).json()
    assert creates["total_returned"] == 1
    assert creates["items"][0]["action"] == "create"


def test_contract_history_limit_is_capped_at_200(client, headers, contract_id, clean_tables):
    _plan(client, headers, contract_id, amount_fen=100_000, installment_no=1, due_date="2026-05-31")
    response = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
        params={"limit": 5000},
    )
    assert response.status_code == 200
    assert response.json()["limit"] == 200


def test_contract_history_default_limit_is_fifty(client, headers, contract_id, clean_tables):
    _plan(client, headers, contract_id, amount_fen=100_000, installment_no=1, due_date="2026-05-31")
    response = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["limit"] == 50


def test_bad_cursor_is_rejected(client, headers, contract_id, clean_tables):
    _plan(client, headers, contract_id, amount_fen=100_000, installment_no=1, due_date="2026-05-31")
    response = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=headers,
        params={"cursor": "not-a-cursor"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CURSOR_INVALID"


def test_cursor_round_trip():
    assert encode_cursor(42) != "42"
