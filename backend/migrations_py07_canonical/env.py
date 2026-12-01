"""Dedicated additive PY-07 revision chain; never runs at application startup."""
from alembic import context
from sqlalchemy import MetaData
from sqlalchemy.schema import BLANK_SCHEMA

from app.modules.payer_preidr.py07_persistence_models import PY07Base
from app.modules.payer_preidr.py07_canonical_models import CanonicalBase

config = context.config


def configure(connection=None, url=None):
    metadata = PY07Base.metadata
    if connection is not None and connection.dialect.name == "sqlite":
        metadata = MetaData()
        # Resolve canonical parent FKs in isolated SQLite, without managing those
        # parents in autogeneration. Runtime never creates public source tables.
        for table in (*CanonicalBase.metadata.sorted_tables, *PY07Base.metadata.sorted_tables):
            table.to_metadata(metadata, schema=None, referred_schema_fn=lambda *args: BLANK_SCHEMA)
    elif connection is not None and connection.dialect.default_schema_name == "public":
        # PostgreSQL reflection represents public FKs as default-schema (None).
        # Normalize only comparison metadata; ORM and migration FKs stay explicitly
        # public-qualified. Keep cross-schema PY-07 references unchanged.
        metadata = MetaData()
        for table in CanonicalBase.metadata.sorted_tables:
            table.to_metadata(metadata, schema=None, referred_schema_fn=lambda *args: BLANK_SCHEMA)
        for table in PY07Base.metadata.sorted_tables:
            table.to_metadata(metadata, schema="pre_idr_payer",
                referred_schema_fn=lambda *args: BLANK_SCHEMA if args[-1] == "public" else None)
    def include_object(obj, name, type_, reflected, compare_to):
        owned_names = {t.name for t in PY07Base.metadata.tables.values()}
        return type_ != "table" or (name in owned_names and obj.schema in {None, "pre_idr_payer"})
    context.configure(connection=connection, url=url, target_metadata=metadata, include_object=include_object,
                      include_schemas=True, version_table="py07_canonical_alembic_version",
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
        if engine.url.database != "healthcare_dispute_db_1" or engine.url.host not in {"localhost", "127.0.0.1", "::1"}:
            raise RuntimeError("Supply an explicitly approved canonical connection; configured database is not the approved target.")
        with engine.connect() as connection:
            configure(connection=connection)
