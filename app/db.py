from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


def build_engine(url: str, *, echo: bool = False, search_path: str | None = None) -> Engine:
    """Create an engine; search_path is passed to the driver, not baked into the URL."""
    connect_args: dict[str, object] = {}
    if search_path:
        connect_args["options"] = f"-csearch_path={search_path}"
    if url.startswith("postgresql"):
        connect_args.setdefault("application_name", "crm-payment-history")
    return create_engine(
        url,
        echo=echo,
        pool_pre_ping=True,
        future=True,
        connect_args=connect_args,
    )


def get_engine() -> Engine:
    global _engine, _session_factory
    if _engine is None:
        settings = get_settings()
        if not settings.database_url:
            raise RuntimeError("CRM_DATABASE_URL is required")
        _engine = build_engine(settings.database_url, echo=settings.db_echo)
        _session_factory = sessionmaker(bind=_engine, expire_on_commit=False, future=True)
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    get_engine()
    assert _session_factory is not None
    return _session_factory


def get_session() -> Iterator[Session]:
    factory = get_session_factory()
    session = factory()
    try:
        yield session
    finally:
        session.close()


def reset_engine_for_tests(engine: Engine | None, factory: sessionmaker[Session] | None = None) -> None:
    """Test hook: swap the process-wide engine/session factory."""
    global _engine, _session_factory
    _engine = engine
    _session_factory = factory
