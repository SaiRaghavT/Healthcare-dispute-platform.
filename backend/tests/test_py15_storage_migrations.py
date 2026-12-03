"""Offline PostgreSQL DDL and disposable SQLite only; never a configured database."""
from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine,event,inspect,text
from sqlalchemy.pool import StaticPool

from app.modules.payer_preidr.py07_canonical_models import CanonicalBase
from app.modules.payer_preidr.py15_persistence_models import PY15Base,IMMUTABLE_TABLES


def config(connection=None,output=None):
    cfg=Config('backend/alembic_py15.ini',output_buffer=output)
    if connection is not None:cfg.attributes['connection']=connection
    return cfg


@pytest.fixture
def storage(tmp_path):
    engine=create_engine('sqlite:///'+str(tmp_path/'py15-disposable.sqlite'),connect_args={'check_same_thread':False,'timeout':15},
        execution_options={'schema_translate_map':{'public':None,'pre_idr_payer':None}})
    @event.listens_for(engine,'connect')
    def foreign_keys(dbapi_connection,_record):
        dbapi_connection.execute('PRAGMA foreign_keys=ON')
    CanonicalBase.metadata.create_all(engine)
    with engine.begin() as conn:
        command.upgrade(config(conn),'head')
    yield engine
    engine.dispose()


def test_disposable_upgrade_model_alignment_and_owned_downgrade(storage):
    with storage.begin() as conn:
        names=set(inspect(conn).get_table_names())
        assert {t.name for t in PY15Base.metadata.tables.values()}<=names
        for table in PY15Base.metadata.tables.values():
            assert {c.name for c in table.columns}=={c['name'] for c in inspect(conn).get_columns(table.name)}
        command.downgrade(config(conn),'base')
        remaining=set(inspect(conn).get_table_names())
        assert not any(t.startswith('py15_') and t!='py15_alembic_version' for t in remaining)
        assert 'dispute_case' in remaining and 'organization' in remaining


def test_postgresql_offline_ddl_is_additive_and_protected():
    output=StringIO()
    command.upgrade(config(output=output),'head',sql=True)
    ddl=output.getvalue()
    assert 'CREATE TABLE pre_idr_payer.py15_assessments' in ddl
    assert 'CREATE TABLE public.' not in ddl
    assert 'ALTER TABLE public.' not in ddl and 'DROP TABLE public.' not in ddl
    assert 'py15/dispute/' in ddl and 'py15_access_grants_lock' in ddl
    assert 'BEFORE UPDATE OR DELETE OR TRUNCATE' in ddl
    assert 'NUMERIC(' not in ddl  # exact money is retained in tagged snapshots


@pytest.mark.parametrize('table',sorted(IMMUTABLE_TABLES))
def test_each_history_has_database_mutation_guards(storage,table):
    with storage.connect() as conn:
        names=conn.execute(text("SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name=:name"),{'name':table}).scalars().all()
        assert f'{table}_update' in names and f'{table}_delete' in names


def test_migration_refuses_implicit_online_postgres():
    with pytest.raises(RuntimeError,match='live PostgreSQL'):
        command.upgrade(config(),'head')
