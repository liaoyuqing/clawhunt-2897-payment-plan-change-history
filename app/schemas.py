from __future__ import annotations

import uuid
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class PlanCreate(BaseModel):
    """New installment. contract_id is the CRM contract the plan belongs to."""

    contract_id: uuid.UUID
    installment_no: int = Field(default=1, ge=1)
    amount_due_fen: int = Field(ge=0)
    due_date: date | None = None
    remark: str | None = Field(default=None, max_length=500)


class ReceiptCreate(BaseModel):
    amount_fen: int = Field(gt=0, description="Received amount in fen (integer)")
    receipt_no: str = Field(min_length=1, max_length=64)
    received_on: date
    channel: str = Field(default="bank_transfer", max_length=32)
    remark: str | None = Field(default=None, max_length=500)


class WriteOffCreate(BaseModel):
    reason_text: str = Field(min_length=1, max_length=500, description="Operator-entered reason")
    amount_fen: int | None = Field(default=None, gt=0)


class InvoiceAction(BaseModel):
    invoice_no: str | None = Field(default=None, max_length=64)
    invoice_date: date | None = None
    invoice_status: Literal["applied", "issued", "red_reversed"] | None = None


class SplitPart(BaseModel):
    amount_due_fen: int = Field(gt=0)
    due_date: date | None = None


class SplitRequest(BaseModel):
    parts: list[SplitPart] = Field(min_length=2, max_length=10, description="Parts; part 1 stays on the original row")
    remark: str | None = Field(default=None, max_length=500)

    @field_validator("parts")
    @classmethod
    def _check_parts(cls, value: list[SplitPart]) -> list[SplitPart]:
        if len(value) < 2:
            raise ValueError("split needs at least two parts")
        return value


class MergeRequest(BaseModel):
    target_plan_id: uuid.UUID = Field(description="Installment that absorbs the source")
    remark: str | None = Field(default=None, max_length=500)


class PlanUpdateRequest(BaseModel):
    """Partial update over the tracked fields; only supplied keys are applied."""

    due_date: date | None = None
    amount_due_fen: int | None = Field(default=None, ge=0)
    invoice_status: str | None = None
    invoice_no: str | None = None
    invoice_date: date | None = None
    remark: str | None = None
    reason: str | None = Field(default=None, max_length=500)


class HistoryItem(BaseModel):
    id: uuid.UUID
    seq: int
    object_type: str
    object_id: uuid.UUID
    contract_id: uuid.UUID | None = None
    installment_no: int | None = None
    action: str
    reason: str | None = None
    operation_id: uuid.UUID | None = None
    actor: dict[str, Any]
    changes: dict[str, Any]
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    created_at: str


class HistoryPage(BaseModel):
    items: list[HistoryItem]
    next_cursor: str | None
    has_more: bool
    limit: int
    total_returned: int


class ContractHistoryPage(HistoryPage):
    contract_id: uuid.UUID
    installment_count: int
    object_type: str


class PlanHistoryPage(HistoryPage):
    plan_id: uuid.UUID
    contract_id: uuid.UUID
    installment_no: int
    object_type: str