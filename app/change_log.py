from __future__ import annotations

import uuid
from typing import Any, Protocol

from sqlalchemy.orm import Session

from .models import ChangeLog


class ChangeRecorder(Protocol):
    """Signature owned by the shared change-history ticket."""

    def __call__(
        self,
        session: Session,
        object_type: str,
        object_id: uuid.UUID,
        action: str,
        before: dict[str, Any] | None,
        after: dict[str, Any] | None,
        actor: dict[str, Any],
        reason: str | None = None,
        operation_id: uuid.UUID | None = None,
    ) -> ChangeLog: ...


def record_change(
    session: Session,
    object_type: str,
    object_id: uuid.UUID,
    action: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    actor: dict[str, Any],
    reason: str | None = None,
    operation_id: uuid.UUID | None = None,
) -> ChangeLog:
    """Stub of the shared `record_change`, written to `crm_change_log`.

    The call signature and the physical table match the shared ticket, so the
    stub can be dropped for a direct import with no data migration. When the
    shared module is merged, `app.deps.get_recorder` returns its implementation.
    """
    entry = ChangeLog(
        org_id=actor["org_id"],
        site_id=actor.get("site_id"),
        object_type=object_type,
        object_id=object_id,
        action=action,
        before=before,
        after=after,
        actor_id=str(actor["actor_id"]),
        actor_name=actor.get("actor_name"),
        reason=reason,
        operation_id=operation_id,
    )
    session.add(entry)
    session.flush()
    return entry
