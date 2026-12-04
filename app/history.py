from __future__ import annotations

import base64
import binascii
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .errors import NotFoundError, ValidationError
from .models import ChangeLog, PaymentPlan
from .tracking import diff


def encode_cursor(seq: int) -> str:
    raw = f"v1:{seq}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> int:
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise ValidationError("cursor is not a valid history cursor", code="CURSOR_INVALID") from exc
    prefix, _, value = raw.partition(":")
    if prefix != "v1" or not value.isdigit():
        raise ValidationError("cursor is not a valid history cursor", code="CURSOR_INVALID")
    return int(value)


def resolve_limit(limit: int | None) -> int:
    settings = get_settings()
    if limit is None:
        return settings.history_default_limit
    if limit < 1:
        raise ValidationError("limit must be >= 1", code="LIMIT_INVALID")
    return min(limit, settings.history_max_limit)


def _plan_meta(session: Session, plan_ids: list[uuid.UUID]) -> dict[uuid.UUID, PaymentPlan]:
    """Include soft-deleted and merged rows: the contract history must show them."""
    if not plan_ids:
        return {}
    rows = session.execute(select(PaymentPlan).where(PaymentPlan.id.in_(plan_ids))).scalars().all()
    return {row.id: row for row in rows}


def _serialize(entry: ChangeLog, plan: PaymentPlan | None) -> dict[str, Any]:
    changes = diff(entry.before, entry.after)
    return {
        "id": str(entry.id),
        "seq": entry.seq,
        "object_type": entry.object_type,
        "object_id": str(entry.object_id),
        "contract_id": str(plan.contract_id) if plan is not None else None,
        "installment_no": plan.installment_no if plan is not None else None,
        "action": entry.action,
        "reason": entry.reason,
        "operation_id": str(entry.operation_id) if entry.operation_id else None,
        "actor": {"actor_id": entry.actor_id, "actor_name": entry.actor_name},
        "changes": changes,
        "before": entry.before,
        "after": entry.after,
        "created_at": entry.created_at.isoformat(),
    }


def _query(
    session: Session,
    org_id: uuid.UUID,
    plan_ids: list[uuid.UUID],
    *,
    action: str | None,
    reason: str | None,
    limit: int,
    cursor: str | None,
) -> tuple[list[ChangeLog], str | None, bool, dict[uuid.UUID, PaymentPlan]]:
    settings = get_settings()
    stmt = select(ChangeLog).where(
        ChangeLog.org_id == org_id,
        ChangeLog.object_type == settings.object_type,
        ChangeLog.object_id.in_(plan_ids),
    )
    if action:
        stmt = stmt.where(ChangeLog.action == action)
    if reason:
        stmt = stmt.where(ChangeLog.reason == reason)
    if cursor:
        stmt = stmt.where(ChangeLog.seq < decode_cursor(cursor))
    # Time descending across every installment of the contract.
    stmt = stmt.order_by(ChangeLog.seq.desc()).limit(limit + 1)
    rows = list(session.execute(stmt).scalars().all())
    has_more = len(rows) > limit
    page = rows[:limit]
    next_cursor = encode_cursor(page[-1].seq) if has_more and page else None
    plans = _plan_meta(session, sorted({row.object_id for row in page}))
    return page, next_cursor, has_more, plans


def contract_history(
    session: Session,
    org_id: uuid.UUID,
    contract_id: uuid.UUID,
    *,
    limit: int | None = None,
    cursor: str | None = None,
    action: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """History over every installment of a contract, merged rows included.

    Merged installments are soft-deleted but never filtered out here - that is
    exactly what makes the contract-level trail auditable, and acceptance
    criterion 3 checks it.
    """
    settings = get_settings()
    resolved = resolve_limit(limit)
    plan_ids = list(
        session.execute(
            select(PaymentPlan.id).where(
                PaymentPlan.contract_id == contract_id,
                PaymentPlan.org_id == org_id,
            )
        ).scalars().all()
    )
    if not plan_ids:
        # Tenant scoping: a contract is only visible through its installments, and
        # those carry org_id. Another org's contract therefore answers 404, not 200.
        raise NotFoundError("no installment under this contract", code="CONTRACT_NOT_FOUND")
    page, next_cursor, has_more, plans = _query(
        session, org_id, plan_ids,
        action=action, reason=reason, limit=resolved, cursor=cursor,
    )
    items = [_serialize(row, plans.get(row.object_id)) for row in page]
    return {
        "items": items,
        "next_cursor": next_cursor,
        "has_more": has_more,
        "limit": resolved,
        "total_returned": len(items),
        "contract_id": str(contract_id),
        "installment_count": len(plan_ids),
        "object_type": settings.object_type,
    }


def plan_history(
    session: Session,
    org_id: uuid.UUID,
    plan_id: uuid.UUID,
    *,
    limit: int | None = None,
    cursor: str | None = None,
    action: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """History of a single installment; a merged/soft-deleted row still answers."""
    settings = get_settings()
    resolved = resolve_limit(limit)
    plan = session.execute(
        select(PaymentPlan).where(PaymentPlan.id == plan_id, PaymentPlan.org_id == org_id)
    ).scalar_one_or_none()
    if plan is None:
        raise NotFoundError("payment plan not found", code="PLAN_NOT_FOUND")
    page, next_cursor, has_more, plans = _query(
        session, org_id, [plan_id],
        action=action, reason=reason, limit=resolved, cursor=cursor,
    )
    items = [_serialize(row, plans.get(row.object_id)) for row in page]
    return {
        "items": items,
        "next_cursor": next_cursor,
        "has_more": has_more,
        "limit": resolved,
        "total_returned": len(items),
        "plan_id": str(plan.id),
        "contract_id": str(plan.contract_id),
        "installment_no": plan.installment_no,
        "object_type": settings.object_type,
    }