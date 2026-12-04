"""Write-off, invoicing and permission behaviour."""
from __future__ import annotations


def _plan(client, headers, contract_id, amount_fen=1_000_000):
    response = client.post(
        "/api/crm/payment-plans",
        headers=headers,
        json={
            "contract_id": contract_id,
            "installment_no": 1,
            "amount_due_fen": amount_fen,
            "due_date": "2026-07-31",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_write_off_keeps_the_operator_reason(client, headers, contract_id, clean_tables):
    plan_id = _plan(client, headers, contract_id)
    response = client.post(
        f"/api/crm/payment-plans/{plan_id}/write-off",
        headers=headers,
        json={"reason_text": "client ceased operations; waiver approved 2026-03-01"},
    )
    assert response.status_code == 201, response.text
    assert response.json()["reason"] == "write_off"
    assert response.json()["changes"]["write_off_reason"] == {
        "old": None,
        "new": "client ceased operations; waiver approved 2026-03-01",
    }
    assert response.json()["changes"]["status"] == {"old": "pending", "new": "written_off"}


def test_write_off_without_reason_is_rejected(client, headers, contract_id, clean_tables):
    plan_id = _plan(client, headers, contract_id)
    response = client.post(
        f"/api/crm/payment-plans/{plan_id}/write-off",
        headers=headers,
        json={"reason_text": "   "},
    )
    assert response.status_code == 422


def test_invoice_phases_write_their_own_reasons(client, headers, contract_id, clean_tables):
    plan_id = _plan(client, headers, contract_id)
    apply_row = client.post(
        f"/api/crm/payment-plans/{plan_id}/invoice",
        headers=headers,
        params={"phase": "apply"},
        json={"invoice_no": "INV-2026-0007"},
    )
    assert apply_row.status_code == 201, apply_row.text
    assert apply_row.json()["reason"] == "invoice_apply"

    issue_row = client.post(
        f"/api/crm/payment-plans/{plan_id}/invoice",
        headers=headers,
        params={"phase": "issue"},
        json={"invoice_no": "INV-2026-0007", "invoice_date": "2026-08-05"},
    )
    assert issue_row.status_code == 201, issue_row.text
    assert issue_row.json()["reason"] == "invoice_issue"
    assert issue_row.json()["invoice_status"] == "issued"

    reverse_row = client.post(
        f"/api/crm/payment-plans/{plan_id}/invoice",
        headers=headers,
        params={"phase": "reverse"},
        json={"invoice_no": "INV-2026-0007"},
    )
    assert reverse_row.status_code == 201, reverse_row.text
    assert reverse_row.json()["reason"] == "invoice_red_reverse"

    reasons = client.get(
        f"/api/crm/payment-plans/{plan_id}/history",
        headers=headers,
        params={"limit": 200},
    ).json()["items"]
    seen = [row["reason"] for row in reasons if row["reason"] and row["reason"].startswith("invoice")]
    assert set(seen) == {"invoice_apply", "invoice_issue", "invoice_red_reverse"}


def test_history_requires_read_permission(client, org_id, contract_id, clean_tables):
    no_perms = {
        "X-Actor-Id": "u-2026199",
        "X-Org-Id": org_id,
        "X-Permissions": "",
    }
    response = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=no_perms,
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "PERMISSION_DENIED"


def test_history_without_identity_is_401(client, contract_id, clean_tables):
    response = client.get(f"/api/crm/contracts/{contract_id}/payment-plans/history")
    assert response.status_code == 401


def test_read_only_caller_cannot_register_receipt(client, read_headers, headers, contract_id, clean_tables):
    plan_id = _plan(client, headers, contract_id)
    response = client.post(
        f"/api/crm/payment-plans/{plan_id}/receipts",
        headers=read_headers,
        json={"amount_fen": 10_000, "receipt_no": "RC-RO-1", "received_on": "2026-01-01"},
    )
    assert response.status_code == 403
    assert client.get(
        f"/api/crm/payment-plans/{plan_id}/history",
        headers=read_headers,
    ).status_code == 200


def test_history_is_scoped_to_the_callers_org(client, headers, contract_id, clean_tables):
    import uuid
    plan_id = _plan(client, headers, contract_id)
    other_org = {
        "X-Actor-Id": "u-2026300",
        "X-Org-Id": str(uuid.uuid4()),
        "X-Permissions": "crm.payment.read,crm.payment.write",
    }
    listed = client.get(
        f"/api/crm/contracts/{contract_id}/payment-plans/history",
        headers=other_org,
    )
    assert listed.status_code == 404
    detail = client.get(f"/api/crm/payment-plans/{plan_id}/history", headers=other_org)
    assert detail.status_code == 404


def test_tracking_config_lists_the_registered_fields(client, headers):
    response = client.get("/api/crm/payment-plans/tracking-config", headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["object_type"] == "crm_payment_plan"
    assert body["money_unit"] == "fen"
    assert body["tracked_fields"] == [
        "installment_no",
        "due_date",
        "amount_due_fen",
        "amount_received_fen",
        "status",
        "invoice_status",
        "invoice_no",
        "invoice_date",
        "remark",
        "merged_into_id",
    ]


def test_partial_update_records_only_changed_fields(client, headers, contract_id, clean_tables):
    plan_id = _plan(client, headers, contract_id)
    response = client.patch(
        f"/api/crm/payment-plans/{plan_id}",
        headers=headers,
        json={"remark": "revised schedule agreed by both sides"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["changed"] is True

    unchanged = client.patch(
        f"/api/crm/payment-plans/{plan_id}",
        headers=headers,
        json={"remark": "revised schedule agreed by both sides"},
    )
    assert unchanged.json()["changed"] is False

    rows = client.get(
        f"/api/crm/payment-plans/{plan_id}/history",
        headers=headers,
        params={"action": "update"},
    ).json()["items"]
    assert len(rows) == 1
    assert list(rows[0]["changes"].keys()) == ["remark"]

def test_partial_update_can_clear_a_nullable_field(client, headers, contract_id, clean_tables):
    plan_id = _plan(client, headers, contract_id)
    first = client.patch(
        f"/api/crm/payment-plans/{plan_id}",
        headers=headers,
        json={"remark": "kept for now"},
    )
    assert first.json()["changed"] is True
    cleared = client.patch(
        f"/api/crm/payment-plans/{plan_id}",
        headers=headers,
        json={"remark": None},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["changed"] is True
    rows = client.get(
        f"/api/crm/payment-plans/{plan_id}/history",
        headers=headers,
        params={"action": "update"},
    ).json()["items"]
    assert len(rows) == 2
    cleared_row = max(rows, key=lambda row: row["seq"])  # the second update
    assert cleared_row["changes"]["remark"] == {"old": "kept for now", "new": None}