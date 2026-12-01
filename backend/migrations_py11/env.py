"""PY-11-only chain; PostgreSQL requires an explicit, verified isolated path."""
from alembic import context
from app.modules.payer_preidr.py11_persistence_models import PY11Base
from scripts.py11_stage5c_common import migration_connection, verification_metadata

config = context.config


def run(connection=None):
    metadata = PY11Base.metadata
    if connection is not None:
        metadata = verification_metadata(sqlite=connection.dialect.name == 'sqlite')
    owned = {table.name for table in PY11Base.metadata.tables.values()}

    def include(obj, name, kind, reflected, compare_to):
        return kind != 'table' or name in owned and obj.schema in {None, 'pre_idr_payer'}

    context.configure(connection=connection, url='postgresql+psycopg://' if connection is None else None,
        target_metadata=metadata, include_schemas=True, include_object=include,
        version_table='py11_alembic_version', literal_binds=connection is None, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run()
else:
    supplied = config.attributes.get('connection')
    migration_connection(config, supplied)
    run(supplied)
