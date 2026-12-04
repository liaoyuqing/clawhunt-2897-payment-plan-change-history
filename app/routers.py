from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from . import services
from .db import get_session
from .deps import Actor, require_read, require_write
from .history import contract_history, plan_history
from .schemas import (
    ContractHistoryPage,
    HistoryPage,
    PlanCreate,
    InvoiceAction,
    MergeRequest,
    PlanHistoryPage,
    PlanUpdateRequest,
    ReceiptCreate,
    SplitRequest,
    WriteOffCreate,
)
from .tracking import diff, register_tracking
from .config import get_settings

router = APIRouter(prefix="/api/crm", tags=["crm-payment-plan"])


@router.get("/payment-plans/tracking-config")
def tracking_config(actor: Actor = Depends(require_read)) -> dict:
    """The registration block this module publishes to the change history."""
    return register_tracking(get_settings().object_type)


@router.post("/payment-plans", status_code=201)
def create_payment_plan(
    payload: PlanCreate,
    session: Session = Depends(get_session),
    actor: Actor = Depends(require_write),
) -> dict:
    plan = services.create_plan(
        session,
        actor.as_record_actor(),
        contract_id=payload.contract_id,
        installment_no=payload.installment_no,
        amount_due_fen=payload.amount_due_fen,
        due_date=payload.due_date,
        remark=payload.remark,
    )
    session.commit()
    return {"id": str(plan.id), "contract_id": str(plan.contract_id), "installment_no": plan.installment_no}


@router.post("/payment-plans/{plan_id}/receipts", status_code=201)
def add_receipt(
    plan_id: uuid.UUID,
    payload: ReceiptCreate,
    session: Session = Depends(get_session),
    actor: Actor = Depends(require_write),
) -> dict:
    receipt, entry = services.register_receipt(
        session,
        actor.as_record_actor(),
        plan_id,
        amount_fen=payload.amount_fen,
        receipt_no=payload.receipt_no,
        received_on=payload.received_on,
        channel=payload.channel,
        remark=payload.remark,
    )
    session.commit()
    return {
        "receipt_id": str(receipt.id),
        "plan_id": str(plan_id),
        "amount_fen": receipt.amount_fen,
        "change_log_id": str(entry.id),
        "reason": entry.reason,
    }


@router.post("/payment-plans/{plan_id}/write-off", status_code=201)
def write_off_plan(
    plan_id: uuid.UUID,
    payload: WriteOffCreate,
    session: Session = Depends(get_session),
    actor: Actor = Depends(require_write),
) -> dict:
    entry = services.write_off(
        session,
        actor.as_record_actor(),
        plan_id,
        reason_text=payload.reason_text,
        amount_fen=payload.amount_fen,
    )
    session.commit()
    return {"change_log_id": str(entry.id), "reason": entry.reason, "changes": diff(entry.before, entry.after)}


@router.post("/payment-plans/{plan_id}/invoice", status_code=201)
def invoice_action(
    plan_id: uuid.UUID,
    payload: InvoiceAction,
    phase: str = Query(default="apply", pattern="^(apply|issue|reverse)$"),
    session: Session = Depends(get_session),
    actor: Actor = Depends(require_write),
) -> dict:
    """phase=apply -> invoice_apply, issue -> invoice_issue, reverse -> invoice_red_reverse."""
    if phase == "apply":
        entry = services.apply_invoice(session, actor.as_record_actor(), plan_id, invoice_no=payload.invoice_no)
    elif phase == "issue":
        entry = services.issue_invoice(
            session, actor.as_record_actor(), plan_id,
            invoice_no=payload.invoice_no or "",
            invoice_date=payload.invoice_date or date.today(),
        )
    else:
        entry = services.reverse_invoice(session, actor.as_record_actor(), plan_id, invoice_no=payload.invoice_no)
    session.commit()
    return {"change_log_id": str(entry.id), "reason": entry.reason, "invoice_status": entry.after.get("invoice_status") if entry.after else None}


@router.post("/payment-plans/{plan_id}/split", status_code=201)
def split_payment_plan(
    plan_id: uuid.UUID,
    payload: SplitRequest,
    session: Session = Depends(get_session),
    actor: Actor = Depends(require_write),
) -> dict:
    operation_id, created, entries = services.split_plan(
        session,
        actor.as_record_actor(),
        plan_id,
        parts=[part.model_dump() for part in payload.parts],
        remark=payload.remark,
    )
    session.commit()
    return {
        "operation_id": str(operation_id),
        "plan_ids": [str(plan.id) for plan in created],
        "history_rows": len(entries),
    }


@router.post("/payment-plans/{plan_id}/merge", status_code=201)
def merge_payment_plan(
    plan_id: uuid.UUID,
    payload: MergeRequest,
    session: Session = Depends(get_session),
    actor: Actor = Depends(require_write),
) -> dict:
    operation_id, entries = services.merge_plan(
        session,
        actor.as_record_actor(),
        plan_id,
        target_plan_id=payload.target_plan_id,
        remark=payload.remark,
    )
    session.commit()
    return {"operation_id": str(operation_id), "history_rows": len(entries)}


@router.patch("/payment-plans/{plan_id}")
def update_payment_plan(
    plan_id: uuid.UUID,
    payload: PlanUpdateRequest,
    session: Session = Depends(get_session),
    actor: Actor = Depends(require_write),
) -> dict:
    entry = services.update_plan(
        session,
        actor.as_record_actor(),
        plan_id,
        # exclude_unset lets a caller clear a nullable field explicitly (submit null)
        # while an omitted key stays untouched.
        values=payload.model_dump(exclude_unset=True),
        reason=payload.reason,
    )
    session.commit()
    return {"changed": entry is not None, "change_log_id": str(entry.id) if entry else None}


@router.get("/contracts/{contract_id}/payment-plans/history", response_model=ContractHistoryPage)
def contract_history_endpoint(
    contract_id: uuid.UUID,
    limit: int | None = Query(default=None, description="default 50, max 200"),
    cursor: str | None = Query(default=None),
    action: str | None = Query(default=None),
    reason: str | None = Query(default=None),
    session: Session = Depends(get_session),
    actor: Actor = Depends(require_read),
) -> dict:
    """Contract-level trail across every installment, merged rows included."""
    return contract_history(
        session, actor.org_id, contract_id,
        limit=limit, cursor=cursor, action=action, reason=reason,
    )


@router.get("/payment-plans/{plan_id}/history", response_model=PlanHistoryPage)
def plan_history_endpoint(
    plan_id: uuid.UUID,
    limit: int | None = Query(default=None),
    cursor: str | None = Query(default=None),
    action: str | None = Query(default=None),
    reason: str | None = Query(default=None),
    session: Session = Depends(get_session),
    actor: Actor = Depends(require_read),
) -> dict:
    return plan_history(
        session, actor.org_id, plan_id,
        limit=limit, cursor=cursor, action=action, reason=reason,
    )