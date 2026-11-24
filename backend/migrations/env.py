"""Dedicated additive PY-07 revision chain; never runs at application startup."""
from alembic import context
from sqlalchemy import MetaData
from sqlalchemy.schema import BLANK_SCHEMA

from app.modules.payer_preidr.py07_legacy_persistence_models import PY07Base
from app.modules.payer_preidr.models import Dispute

config = context.config


def configure(connection=None, url=None):
    metadata = PY07Base.metadata
    if connection is not None and connection.dialect.name == "sqlite":
        metadata = MetaData()
        # SQLite test DDL has no PostgreSQL schema. Include the legacy target only
        # for FK resolution, and exclude it from autogenerate operations below.
        for table in (Dispute.__table__, *PY07Base.metadata.sorted_tables):
            table.to_metadata(metadata, schema=None, referred_schema_fn=lambda *args: BLANK_SCHEMA)
    def include_object(obj, name, type_, reflected, compare_to):
        return type_ != "table" or (name.startswith("py07_") and name != "py07_alembic_version")
    context.configure(connection=connection, url=url, target_metadata=metadata, include_object=include_object,
                      include_schemas=True, version_table="py07_alembic_version",
                      literal_binds=connection is None, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    # Offline SQL compilation needs no credentials or live database.
    configure(url=config.get_main_option("sqlalchemy.url") or "postgresql+psycopg://")
else:
    supplied = config.attributes.get("connection")
    if supplied is not None:
        configure(connection=supplied)
    else:
        from app.modules.payer_preidr.db import engine
        with engine.connect() as connection:
            configure(connection=connection)
