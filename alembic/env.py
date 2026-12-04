from __future__ import annotations

import os
import re
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _url() -> str:
    url = os.environ.get("CRM_DATABASE_URL")
    if not url:
        raise RuntimeError("CRM_DATABASE_URL is required for migrations")
    return url


def _schema() -> str | None:
    """Optional dedicated schema for this module's alembic_version.

    A shared database usually already has an alembic_version for another
    project; running this module's migrations there would try to resolve that
    foreign revision. Setting CRM_DB_SCHEMA keeps this module's history in its
    own schema instead of public.
    """
    raw = os.environ.get("CRM_DB_SCHEMA", "").strip()
    if not raw:
        return None
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", raw):
        raise RuntimeError("CRM_DB_SCHEMA must be a plain identifier")
    return raw


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True,
                      dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool, future=True)
    with engine.connect() as connection:
        schema = _schema()
        if schema is not None:
            connection.exec_driver_sql(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
            connection.exec_driver_sql(f'SET search_path TO "{schema}"')
            connection.commit()
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()