from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from .db import get_session
from .errors import ForbiddenError, UnauthenticatedError

PERM_PAYMENT_READ = "crm.payment.read"
PERM_PAYMENT_WRITE = "crm.payment.write"


@dataclass(frozen=True)
class Actor:
    """Resolved caller identity, the shape the shared IAM ticket hands over."""

    actor_id: str
    actor_name: str | None
    org_id: uuid.UUID
    site_id: uuid.UUID | None
    permissions: frozenset[str] = field(default_factory=frozenset)

    def as_record_actor(self) -> dict[str, object]:
        return {
            "actor_id": self.actor_id,
            "actor_name": self.actor_name,
            "org_id": self.org_id,
            "site_id": self.site_id,
        }


def _parse_uuid(value: str, *, label: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, AttributeError) as exc:
        raise UnauthenticatedError(f"{label} header is not a UUID", code="IDENTITY_INVALID") from exc


def get_actor(
    x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
    x_actor_name: str | None = Header(default=None, alias="X-Actor-Name"),
    x_org_id: str | None = Header(default=None, alias="X-Org-Id"),
    x_site_id: str | None = Header(default=None, alias="X-Site-Id"),
    x_permissions: str | None = Header(default=None, alias="X-Permissions"),
) -> Actor:
    """IAM stub.

    The identity ticket (S2-IAM) is not merged yet, so the caller's identity and
    granted permission codes arrive as headers. Swapping in the real ticket
    means replacing this function's body - every route keeps using `Actor`.
    """
    if not x_actor_id or not x_org_id:
        raise UnauthenticatedError("missing X-Actor-Id / X-Org-Id", code="UNAUTHENTICATED")
    perms = frozenset(
        part.strip() for part in (x_permissions or "").split(",") if part.strip()
    )
    return Actor(
        actor_id=x_actor_id.strip(),
        actor_name=(x_actor_name or None),
        org_id=_parse_uuid(x_org_id, label="X-Org-Id"),
        site_id=_parse_uuid(x_site_id, label="X-Site-Id") if x_site_id else None,
        permissions=perms,
    )


def require_permission(code: str):
    """Dependency factory: 401 when anonymous, 403 when the code is missing."""

    def _checker(actor: Actor = Depends(get_actor)) -> Actor:
        if code not in actor.permissions:
            raise ForbiddenError(f"missing permission {code}", code="PERMISSION_DENIED")
        return actor

    return _checker


require_read = require_permission(PERM_PAYMENT_READ)
require_write = require_permission(PERM_PAYMENT_WRITE)
