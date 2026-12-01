"""Operator-approved, isolated Stage 5C continuation; no environment-file fallback."""
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys

import psycopg
from psycopg import sql
from sqlalchemy import create_engine, URL, text, inspect
from alembic import command
from alembic.config import Config

ROOT = Path(os.environ['LOCALAPPDATA']) / 'PY08' / 'Stage5C'
DATA = ROOT / 'data'
SHARED_ID = '7681624301447879204'


def identity():
    marker = json.loads((ROOT / 'created_this_run.json').read_text())
    assert Path(marker['root']).resolve() == ROOT.resolve()
    assert Path(marker['data']).resolve() == DATA.resolve() and marker['port'] == 5433
    password = (ROOT / 'bootstrap.pw').read_text().strip()
    args = dict(host='127.0.0.1', port=5433, user='py08_test_bootstrap', password=password, connect_timeout=5)
    control = subprocess.run([r'C:\Program Files\PostgreSQL\18\bin\pg_controldata.exe', '-D', str(DATA)],
                             capture_output=True, text=True, check=True).stdout
    identifier = re.search(r'Database system identifier:\s+(\d+)', control).group(1)
    pid = (DATA / 'postmaster.pid').read_text().splitlines()
    assert identifier != SHARED_ID and pid[3] == '5433' and pid[0] != '9064'
    assert Path(pid[1]).resolve() == DATA.resolve()
    with psycopg.connect(**args, dbname='postgres', autocommit=True) as conn:
        row = conn.execute("SELECT current_database(),host(inet_server_addr()),inet_server_port(),"
            "current_setting('data_directory'),system_identifier::text,current_setting('server_version_num') "
            "FROM pg_control_system()").fetchone()
        assert row[:3] == ('postgres', '127.0.0.1', 5433)
        assert Path(row[3]).resolve() == DATA.resolve() and row[4:] == (identifier, '180006')
    return args, identifier, int(pid[0])


def configuration(name, connection):
    cfg = Config(f'backend/alembic_{name}.ini')
    cfg.attributes['connection'] = connection
    return cfg


def engine():
    args, identifier, pid = identity()
    return create_engine(URL.create('postgresql+psycopg', username=args['user'], password=args['password'],
        host=args['host'], port=args['port'], database='py08_stage5c_test'), hide_parameters=True)


def preserved(connection):
    names = [('public', name) for name in inspect(connection).get_table_names(schema='public') if name != 'py08_alembic_version']
    names += [('pre_idr_payer', name) for name in inspect(connection).get_table_names(schema='pre_idr_payer') if name.startswith('py07_')]
    return {f'{schema}.{name}': dict(rows=connection.exec_driver_sql(
        f'SELECT row_to_json(t)::text FROM "{schema}"."{name}" t ORDER BY row_to_json(t)::text').scalars().all(),
        columns=[(c['name'], str(c['type']), c['nullable']) for c in inspect(connection).get_columns(name, schema=schema)],
        constraints=connection.execute(text("SELECT conname,pg_get_constraintdef(oid) FROM pg_constraint "
            "WHERE conrelid=to_regclass(:name) ORDER BY conname"), {'name': f'{schema}.{name}'}).all(),
        indexes=connection.execute(text("SELECT indexname,indexdef FROM pg_indexes WHERE schemaname=:schema "
            "AND tablename=:name ORDER BY indexname"), {'schema':schema, 'name':name}).all(),
        triggers=connection.execute(text("SELECT tgname,tgenabled,pg_get_triggerdef(oid) FROM pg_trigger "
            "WHERE tgrelid=to_regclass(:name) AND NOT tgisinternal ORDER BY tgname"), {'name':f'{schema}.{name}'}).all())
        for schema, name in names}


def verify(connection):
    from app.modules.payer_preidr.py08_persistence_models import PY08Base
    inspector = inspect(connection)
    tables = {table.name for table in PY08Base.metadata.tables.values()}
    assert tables == {name for name in inspector.get_table_names(schema='pre_idr_payer') if name.startswith('py08_')}
    for table in PY08Base.metadata.tables.values():
        actual = inspector.get_foreign_keys(table.name, schema='pre_idr_payer')
        assert len(actual) == len(table.foreign_key_constraints), table.name
        for fk in table.foreign_key_constraints:
            elements = list(fk.elements)
            assert any(item['constrained_columns'] == [e.parent.name for e in elements]
                and item['referred_table'] == elements[0].column.table.name
                # PostgreSQL omits schemas on the search path in constraint
                # definitions; SQLAlchemy reflects the default schema as None.
                and (item['referred_schema'] or inspector.default_schema_name) == elements[0].column.table.schema
                and item['referred_columns'] == [e.column.name for e in elements] for item in actual), (table.name, actual)
        assert {i.name for i in table.indexes} <= {i['name'] for i in inspector.get_indexes(table.name, schema='pre_idr_payer')}
        assert inspector.get_pk_constraint(table.name, schema='pre_idr_payer')['constrained_columns'] == [c.name for c in table.primary_key]
        from sqlalchemy import UniqueConstraint
        expected_unique = {tuple(c.name for c in constraint.columns) for constraint in table.constraints if isinstance(constraint, UniqueConstraint)}
        assert expected_unique == {tuple(item['column_names']) for item in inspector.get_unique_constraints(table.name, schema='pre_idr_payer')}
    # Independent catalog evidence: public is the actual referenced namespace,
    # even when SQLAlchemy omits it because public is on the search path.
    referenced = connection.execute(text("SELECT DISTINCT rn.nspname FROM pg_constraint k "
        "JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace "
        "JOIN pg_class r ON r.oid=k.confrelid JOIN pg_namespace rn ON rn.oid=r.relnamespace "
        "WHERE n.nspname='pre_idr_payer' AND c.relname='py08_access_grants' AND k.contype='f'")).scalars().all()
    assert referenced == ['public']
    reflected = inspector.get_foreign_keys('py08_access_grants', schema='pre_idr_payer')
    assert all(item['referred_schema'] is None for item in reflected)
    print('FK_NORMALIZATION_CONFIRMED reflection=None; catalog=public; canonical targets/columns match', flush=True)
    triggers = connection.execute(text("SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
        "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='pre_idr_payer' "
        "AND c.relname LIKE 'py08_%' AND NOT t.tgisinternal AND t.tgenabled='O'")).scalar_one()
    assert triggers == 9
    assert connection.execute(text('SELECT version_num FROM public.py08_alembic_version')).scalar_one() == '20261125_01_py08_storage'
    command.check(configuration('py08', connection))
    print('SCHEMA_PASS seven tables, canonical/composite foreign keys, indexes, nine triggers, ledger, model drift', flush=True)


def prepare():
    args, identifier, pid = identity()
    # Setup owns database creation. Do not recreate it or overwrite evidence.
    manifest = json.loads((ROOT/'isolation.json').read_text())
    assert manifest['system_identifier'] == identifier and manifest['postmaster_pid'] == pid
    assert manifest['database'] == 'py08_stage5c_test' and manifest['port'] == 5433
    assert manifest['host'] == '127.0.0.1' and Path(manifest['data_directory']).resolve() == DATA.resolve()
    assert not (ROOT/'runtime.pw').exists(), 'Do not overwrite runtime credentials'
    with psycopg.connect(**args, dbname='py08_stage5c_test') as conn:
        row = conn.execute("SELECT current_database(),host(inet_server_addr()),inet_server_port(),system_identifier::text FROM pg_control_system()").fetchone()
        assert row == ('py08_stage5c_test', '127.0.0.1', 5433, identifier)
        assert not conn.execute("SELECT 1 FROM pg_roles WHERE rolname='py08_stage5c_runtime'").fetchone()
    print('ISOLATION_PASS', identifier, pid, flush=True)
    from app.modules.payer_preidr.py07_canonical_models import CanonicalBase
    eng = engine()
    with eng.begin() as connection:
        CanonicalBase.metadata.create_all(connection)  # Synthetic canonical fixture ONLY in approved database.
        command.upgrade(configuration('py07_canonical', connection), 'head')
        before = preserved(connection)
        command.upgrade(configuration('py08', connection), 'head')
        verify(connection)
        assert preserved(connection) == before
    password = secrets.token_urlsafe(48)
    with psycopg.connect(**args, dbname='py08_stage5c_test', autocommit=True) as conn:
        conn.execute(sql.SQL('CREATE ROLE py08_stage5c_runtime LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS').format(sql.Literal(password)))
        conn.execute('REVOKE CREATE ON SCHEMA public FROM PUBLIC')
        conn.execute('GRANT USAGE ON SCHEMA public, pre_idr_payer TO py08_stage5c_runtime')
        conn.execute('GRANT SELECT ON ALL TABLES IN SCHEMA public TO py08_stage5c_runtime')
        conn.execute('GRANT SELECT ON ALL TABLES IN SCHEMA pre_idr_payer TO py08_stage5c_runtime')
        for table in ('py08_assessments','py08_deadline_results','py08_event_snapshots','py08_assessment_heads','py08_audit_events','py08_idempotency'):
            conn.execute(sql.SQL('GRANT INSERT ON pre_idr_payer.{} TO py08_stage5c_runtime').format(sql.Identifier(table)))
        conn.execute('GRANT UPDATE (assessment_id, assessment_digest, revision) ON pre_idr_payer.py08_assessment_heads TO py08_stage5c_runtime')
        conn.execute('GRANT UPDATE (response_snapshot) ON pre_idr_payer.py08_idempotency TO py08_stage5c_runtime')
    (ROOT/'runtime.pw').write_text(password+'\n')
    eng.dispose()


def cycle():
    eng = engine()
    with eng.begin() as connection:
        before = preserved(connection)
        command.downgrade(configuration('py08', connection), 'base')
        assert not any(name.startswith('py08_') for name in inspect(connection).get_table_names(schema='pre_idr_payer'))
        assert preserved(connection) == before
        command.upgrade(configuration('py08', connection), 'head')
        verify(connection)
        assert preserved(connection) == before
    eng.dispose()
    print('DOWNGRADE_REUPGRADE_PRESERVATION_PASS', flush=True)


if __name__ == '__main__':
    {'prepare': prepare, 'cycle': cycle}[sys.argv[1]]()
