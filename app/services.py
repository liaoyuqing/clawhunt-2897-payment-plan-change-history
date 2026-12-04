from __future__ import annotations

import uuid
from datetime import date, datetime, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from .change_log import record_change
from .config import get_settings
from .errors import ConflictError, NotFoundError, ValidationError
from .models import ChangeLog, PaymentPlan, PaymentReceipt
from .tracking import diff, snapshot, to_jsonable

Recorder = Callable[..., ChangeLog]


def _recorder() -> Recorder:
    """Single seam for swapping the stub for the shared ticket implementation."""
    return record_change


def _object_type() -> str:
    return get_settings().object_type


def _lock_plan(session: Session, plan_id: uuid.UUID, org_id: uuid.UUID) -> PaymentPlan:
    plan = session.execute(
        select(PaymentPlan)
        .where(PaymentPlan.id == plan_id, PaymentPlan.org_id == org_id)
        .with_for_update()
    ).scalar_one_or_none()
    if plan is None:
        raise NotFoundError("payment plan not found", code="PLAN_NOT_FOUND")
    return plan


def _emit(
    session: Session,
    plan: PaymentPlan,
    actor: dict[str, Any],
    *,
    action: str,
    reason: str | None,
    before: dict[str, Any],
    after: dict[str, Any],
    operation_id: uuid.UUID | None = None,
) -> ChangeLog:
    record = _recorder()
    return record(
        session=session,
        object_type=_object_type(),
        object_id=plan.id,
        action=action,
        before=before,
        after=after,
        actor=actor,
        reason=reason,
        operation_id=operation_id,
    )


def _settle_status(plan: PaymentPlan) -> str:
    if plan.status in ("written_off", "merged"):
        return plan.status
    if plan.amount_due_fen > 0 and plan.amount_received_fen >= plan.amount_due_fen:
        return "paid"
    if plan.amount_received_fen > 0:
        return "partial"
    return "pending"


# --------------------------------------------------------------------------- #
# Creation
# --------------------------------------------------------------------------- #

def create_plan(
    session: Session,
    actor: dict[str, Any],
    *,
    contract_id: uuid.UUID,
    installment_no: int,
    amount_due_fen: int,
    due_date: date | None = None,
    remark: str | None = None,
) -> PaymentPlan:
    if amount_due_fen < 0:
        raise ValidationError("amount_due_fen must be >= 0", code="AMOUNT_INVALID")
    plan = PaymentPlan(
        org_id=actor["org_id"],
        site_id=actor.get("site_id"),
        contract_id=contract_id,
        installment_no=installment_no,
        due_date=due_date,
        amount_due_fen=amount_due_fen,
        amount_received_fen=0,
        status="pending",
        invoice_status="none",
        remark=remark,
        created_by=str(actor["actor_id"]),
    )
    session.add(plan)
    session.flush()
    _emit(
        session, plan, actor,
        action="create", reason=None,
        before={}, after=snapshot(plan),
    )
    return plan


# --------------------------------------------------------------------------- #
# Cash receipt (到账登记)
# --------------------------------------------------------------------------- #


def register_receipt(
    session: Session,
    actor: dict[str, Any],
    plan_id: uuid.UUID,
    *,
    amount_fen: int,
    receipt_no: str,
    received_on: date,
    channel: str = "bank_transfer",
    remark: str | None = None,
) -> tuple[PaymentReceipt, ChangeLog]:
    """Register one cash receipt and stream it into the change history.

    One call writes exactly one `action=event, reason=receipt` row whose
    changes carry the amount_received_fen old/new pair plus the receipt id.
    """
    if amount_fen <= 0:
        raise ValidationError("amount_fen must be > 0", code="AMOUNT_INVALID")
    plan = _lock_plan(session, plan_id, actor["org_id"])
    if plan.deleted_at is not None:
        raise ConflictError("payment plan is soft-deleted", code="PLAN_DELETED")
    if plan.merged_into_id is not None:
        raise ConflictError("payment plan was merged into another installment", code="PLAN_MERGED")

    already = session.execute(
        select(PaymentReceipt.id).where(
            PaymentReceipt.org_id == actor["org_id"],
            PaymentReceipt.receipt_no == receipt_no,
        )
    ).first()
    if already is not None:
        raise ConflictError("receipt_no already registered", code="RECEIPT_DUPLICATE")

    before = snapshot(plan)
    receipt = PaymentReceipt(
        org_id=actor["org_id"],
        site_id=actor.get("site_id"),
        plan_id=plan.id,
        contract_id=plan.contract_id,
        receipt_no=receipt_no,
        amount_fen=amount_fen,
        received_on=received_on,
        channel=channel,
        remark=remark,
        created_by=str(actor["actor_id"]),
    )
    session.add(receipt)
    session.flush()

    plan.amount_received_fen = plan.amount_received_fen + amount_fen
    plan.status = _settle_status(plan)
    session.flush()

    after = snapshot(plan, {
        "receipt_id": str(receipt.id),
        "receipt_no": receipt.receipt_no,
        "receipt_amount_fen": receipt.amount_fen,
        "receipt_channel": receipt.channel,
        "receipt_received_on": to_jsonable(receipt.received_on),
    })
    entry = _emit(session, plan, actor, action="event", reason="receipt", before=before, after=after)
    return receipt, entry


# --------------------------------------------------------------------------- #
# Write-off (核销)
# --------------------------------------------------------------------------- #


def write_off(
    session: Session,
    actor: dict[str, Any],
    plan_id: uuid.UUID,
    *,
    reason_text: str,
    amount_fen: int | None = None,
) -> ChangeLog:
    """Write an installment off; the operator-supplied reason is mandatory."""
    if not reason_text or not reason_text.strip():
        raise ValidationError("write-off reason is required", code="REASON_REQUIRED")
    plan = _lock_plan(session, plan_id, actor["org_id"])
    if plan.deleted_at is not None:
        raise ConflictError("payment plan is soft-deleted", code="PLAN_DELETED")
    if plan.merged_into_id is not None:
        raise ConflictError("payment plan was merged into another installment", code="PLAN_MERGED")

    before = snapshot(plan)
    waived = plan.amount_due_fen - plan.amount_received_fen
    plan.status = "written_off"
    session.flush()
    after = snapshot(plan, {
        "write_off_reason": reason_text.strip(),
        "write_off_amount_fen": amount_fen if amount_fen is not None else waived,
    })
    return _emit(session, plan, actor, action="event", reason="write_off", before=before, after=after)


# --------------------------------------------------------------------------- #
# Invoicing (开票 / 开票作废)
# --------------------------------------------------------------------------- #


def _invoice(
    session: Session,
    actor: dict[str, Any],
    plan_id: uuid.UUID,
    *,
    reason: str,
    invoice_status: str,
    invoice_no: str | None,
    invoice_date: date | None,
) -> ChangeLog:
    plan = _lock_plan(session, plan_id, actor["org_id"])
    if plan.deleted_at is not None:
        raise ConflictError("payment plan is soft-deleted", code="PLAN_DELETED")
    before = snapshot(plan)
    plan.invoice_status = invoice_status
    if invoice_no is not None:
        plan.invoice_no = invoice_no
    if invoice_date is not None:
        plan.invoice_date = invoice_date
    session.flush()
    after = snapshot(plan)
    return _emit(session, plan, actor, action="event", reason=reason, before=before, after=after)


def apply_invoice(session: Session, actor: dict[str, Any], plan_id: uuid.UUID, *, invoice_no: str | None = None) -> ChangeLog:
    return _invoice(
        session, actor, plan_id,
        reason="invoice_apply", invoice_status="applied",
        invoice_no=invoice_no, invoice_date=None,
    )


def issue_invoice(
    session: Session,
    actor: dict[str, Any],
    plan_id: uuid.UUID,
    *,
    invoice_no: str,
    invoice_date: date,
) -> ChangeLog:
    if not invoice_no or not invoice_no.strip():
        raise ValidationError("invoice_no is required", code="INVOICE_NO_REQUIRED")
    return _invoice(
        session, actor, plan_id,
        reason="invoice_issue", invoice_status="issued",
        invoice_no=invoice_no.strip(), invoice_date=invoice_date,
    )


def reverse_invoice(
    session: Session,
    actor: dict[str, Any],
    plan_id: uuid.UUID,
    *,
    invoice_no: str | None = None,
) -> ChangeLog:
    return _invoice(
        session, actor, plan_id,
        reason="invoice_red_reverse", invoice_status="red_reversed",
        invoice_no=invoice_no, invoice_date=None,
    )


# --------------------------------------------------------------------------- #
# Renumbering helpers
# --------------------------------------------------------------------------- #


def _active_plans(session: Session, contract_id: uuid.UUID, org_id: uuid.UUID) -> list[PaymentPlan]:
    rows = session.execute(
        select(PaymentPlan)
        .where(
            PaymentPlan.contract_id == contract_id,
            PaymentPlan.org_id == org_id,
            PaymentPlan.deleted_at.is_(None),
            PaymentPlan.merged_into_id.is_(None),
        )
        .order_by(
            PaymentPlan.due_date.asc().nulls_last(),
            PaymentPlan.installment_no.asc(),
            PaymentPlan.created_at.asc(),
        )
        .with_for_update()
    ).scalars().all()
    return list(rows)


def _renumber(
    session: Session,
    actor: dict[str, Any],
    plans: list[PaymentPlan],
    *,
    operation_id: uuid.UUID,
    reason: str,
    snapshots: dict[uuid.UUID, dict[str, Any]],
) -> list[ChangeLog]:
    """Renumber 1..N and record every plan whose installment_no moved.

    `snapshots` holds the pre-operation snapshot per plan so each record shows
    the value before this operation rather than before the renumber step.
    """
    entries: list[ChangeLog] = []
    for index, plan in enumerate(plans, start=1):
        before = snapshots.get(plan.id) or snapshot(plan)
        if plan.installment_no == index:
            continue
        plan.installment_no = index
        session.flush()
        entries.append(
            _emit(
                session, plan, actor,
                action="event", reason=reason,
                before=before, after=snapshot(plan), operation_id=operation_id,
            )
        )
    return entries


# --------------------------------------------------------------------------- #
# Split (拆分)
# --------------------------------------------------------------------------- #


def split_plan(
    session: Session,
    actor: dict[str, Any],
    plan_id: uuid.UUID,
    *,
    parts: list[dict[str, Any]],
    remark: str | None = None,
) -> tuple[uuid.UUID, list[PaymentPlan], list[ChangeLog]]:
    """Split one installment into N parts under a single operation_id.

    Part 1 stays on the original row so its accumulated receipt history stays
    attached; parts 2..N become new rows. Every installment touched by the
    operation - including ones only renumbered - writes one record sharing
    the same operation_id.
    """
    if len(parts) < 2:
        raise ValidationError("split needs at least two parts", code="SPLIT_PARTS_INVALID")
    plan = _lock_plan(session, plan_id, actor["org_id"])
    if plan.deleted_at is not None:
        raise ConflictError("payment plan is soft-deleted", code="PLAN_DELETED")
    if plan.merged_into_id is not None:
        raise ConflictError("payment plan was merged into another installment", code="PLAN_MERGED")

    total = sum(int(p["amount_due_fen"]) for p in parts)
    if total != plan.amount_due_fen:
        raise ValidationError(
            f"split parts must add up to {plan.amount_due_fen} fen, got {total}",
            code="SPLIT_AMOUNT_MISMATCH",
        )
    if any(int(p["amount_due_fen"]) <= 0 for p in parts):
        raise ValidationError("each split part must be > 0 fen", code="AMOUNT_INVALID")

    operation_id = uuid.uuid4()
    contract_id = plan.contract_id
    before_snapshots: dict[uuid.UUID, dict[str, Any]] = {
        existing.id: snapshot(existing)
        for existing in _active_plans(session, contract_id, actor["org_id"])
    }

    plan.amount_due_fen = int(parts[0]["amount_due_fen"])
    if parts[0].get("due_date") is not None:
        plan.due_date = parts[0]["due_date"]
    if remark:
        plan.remark = remark
    plan.status = _settle_status(plan)
    session.flush()
    created = [plan]
    entries: list[ChangeLog] = [
        _emit(
            session, plan, actor,
            action="event", reason="split",
            before=before_snapshots[plan.id],
            after=snapshot(plan, {"split_operation": "split", "split_parts": len(parts)}),
            operation_id=operation_id,
        )
    ]

    for offset, part in enumerate(parts[1:], start=1):
        child = PaymentPlan(
            org_id=actor["org_id"],
            site_id=actor.get("site_id"),
            contract_id=contract_id,
            installment_no=plan.installment_no + offset,
            due_date=part.get("due_date") or plan.due_date,
            amount_due_fen=int(part["amount_due_fen"]),
            amount_received_fen=0,
            status="pending",
            invoice_status="none",
            remark=remark,
            created_by=str(actor["actor_id"]),
        )
        session.add(child)
        session.flush()
        created.append(child)
        entries.append(
            _emit(
                session, child, actor,
                action="create", reason="split",
                before={},
                after=snapshot(child, {"split_operation": "split", "split_from_id": str(plan.id)}),
                operation_id=operation_id,
            )
        )

    entries.extend(
        _renumber(
            session, actor, _active_plans(session, contract_id, actor["org_id"]),
            operation_id=operation_id, reason="split", snapshots=before_snapshots,
        )
    )
    return operation_id, created, entries


# --------------------------------------------------------------------------- #
# Merge (合并)
# --------------------------------------------------------------------------- #


def merge_plan(
    session: Session,
    actor: dict[str, Any],
    source_plan_id: uuid.UUID,
    *,
    target_plan_id: uuid.UUID,
    remark: str | None = None,
) -> tuple[uuid.UUID, list[ChangeLog]]:
    """Absorb one installment into another; the source becomes soft-deleted."""
    if source_plan_id == target_plan_id:
        raise ValidationError("cannot merge a plan into itself", code="MERGE_SELF")
    operation_id = uuid.uuid4()
    source = _lock_plan(session, source_plan_id, actor["org_id"])
    target = _lock_plan(session, target_plan_id, actor["org_id"])
    for plan in (source, target):
        if plan.deleted_at is not None:
            raise ConflictError("payment plan is soft-deleted", code="PLAN_DELETED")
        if plan.merged_into_id is not None:
            raise ConflictError("payment plan was already merged", code="PLAN_MERGED")
    if source.contract_id != target.contract_id:
        raise ValidationError("plans belong to different contracts", code="MERGE_CONTRACT_MISMATCH")

    contract_id = source.contract_id
    before_snapshots = {
        p.id: snapshot(p) for p in _active_plans(session, contract_id, actor["org_id"])
    }
    source_before = before_snapshots[source.id]
    target_before = before_snapshots[target.id]

    target.amount_due_fen += source.amount_due_fen
    target.amount_received_fen += source.amount_received_fen
    if remark:
        target.remark = remark
    target.status = _settle_status(target)
    session.flush()

    source.merged_into_id = target.id
    source.status = "merged"
    source.deleted_at = datetime.now(timezone.utc)
    session.flush()

    entries = [
        _emit(
            session, target, actor,
            action="event", reason="merge",
            before=target_before,
            after=snapshot(target, {"merged_from_id": str(source.id), "merge_operation": "merge"}),
            operation_id=operation_id,
        ),
        _emit(
            session, source, actor,
            action="event", reason="merge",
            before=source_before,
            after=snapshot(source, {"merged_into_id": str(target.id), "merge_operation": "merge"}),
            operation_id=operation_id,
        ),
    ]
    entries.extend(
        _renumber(
            session, actor, _active_plans(session, contract_id, actor["org_id"]),
            operation_id=operation_id, reason="merge", snapshots=before_snapshots,
        )
    )
    return operation_id, entries


# --------------------------------------------------------------------------- #
# Generic field update
# --------------------------------------------------------------------------- #


def update_plan(
    session: Session,
    actor: dict[str, Any],
    plan_id: uuid.UUID,
    *,
    values: dict[str, Any],
    reason: str | None = None,
) -> ChangeLog | None:
    plan = _lock_plan(session, plan_id, actor["org_id"])
    if plan.deleted_at is not None:
        raise ConflictError("payment plan is soft-deleted", code="PLAN_DELETED")
    before = snapshot(plan)
    touched = {k: v for k, v in values.items() if k != "reason"}
    for key, value in touched.items():
        setattr(plan, key, value)
    session.flush()
    after = snapshot(plan)
    if not diff(before, after):
        return None
    return _emit(session, plan, actor, action="update", reason=reason, before=before, after=after)