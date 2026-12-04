from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

TRACKED_FIELDS: tuple[str, ...] = (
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
)

TRACKED_FIELD_TYPES: dict[str, str] = {
    "installment_no": "integer",
    "due_date": "date",
    "amount_due_fen": "integer_fen",
    "amount_received_fen": "integer_fen",
    "status": "enum",
    "invoice_status": "enum",
    "invoice_no": "string",
    "invoice_date": "date",
    "remark": "text",
    "merged_into_id": "uuid",
}


def register_tracking(object_type: str, fields: tuple[str, ...] = TRACKED_FIELDS) -> dict[str, Any]:
    """Registration block published by the payment-plan module.

    The shared change-history ticket keeps one registry entry per object type;
    this module owns the entry for payment plans.
    """
    return {
        "object_type": object_type,
        "tracked_fields": list(fields),
        "field_types": {f: TRACKED_FIELD_TYPES[f] for f in fields},
        "money_unit": "fen",
    }


def to_jsonable(value: Any) -> Any:
    """Convert the ORM value into a stable JSON-safe representation."""
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def snapshot(plan: Any, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    data = {field: to_jsonable(getattr(plan, field)) for field in TRACKED_FIELDS}
    if extra:
        data.update({key: to_jsonable(val) for key, val in extra.items()})
    return data


def diff(before: dict[str, Any] | None, after: dict[str, Any] | None) -> dict[str, Any]:
    """Field-level {old, new} map over the union of both snapshots.

    Keys present on one side only surface with `old`/`new` set to null, which is
    how context keys (receipt_id, operation, ...) travel with the record.
    """
    before = before or {}
    after = after or {}
    changes: dict[str, Any] = {}
    for key in list(before.keys()) + [k for k in after if k not in before]:
        old = before.get(key)
        new = after.get(key)
        if old != new:
            changes[key] = {"old": old, "new": new}
    return changes
