"""Offline safety checks only: no engines, credentials, migrations or processes created."""
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import URL

from scripts import py11_stage5c_common as guard
from scripts import py11_stage5c_cleanup as cleanup_tool
from scripts import py11_stage5c_setup as setup_tool
from scripts import py11_stage5c_verify as verify_tool


@pytest.fixture
def documents(tmp_path,monkeypatch):
    monkeypatch.setenv('LOCALAPPDATA',str(tmp_path))
    root=guard.root_path()
    root.mkdir(parents=True)
    now=datetime.now(timezone.utc)
    shared=dict(database='healthcare_dispute_db_1',address='::1',port=5432,
        data_directory=str(guard.SHARED_DATA),system_identifier=guard.SHARED_ID,postmaster_pid=9064,captured_at=now.isoformat())
    approval=dict(stage='PY11-5C',reference='synthetic-offline-approval',approved_at=(now-timedelta(minutes=1)).isoformat(),
        operations=['setup','verify','provision','migrate','runtime','cycle','cleanup'],host=guard.HOST,port=guard.PORT,
        database=guard.DATABASE,data_directory=str(root/'data'),shared=shared)
    manifest=dict(stage='PY11-5C',run_id=str(uuid4()),approval_reference=approval['reference'],created_at=now.isoformat(),
        root=str(root),data_directory=str(root/'data'),host=guard.HOST,port=guard.PORT,database=guard.DATABASE,
        system_identifier='7719999999999999999',postmaster_pid=12345,postmaster_started_at=now.isoformat(),
        server_version_num='180006',shared=shared)
    approval_path=tmp_path/'approval.json'
    approval_path.write_text(json.dumps(approval))
    manifest_path=root/'isolation.json'
    manifest_path.write_text(json.dumps(manifest))
    (root/'created_this_run.json').write_text(json.dumps(dict(stage='PY11-5C',run_id=manifest['run_id'],root=str(root),approval_reference=approval['reference'])))
    return SimpleNamespace(root=root,approval=approval,manifest=manifest,approval_path=approval_path,manifest_path=manifest_path,now=now)


def test_valid_manifest_and_approval_are_exact_and_do_not_connect(documents):
    d=documents
    approval=guard.load_approval(d.approval_path,'verify')
    manifest=guard.load_manifest(d.manifest_path,approval,check_pid=False)
    assert manifest.database==guard.DATABASE and manifest.system_identifier!=guard.SHARED_ID


@pytest.mark.parametrize('field,value',[('host','localhost'),('port',5432),('database','healthcare_dispute_db_1'),
    ('system_identifier',guard.SHARED_ID),('postmaster_pid',9064),('server_version_num','180005'),
    ('approval_reference','other-approval'),('root','C:/Program Files/PostgreSQL/18/data'),
    ('data_directory','C:/Program Files/PostgreSQL/18/data'),('unexpected_option','service=shared')])
def test_invalid_manifest_rejected_before_any_connection(documents,field,value):
    d=documents
    d.manifest[field]=value
    d.manifest_path.write_text(json.dumps(d.manifest))
    with pytest.raises((ValueError,RuntimeError)):
        guard.load_manifest(d.manifest_path,guard.load_approval(d.approval_path,'verify'),check_pid=False)


@pytest.mark.parametrize('change',['expired','future','no_operation','blank_reference','wrong_shared_path'])
def test_approval_and_shared_evidence_must_be_current_and_bound(documents,change):
    d=documents
    if change=='expired': d.approval['shared']['captured_at']=(d.now-timedelta(days=2)).isoformat()
    elif change=='future': d.approval['approved_at']=(d.now+timedelta(hours=1)).isoformat()
    elif change=='no_operation': d.approval['operations']=['verify']
    elif change=='blank_reference': d.approval['reference']=' '
    else: d.approval['shared']['data_directory']='C:/unverified'
    d.approval_path.write_text(json.dumps(d.approval))
    with pytest.raises((ValueError,RuntimeError)): guard.load_approval(d.approval_path,'cleanup')


def test_creation_marker_cannot_belong_to_another_run(documents):
    d=documents
    (d.root/'created_this_run.json').write_text(json.dumps({'run_id':str(uuid4())}))
    with pytest.raises(RuntimeError,match='creation marker'):
        guard.load_manifest(d.manifest_path,guard.load_approval(d.approval_path,'verify'),check_pid=False)


def test_manifest_cannot_be_redirected_to_arbitrary_file(documents):
    d=documents
    other=d.root/'other.json'
    other.write_text(json.dumps(d.manifest))
    with pytest.raises(RuntimeError,match='unexpected path'):
        guard.load_manifest(other,guard.load_approval(d.approval_path,'verify'),check_pid=False)


def connection_for(d):
    connection=Mock()
    connection.dialect.name='postgresql'
    connection.engine.dialect.name='postgresql'
    connection.engine.url=URL.create('postgresql+psycopg',username=guard.MIGRATOR,host=guard.HOST,port=guard.PORT,database=guard.DATABASE)
    connection.get_execution_options.return_value={}
    connection.execute.return_value.one.return_value=(guard.DATABASE,guard.HOST,guard.PORT,str(d.root/'data'),
        d.manifest['system_identifier'],'180006',d.now,guard.MIGRATOR,guard.MIGRATOR)
    return connection


@pytest.mark.parametrize('changes',[{'host':'remote'},{'port':5432},{'database':'healthcare_dispute_db_1'},
    {'query':{'hostaddr':'::1'}},{'query':{'options':'-c search_path=public'}},{'username':'postgres'}])
def test_unsafe_connection_rejected_without_sql(documents,changes):
    connection=connection_for(documents)
    connection.engine.url=connection.engine.url.set(**changes)
    with pytest.raises(RuntimeError): guard.verify_connection(connection,guard.Manifest.model_validate_json(json.dumps(documents.manifest)),user=guard.MIGRATOR)
    connection.execute.assert_not_called()


@pytest.mark.parametrize('index,value',[(0,'healthcare_dispute_db_1'),(2,5432),(3,str(guard.SHARED_DATA)),
    (4,guard.SHARED_ID),(5,'180005'),(8,'postgres')])
def test_live_identity_mismatch_stops_before_migration(documents,index,value):
    connection=connection_for(documents)
    row=list(connection.execute.return_value.one.return_value)
    row[index]=value
    connection.execute.return_value.one.return_value=tuple(row)
    with pytest.raises(RuntimeError): guard.verify_connection(connection,guard.Manifest.model_validate_json(json.dumps(documents.manifest)),user=guard.MIGRATOR)


def test_schema_translation_is_rejected_on_postgres(documents):
    connection=connection_for(documents)
    connection.get_execution_options.return_value={'schema_translate_map':{'public':None}}
    with pytest.raises(RuntimeError,match='schema translation'): guard.verify_connection(connection,guard.Manifest.model_validate_json(json.dumps(documents.manifest)),user=guard.MIGRATOR)
    connection.execute.assert_not_called()


def test_verified_migration_path_requires_real_manifest_checks(documents,monkeypatch):
    d=documents
    connection=connection_for(d)
    # Only PID-file I/O is mocked. Approval, marker, manifest and SQL checks all run.
    original=guard.load_manifest
    monkeypatch.setattr(guard,'load_manifest',lambda path,approval:original(path,approval,check_pid=False))
    cfg=SimpleNamespace(attributes={'py11_isolation_manifest':str(d.manifest_path),'py11_operator_approval':str(d.approval_path)})
    assert guard.migration_connection(cfg,connection) is connection
    connection.execute.assert_called_once()


def test_boolean_verified_flag_cannot_authorize_postgres():
    cfg=SimpleNamespace(attributes={'verified':True})
    connection=Mock()
    connection.dialect.name='postgresql'
    with pytest.raises(RuntimeError,match='explicit manifest'): guard.migration_connection(cfg,connection)
    connection.execute.assert_not_called()


def test_postgres_metadata_keeps_canonical_and_owned_schemas():
    metadata=guard.verification_metadata()
    assert 'public.dispute_case' in metadata.tables
    assert 'pre_idr_payer.py11_assessments' in metadata.tables
    assert len([table for table in metadata.tables.values() if table.name.startswith('py11_')])==8
    assert {element.column.table.schema for table in metadata.tables.values() for fk in table.foreign_key_constraints
            for element in fk.elements}=={'public','pre_idr_payer'}


def test_sqlite_metadata_translation_remains_available_without_running_migrations():
    assert all(table.schema is None for table in guard.verification_metadata(sqlite=True).tables.values())


def test_offline_postgres_ddl_has_only_owned_objects_and_all_protections():
    output=StringIO()
    command.upgrade(Config('backend/alembic_py11.ini',output_buffer=output),'head',sql=True)
    ddl=output.getvalue()
    assert ddl.count('CREATE TRIGGER')==14 and ddl.count('CREATE FUNCTION')==4
    assert 'REFERENCES public.dispute_case' in ddl and 'CREATE TABLE public.dispute_case' not in ddl
    assert 'py07_' not in ddl and 'py08_' not in ddl


@pytest.mark.parametrize('key',['PGSERVICE','PGOPTIONS','PGHOSTADDR','PGHOST','PGPASSWORD'])
def test_libpq_environment_redirects_are_rejected(monkeypatch,key):
    monkeypatch.setenv(key,'synthetic-override')
    with pytest.raises(RuntimeError,match='libpq'): verify_tool.reject_pg_environment()


def test_setup_refuses_preexisting_root_before_launch_or_credentials(documents,monkeypatch):
    launched=Mock(side_effect=AssertionError('must not launch'))
    monkeypatch.setattr(setup_tool,'run',launched)
    with pytest.raises(RuntimeError,match='already exists'): setup_tool.setup(documents.approval_path)
    launched.assert_not_called()
    assert not (documents.root/'bootstrap.pw').exists()


def test_cleanup_wrong_identity_never_stops_or_deletes(documents,monkeypatch):
    original=guard.load_manifest
    monkeypatch.setattr(cleanup_tool,'load_manifest',lambda path,approval,**kw:original(path,approval,check_pid=False))
    monkeypatch.setattr(cleanup_tool,'control_identifier',lambda data:guard.SHARED_ID)
    delete=Mock(side_effect=AssertionError('must not delete'))
    launch=Mock(side_effect=AssertionError('must not stop'))
    monkeypatch.setattr(cleanup_tool.shutil,'rmtree',delete)
    monkeypatch.setattr(cleanup_tool,'run',launch)
    with pytest.raises(RuntimeError,match='control identity'): cleanup_tool.cleanup(documents.approval_path)
    delete.assert_not_called()
    launch.assert_not_called()


def test_cleanup_occupied_port_never_deletes(documents,monkeypatch):
    original=guard.load_manifest
    monkeypatch.setattr(cleanup_tool,'load_manifest',lambda path,approval,**kw:original(path,approval,check_pid=False))
    monkeypatch.setattr(cleanup_tool,'control_identifier',lambda data:documents.manifest['system_identifier'])
    monkeypatch.setattr(cleanup_tool,'listeners',lambda:[['TCP','127.0.0.1:5434','0.0.0.0:0','LISTENING','55555']])
    delete=Mock(side_effect=AssertionError('must not delete'))
    monkeypatch.setattr(cleanup_tool.shutil,'rmtree',delete)
    with pytest.raises(RuntimeError,match='shutdown not confirmed'): cleanup_tool.cleanup(documents.approval_path)
    delete.assert_not_called()


def test_read_only_verification_approval_cannot_authorize_migrations(documents,monkeypatch):
    d=documents
    d.approval['operations']=['verify']
    d.approval_path.write_text(json.dumps(d.approval))
    connection=connection_for(d)
    cfg=SimpleNamespace(attributes={'py11_isolation_manifest':str(d.manifest_path),'py11_operator_approval':str(d.approval_path)})
    with pytest.raises(RuntimeError,match='operation not approved'): guard.migration_connection(cfg,connection)
    connection.execute.assert_not_called()


def test_cleanup_preserves_unrecorded_personal_files(documents,monkeypatch):
    d=documents
    (d.root/'personal.txt').write_text('Synthetic personal file; not owned by the launcher')
    original=guard.load_manifest
    monkeypatch.setattr(cleanup_tool,'load_manifest',lambda path,approval,**kw:original(path,approval,check_pid=False))
    launch=Mock(side_effect=AssertionError('must not stop'))
    monkeypatch.setattr(cleanup_tool,'run',launch)
    with pytest.raises(RuntimeError,match='unrecorded resource'): cleanup_tool.cleanup(d.approval_path)
    assert (d.root/'personal.txt').exists()
    launch.assert_not_called()


def test_setup_rejects_occupied_port_before_launch_or_credentials(documents,monkeypatch):
    d=documents
    # All preexisting synthetic marker files are left untouched; simulate only the preflight existence check.
    original=Path.exists
    monkeypatch.setattr(Path,'exists',lambda self:False if self==d.root else original(self))
    monkeypatch.setattr(setup_tool,'listeners',lambda:[['TCP','127.0.0.1:5434','0.0.0.0:0','LISTENING','55555']])
    launch=Mock(side_effect=AssertionError('must not launch'))
    monkeypatch.setattr(setup_tool,'run',launch)
    with pytest.raises(RuntimeError,match='port occupied'): setup_tool.setup(d.approval_path)
    launch.assert_not_called()


def test_cleanup_never_stops_server_with_mismatched_live_sql_identity(documents,monkeypatch):
    d=documents
    (d.root/'data').mkdir()
    (d.root/'data'/'postmaster.pid').write_text('synthetic fixture only')
    original=guard.load_manifest
    monkeypatch.setattr(cleanup_tool,'load_manifest',lambda path,approval,**kw:original(path,approval,check_pid=False))
    monkeypatch.setattr(cleanup_tool,'control_identifier',lambda data:d.manifest['system_identifier'])
    monkeypatch.setattr(cleanup_tool,'listeners',lambda:[['TCP','127.0.0.1:5434','0.0.0.0:0','LISTENING',str(d.manifest['postmaster_pid'])]])
    def wrong(*args): raise RuntimeError('STOP: live cluster mismatch')
    monkeypatch.setattr(verify_tool,'verified_engine',wrong)
    launch=Mock(side_effect=AssertionError('must not stop'))
    monkeypatch.setattr(cleanup_tool,'run',launch)
    with pytest.raises(RuntimeError,match='live cluster mismatch'): cleanup_tool.cleanup(d.approval_path)
    launch.assert_not_called()


def test_missing_manifest_never_opens_database_connection(documents,monkeypatch):
    documents.manifest_path.unlink()
    create=Mock(side_effect=AssertionError('must not create engine'))
    monkeypatch.setattr(verify_tool.sa,'create_engine',create)
    with pytest.raises(FileNotFoundError): verify_tool.verified_engine(documents.approval_path,'verify')
    create.assert_not_called()


def test_runtime_route_refuses_shared_target_before_sql(documents,monkeypatch):
    d=documents
    original=guard.load_manifest
    monkeypatch.setattr(guard,'load_manifest',lambda path,approval:original(path,approval,check_pid=False))
    engine=Mock()
    connection=connection_for(d)
    connection.engine.url=connection.engine.url.set(username=guard.RUNTIME,port=5432,database='healthcare_dispute_db_1')
    engine.url=connection.engine.url
    engine.dialect.name='postgresql'
    engine.connect.return_value.__enter__=Mock(return_value=connection)
    engine.connect.return_value.__exit__=Mock(return_value=False)
    route=guard.test_db_dependency(engine,d.manifest_path,d.approval_path)
    with pytest.raises(RuntimeError,match='unapproved connection'): next(route())
    engine.connect.assert_not_called()
    connection.execute.assert_not_called()


@pytest.mark.parametrize('existing',['table','schema','role'])
def test_provisioning_refuses_existing_resources_without_ddl(documents,monkeypatch,existing):
    from app.modules.payer_preidr.py07_canonical_models import CanonicalBase
    connection=Mock()
    connection.execute.return_value.all.return_value=['existing-role'] if existing=='role' else []
    engine=Mock()
    engine.begin.return_value.__enter__=Mock(return_value=connection)
    engine.begin.return_value.__exit__=Mock(return_value=False)
    monkeypatch.setattr(verify_tool,'verified_engine',lambda *args,**kw:(engine,Mock()))
    inspector=Mock()
    inspector.get_table_names.return_value=['existing-table'] if existing=='table' else []
    inspector.get_schema_names.return_value=['public','pre_idr_payer'] if existing=='schema' else ['public']
    monkeypatch.setattr(verify_tool.sa,'inspect',lambda *args:inspector)
    ddl=Mock(side_effect=AssertionError('must not create tables'))
    monkeypatch.setattr(CanonicalBase.metadata,'create_all',ddl)
    with pytest.raises(RuntimeError,match='already exist|not empty'): verify_tool.provision(documents.approval_path)
    ddl.assert_not_called()
    connection.exec_driver_sql.assert_not_called()
