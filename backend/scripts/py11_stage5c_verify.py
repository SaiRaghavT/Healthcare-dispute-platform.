"""Explicit future Stage 5C actions. No action runs on import."""
import argparse
from pathlib import Path
import secrets

from alembic import command
from alembic.config import Config
import sqlalchemy as sa

from scripts.py11_stage5c_common import (
    HOST, PORT, DATABASE, BOOTSTRAP, OWNER, MIGRATOR, RUNTIME, GRANT_ADMIN,
    root_path, safe_path, load_approval, load_manifest, verify_connection, require,
)
from scripts.py11_stage5c_setup import exclusive_json

IMMUTABLE = ('py11_assessments','py11_scope_members','py11_review_revisions','py11_audit_events','py11_idempotency')
FUNCTIONS = {'py11_validate_member','py11_immutable_row','py11_lock_grant_change','py11_no_grant_truncate'}
WRITABLE = ('py11_assessments','py11_scope_members','py11_assessment_heads','py11_reviews',
            'py11_review_revisions','py11_audit_events','py11_idempotency')


def reject_pg_environment():
    import os
    require(not any(os.environ.get(key) for key in ('PGSERVICE','PGSERVICEFILE','PGOPTIONS','PGHOSTADDR',
        'PGHOST','PGPORT','PGDATABASE','PGUSER','PGPASSWORD','PGPASSFILE')), 'libpq environment overrides are forbidden')


def verified_engine(approval_path, operation, user=BOOTSTRAP):
    reject_pg_environment()
    approval = load_approval(approval_path, operation)
    root = root_path()
    manifest = load_manifest(root/'isolation.json', approval)
    require(user in {BOOTSTRAP,MIGRATOR,RUNTIME,GRANT_ADMIN}, 'unknown test login')
    path = safe_path(root/(user+'.pw'), root/(user+'.pw')) if user != BOOTSTRAP else safe_path(root/'bootstrap.pw',root/'bootstrap.pw')
    engine = sa.create_engine(sa.URL.create('postgresql+psycopg', username=user,
        password=path.read_text(encoding='ascii').strip(), host=HOST, port=PORT, database=DATABASE),
        hide_parameters=True, connect_args={'connect_timeout':5})
    try:
        with engine.connect() as connection:
            verify_connection(connection, manifest, user=user)
    except Exception:
        engine.dispose()
        raise
    return engine, manifest


def configuration(connection, approval_path, *, name='py11', operation='migrate'):
    cfg = Config(str(Path(__file__).resolve().parents[1]/('alembic_'+name+'.ini')))
    cfg.attributes.update(connection=connection, py11_isolation_manifest=str(root_path()/'isolation.json'),
                          py11_operator_approval=str(approval_path), py11_operation=operation)
    return cfg


def verify_schema(connection):
    """Independent catalog checks; no DDL and no PY-08 schema assumptions."""
    from app.modules.payer_preidr.py11_persistence_models import PY11Base
    inspector = sa.inspect(connection)
    tables = {table.name for table in PY11Base.metadata.tables.values()}
    require(len(tables) == 8 and tables == {name for name in inspector.get_table_names(schema='pre_idr_payer')
            if name.startswith('py11_')}, 'eight-table inventory mismatch')
    for table in PY11Base.metadata.sorted_tables:
        actual = inspector.get_foreign_keys(table.name, schema='pre_idr_payer', postgresql_ignore_search_path=True)
        expected = set()
        for fk in table.foreign_key_constraints:
            elements = list(fk.elements)
            expected.add((tuple(e.parent.name for e in elements), elements[0].column.table.schema,
                          elements[0].column.table.name, tuple(e.column.name for e in elements)))
        reflected = {(tuple(item['constrained_columns']), item['referred_schema'] or inspector.default_schema_name,
                      item['referred_table'], tuple(item['referred_columns'])) for item in actual}
        require(reflected == expected, 'foreign key mismatch: '+table.name)
        require(inspector.get_pk_constraint(table.name, schema='pre_idr_payer')['constrained_columns'] ==
                [column.name for column in table.primary_key], 'primary key mismatch')
        require({tuple(item['column_names']) for item in inspector.get_unique_constraints(table.name, schema='pre_idr_payer')} ==
                {tuple(column.name for column in item.columns) for item in table.constraints if isinstance(item,sa.UniqueConstraint)},
                'unique constraint mismatch')
        require({item.name for item in table.indexes} <= {item['name'] for item in inspector.get_indexes(table.name,schema='pre_idr_payer')},
                'index mismatch')
        import re
        normalize = lambda value: re.sub(r'[\s()]','',str(value))
        require({normalize(item['sqltext']) for item in inspector.get_check_constraints(table.name,schema='pre_idr_payer')} ==
                {normalize(item.sqltext) for item in table.constraints if isinstance(item,sa.CheckConstraint)}, 'check constraint mismatch')
    expected_triggers = {}
    for table in IMMUTABLE:
        expected_triggers[table+'_immutable'] = (table,27,'py11_immutable_row')  # ROW BEFORE UPDATE OR DELETE
        expected_triggers[table+'_no_truncate'] = (table,34,'py11_immutable_row')
    for table in ('py11_access_grants','py11_scope_members'):
        expected_triggers[table+'_owner'] = (table,23,'py11_validate_member')
    expected_triggers['py11_access_grants_lock'] = ('py11_access_grants',31,'py11_lock_grant_change')
    expected_triggers['py11_access_grants_no_truncate'] = ('py11_access_grants',34,'py11_no_grant_truncate')
    rows = connection.execute(sa.text("""SELECT t.tgname,c.relname,t.tgtype,p.proname,t.tgenabled,pn.nspname
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace pn ON pn.oid=p.pronamespace
        WHERE n.nspname='pre_idr_payer' AND c.relname LIKE 'py11\\_%' ESCAPE '\\' AND NOT t.tgisinternal""")).all()
    require(len(rows)==14 and {row[0]:(row[1],row[2],row[3]) for row in rows} == expected_triggers
            and all(row[4:] == ('O','pre_idr_payer') for row in rows), 'trigger identity/type/enabled-state mismatch')
    functions = connection.execute(sa.text("""SELECT p.proname,p.prosecdef,pg_get_functiondef(p.oid)
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='pre_idr_payer' AND p.proname LIKE 'py11\\_%' ESCAPE '\\'""")).all()
    require(len(functions)==4 and {row[0] for row in functions}==FUNCTIONS and not any(row[1] for row in functions),
            'trigger function inventory/security mismatch')
    definitions = {row[0]: row[2] for row in functions}
    require('RAISE EXCEPTION' in definitions['py11_immutable_row'] and
            'pg_advisory_xact_lock' in definitions['py11_lock_grant_change'] and
            'public.dispute_line_item' in definitions['py11_validate_member'] and
            'RAISE EXCEPTION' in definitions['py11_no_grant_truncate'], 'trigger function behavior mismatch')
    require(connection.execute(sa.text('SELECT version_num FROM public.py11_alembic_version')).scalar_one() ==
            '20261126_01_py11_storage', 'PY-11 migration ledger mismatch')


def preserved(connection):
    """Fingerprint canonical, both upstream agents and their ledgers; exclude only PY-11."""
    inspector = sa.inspect(connection)
    result = {}
    for schema in ('public','pre_idr_payer'):
        for name in inspector.get_table_names(schema=schema):
            if name.startswith('py11_'):
                continue
            quoted = connection.dialect.identifier_preparer.quote_schema(schema)+'.'+connection.dialect.identifier_preparer.quote(name)
            result[(schema,name)] = dict(
                rows=connection.exec_driver_sql(f'SELECT row_to_json(t)::text FROM {quoted} t ORDER BY row_to_json(t)::text').scalars().all(),
                columns=[(item['name'],str(item['type']),item['nullable']) for item in inspector.get_columns(name,schema=schema)],
                constraints=connection.execute(sa.text('SELECT conname,pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid=to_regclass(:table) ORDER BY conname'),{'table':quoted}).all(),
                indexes=connection.execute(sa.text('SELECT indexname,indexdef FROM pg_indexes WHERE schemaname=:schema AND tablename=:name ORDER BY indexname'),{'schema':schema,'name':name}).all(),
                triggers=connection.execute(sa.text('SELECT tgname,tgenabled,pg_get_triggerdef(oid) FROM pg_trigger WHERE tgrelid=to_regclass(:table) AND NOT tgisinternal ORDER BY tgname'),{'table':quoted}).all())
    return result


def provision(approval_path):
    """Future isolated-only fixture/role setup; stops instead of overwriting partial work."""
    from psycopg import sql
    from app.modules.payer_preidr.py07_canonical_models import CanonicalBase
    load_approval(approval_path,'migrate')  # Includes synthetic canonical/upstream schema installation.
    engine, manifest = verified_engine(approval_path,'provision')
    root = root_path()
    try:
        require(not (root/'provisioned.json').exists(), 'provisioning already recorded')
        for user in (MIGRATOR,RUNTIME,GRANT_ADMIN):
            require(not (root/(user+'.pw')).exists(), 'credential file already exists')
        with engine.begin() as connection:
            require(not connection.execute(sa.text('SELECT rolname FROM pg_roles WHERE rolname = ANY(:names)'),
                    {'names':[OWNER,MIGRATOR,RUNTIME,GRANT_ADMIN]}).all(), 'test roles already exist')
            inspector = sa.inspect(connection)
            require(not inspector.get_table_names(schema='public') and 'pre_idr_payer' not in inspector.get_schema_names(),
                    'database is not empty; refuse to overwrite preexisting resources')
            CanonicalBase.metadata.create_all(connection)  # Only synthetic parents in the verified new database.
            command.upgrade(configuration(connection,approval_path,name='py07_canonical'),'head')
            command.upgrade(configuration(connection,approval_path,name='py08'),'head')
            cursor = connection.connection.driver_connection.cursor()
            for user in (OWNER,MIGRATOR,RUNTIME,GRANT_ADMIN):
                if user == OWNER:
                    cursor.execute(sql.SQL('CREATE ROLE {} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS').format(sql.Identifier(user)))
                else:
                    password = secrets.token_urlsafe(48)
                    cursor.execute(sql.SQL('CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS').format(sql.Identifier(user),sql.Literal(password)))
                    with (root/(user+'.pw')).open('x',encoding='ascii') as stream:
                        stream.write(password+'\n')
            cursor.close()
            connection.exec_driver_sql(f'GRANT {OWNER} TO {MIGRATOR}')
            connection.exec_driver_sql(f'GRANT USAGE, CREATE ON SCHEMA public, pre_idr_payer TO {OWNER}')
            connection.exec_driver_sql('REVOKE CREATE ON SCHEMA public FROM PUBLIC')
            for user in (OWNER,MIGRATOR,RUNTIME,GRANT_ADMIN):
                connection.exec_driver_sql(f'GRANT EXECUTE ON FUNCTION pg_catalog.pg_control_system() TO {user}')
                connection.exec_driver_sql(f'GRANT USAGE ON SCHEMA public, pre_idr_payer TO {user}')
                for table in ('organization','dispute_case','dispute_claim','dispute_line_item','document'):
                    connection.exec_driver_sql(f'GRANT SELECT ON public.{table} TO {user}')
            for table in ('dispute_case','dispute_claim','dispute_line_item'):
                connection.exec_driver_sql(f'GRANT REFERENCES ON public.{table} TO {OWNER}')
            for schema in ('public','pre_idr_payer'):
                for name in sa.inspect(connection).get_table_names(schema=schema):
                    if not name.startswith('py11_'):
                        quoted = connection.dialect.identifier_preparer.quote_schema(schema)+'.'+connection.dialect.identifier_preparer.quote(name)
                        connection.exec_driver_sql(f'GRANT SELECT ON {quoted} TO {MIGRATOR}')
        exclusive_json(root/'provisioned.json',{'run_id':str(manifest.run_id),'roles':[OWNER,MIGRATOR,RUNTIME,GRANT_ADMIN]})
    finally:
        engine.dispose()


def runtime_grants(approval_path):
    """Grant only owned table operations; no ALL TABLES, WITH GRANT OPTION or immutable UPDATE."""
    engine, _ = verified_engine(approval_path,'provision')
    try:
        with engine.begin() as connection:
            from app.modules.payer_preidr.py11_persistence_models import PY11Base
            for table in PY11Base.metadata.tables.values():
                connection.exec_driver_sql(f'GRANT SELECT ON pre_idr_payer.{table.name} TO {RUNTIME}')
            for table in WRITABLE:
                connection.exec_driver_sql(f'GRANT INSERT ON pre_idr_payer.{table} TO {RUNTIME}')
            connection.exec_driver_sql(f'GRANT UPDATE (assessment_id,assessment_digest,revision) ON pre_idr_payer.py11_assessment_heads TO {RUNTIME}')
            connection.exec_driver_sql(f'GRANT UPDATE (revision,state,package_digest) ON pre_idr_payer.py11_reviews TO {RUNTIME}')
            connection.exec_driver_sql(f'GRANT SELECT,INSERT,UPDATE,DELETE ON pre_idr_payer.py11_access_grants TO {GRANT_ADMIN}')
    finally:
        engine.dispose()


def migrate(approval_path, *, cycle=False):
    operation = 'cycle' if cycle else 'migrate'
    engine, manifest = verified_engine(approval_path,operation,user=MIGRATOR)
    try:
        with engine.begin() as connection:
            verify_connection(connection,manifest,user=MIGRATOR)
            connection.exec_driver_sql(f'SET ROLE {OWNER}')
            # Upstream fingerprints need an independently verified bootstrap reader.
            admin, _ = verified_engine(approval_path,operation)
            try:
                with admin.connect() as reader:
                    before = preserved(reader)
                cfg = configuration(connection,approval_path,operation=operation)
                if cycle:
                    command.downgrade(cfg,'base')
                    require(not any(name.startswith('py11_') for name in sa.inspect(connection).get_table_names(schema='pre_idr_payer')),
                            'PY-11 downgrade left owned tables')
                command.upgrade(cfg,'head')
                verify_schema(connection)
                command.check(cfg)
                # Compare in the same transaction so DDL damage cannot hide before commit.
                connection.exec_driver_sql('RESET ROLE')
                # Migrator is explicitly granted read-only upstream history for preservation checks below.
                require(preserved(connection)==before, 'canonical/PY-07/PY-08 preservation failure')
            finally:
                admin.dispose()
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('provision','migrate','grants','verify','cycle'))
    parser.add_argument('--approval',required=True)
    args = parser.parse_args()
    if args.action == 'provision': provision(args.approval)
    elif args.action == 'grants': runtime_grants(args.approval)
    elif args.action in {'migrate','cycle'}: migrate(args.approval,cycle=args.action=='cycle')
    else:
        engine,_ = verified_engine(args.approval,'verify')
        try:
            with engine.connect() as connection: verify_schema(connection)
        finally:
            engine.dispose()
    print('PY11 '+args.action+' PASS')


if __name__ == '__main__':
    try:
        main()
    except Exception:
        # Role-creation SQL may contain a generated password. Never emit its traceback.
        raise SystemExit('STOP: PY11 verification action failed; retain protected run directory for operator review')
