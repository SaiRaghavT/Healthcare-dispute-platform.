"""Offline PostgreSQL or injected disposable SQLite only; never opens a live database URL."""
from alembic import context
from sqlalchemy import MetaData
from sqlalchemy.schema import BLANK_SCHEMA

from app.modules.payer_preidr.py07_canonical_models import CanonicalBase
from app.modules.payer_preidr.py16_persistence_models import PY16Base

config = context.config


def run(connection=None):
    metadata = MetaData()
    for base in (CanonicalBase, PY16Base):
        for table in base.metadata.sorted_tables:
            if connection is not None and connection.dialect.name == "sqlite":
                table.to_metadata(metadata, schema=None, referred_schema_fn=lambda *_: BLANK_SCHEMA)
            else:
                table.to_metadata(metadata)
    context.configure(
        connection=connection,
        url="postgresql+psycopg://" if connection is None else None,
        target_metadata=metadata,
        version_table="py16_alembic_version",
        literal_binds=connection is None,
    )
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run()
else:
    connection = config.attributes.get("connection")
    if connection is None or connection.dialect.name != "sqlite":
        raise RuntimeError("PY-16 live PostgreSQL migrations are deferred; injected disposable SQLite required")
    run(connection)
