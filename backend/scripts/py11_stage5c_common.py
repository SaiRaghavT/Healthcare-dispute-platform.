"""Shared, fail-closed PY-11 test guards. Importing this module performs no I/O."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import stat
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import MetaData, text
from sqlalchemy.schema import BLANK_SCHEMA

HOST, PORT, DATABASE = '127.0.0.1', 5434, 'py11_stage5c_test'
SHARED_ID = '7681624301447879204'
SHARED_DATA = Path('C:/Program Files/PostgreSQL/18/data')
BIN = Path('C:/Program Files/PostgreSQL/18/bin')
BOOTSTRAP, OWNER = 'py11_stage5c_bootstrap', 'py11_stage5c_owner'
MIGRATOR, RUNTIME, GRANT_ADMIN = ('py11_stage5c_' + name for name in ('migrator', 'runtime', 'grant_admin'))
ROLES = (BOOTSTRAP, OWNER, MIGRATOR, RUNTIME, GRANT_ADMIN)


def require(condition, message):
    if not condition:
        raise RuntimeError('STOP: ' + message)


def root_path():
    require(bool(os.environ.get('LOCALAPPDATA')), 'LOCALAPPDATA is required')
    return Path(os.environ['LOCALAPPDATA']) / 'PY11' / 'Stage5C'


def safe_path(path, expected):
    path, expected = Path(path), Path(expected)
    require(path.absolute() == expected.absolute(), 'unexpected path')
    for part in (path, *path.parents):
        if part.exists() or part.is_symlink():
            info = part.lstat()
            require(not stat.S_ISLNK(info.st_mode) and not getattr(info, 'st_file_attributes', 0) & 0x400,
                    'symlink/reparse point is forbidden')
    require(path.resolve() == expected.absolute(), 'resolved path mismatch')
    require(SHARED_DATA.resolve() != path.resolve() and SHARED_DATA.resolve() not in path.resolve().parents,
            'shared data directory is forbidden')
    return path


def check_tree(root):
    """Check each entry before descending; never traverse junctions/symlinks."""
    pending = [Path(root)]
    while pending:
        directory = pending.pop()
        safe_path(directory, directory.absolute())
        with os.scandir(directory) as entries:
            for entry in entries:
                child = safe_path(entry.path, Path(entry.path).absolute())
                if entry.is_dir(follow_symlinks=False):
                    pending.append(child)


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)


class SharedEvidence(Strict):
    database: Literal['healthcare_dispute_db_1']
    address: Literal['::1', '127.0.0.1']
    port: Literal[5432]
    data_directory: str
    system_identifier: Literal['7681624301447879204']
    postmaster_pid: int = Field(gt=0)
    captured_at: AwareDatetime

    @model_validator(mode='after')
    def directory(self):
        require(Path(self.data_directory).resolve() == SHARED_DATA.resolve(), 'shared directory evidence differs')
        return self


class Approval(Strict):
    stage: Literal['PY11-5C']
    reference: str = Field(min_length=1, max_length=256)
    approved_at: AwareDatetime
    operations: frozenset[Literal['setup', 'verify', 'provision', 'migrate', 'runtime', 'cycle', 'cleanup']]
    host: Literal['127.0.0.1']
    port: Literal[5434]
    database: Literal['py11_stage5c_test']
    data_directory: str
    shared: SharedEvidence


class Manifest(Strict):
    stage: Literal['PY11-5C']
    run_id: UUID
    approval_reference: str
    created_at: AwareDatetime
    root: str
    data_directory: str
    host: Literal['127.0.0.1']
    port: Literal[5434]
    database: Literal['py11_stage5c_test']
    system_identifier: str = Field(pattern=r'^\d{19,20}$')
    postmaster_pid: int = Field(gt=0)
    postmaster_started_at: AwareDatetime
    server_version_num: Literal['180006']
    shared: SharedEvidence

    @model_validator(mode='after')
    def isolated(self):
        require(self.system_identifier != self.shared.system_identifier, 'shared cluster identifier')
        require(self.postmaster_pid != self.shared.postmaster_pid, 'shared server process')
        return self


def read_json(path):
    require(Path(path).stat().st_size <= 65536, 'oversized identity document')
    return Path(path).read_text(encoding='utf-8')


def load_approval(path, operation, now=None):
    approval = Approval.model_validate_json(read_json(path))
    now = now or datetime.now(timezone.utc)
    require(operation in approval.operations, 'operation not approved')
    require(bool(approval.reference.strip()), 'blank approval reference')
    require(approval.approved_at <= now and approval.shared.captured_at <= now, 'future approval/evidence')
    require(now - approval.shared.captured_at <= timedelta(hours=24), 'refresh shared identity evidence (24-hour test safeguard)')
    safe_path(approval.data_directory, root_path() / 'data')
    return approval


def load_manifest(path, approval, *, check_pid=True):
    root = safe_path(root_path(), root_path())
    safe_path(path, root / 'isolation.json')
    manifest = Manifest.model_validate_json(read_json(path))
    safe_path(manifest.root, root)
    safe_path(manifest.data_directory, root / 'data')
    require(manifest.approval_reference == approval.reference and manifest.shared == approval.shared,
            'manifest/approval evidence mismatch')
    require(manifest.created_at >= approval.approved_at, 'manifest predates approval')
    marker_path = safe_path(root / 'created_this_run.json', root / 'created_this_run.json')
    marker = json.loads(read_json(marker_path))
    require(marker == {'stage': 'PY11-5C', 'run_id': str(manifest.run_id), 'root': str(root),
                       'approval_reference': approval.reference}, 'creation marker mismatch')
    if check_pid:
        pid_path = safe_path(root / 'data' / 'postmaster.pid', root / 'data' / 'postmaster.pid')
        pid = pid_path.read_text().splitlines()
        require(len(pid) >= 4 and pid[0] == str(manifest.postmaster_pid) and pid[3] == str(PORT), 'PID/port changed')
        safe_path(pid[1], root / 'data')
    return manifest


def verify_engine_target(engine, user):
    """Reject bad routing before opening a socket, independently of SQL identity."""
    url = engine.url
    require(engine.dialect.name == 'postgresql' and url.drivername == 'postgresql+psycopg', 'PostgreSQL psycopg connection required')
    require((url.host, url.port, url.database, url.username) == (HOST, PORT, DATABASE, user)
            and not url.query and user in ROLES, 'unapproved connection target/user/options')


def verify_connection(connection, manifest, *, user):
    """Validate URL before issuing even read-only SQL. No default engine fallback."""
    verify_engine_target(connection.engine,user)
    require(not connection.get_execution_options().get('schema_translate_map'), 'schema translation is forbidden on PostgreSQL')
    row = connection.execute(text("""SELECT current_database(), host(inet_server_addr()), inet_server_port(),
        current_setting('data_directory'), system_identifier::text, current_setting('server_version_num'),
        pg_postmaster_start_time(), current_user, session_user FROM pg_control_system()""")).one()
    require(tuple(row[:3]) == (DATABASE, HOST, PORT), 'live connection target mismatch')
    safe_path(row[3], Path(manifest.data_directory))
    require(row[4] == manifest.system_identifier and row[4] != SHARED_ID and row[5] == '180006', 'live cluster/version mismatch')
    require(row[6] == manifest.postmaster_started_at and row[8] == user
            and row[7] in ({MIGRATOR, OWNER} if user == MIGRATOR else {user}), 'server restart or session identity mismatch')


def migration_connection(config, supplied):
    require(supplied is not None, 'injected isolated SQLite connection or verified Stage 5C PostgreSQL path required')
    if supplied.dialect.name == 'sqlite':
        return supplied
    manifest_path = config.attributes.get('py11_isolation_manifest')
    approval_path = config.attributes.get('py11_operator_approval')
    require(isinstance(manifest_path, (str, Path)) and isinstance(approval_path, (str, Path)),
            'Stage 5C requires explicit manifest and operator approval paths')
    operation = config.attributes.get('py11_operation', 'migrate')
    require(operation in {'migrate', 'cycle'}, 'migration/cycle approval is required for Alembic PostgreSQL access')
    approval = load_approval(approval_path, operation)
    manifest = load_manifest(manifest_path, approval)
    verify_connection(supplied, manifest, user=MIGRATOR)
    return supplied


def verification_metadata(sqlite=False):
    from app.modules.payer_preidr.py07_canonical_models import CanonicalBase
    from app.modules.payer_preidr.py11_persistence_models import PY11Base
    metadata = MetaData()
    for base in (CanonicalBase, PY11Base):
        for table in base.metadata.sorted_tables:
            if sqlite:
                table.to_metadata(metadata, schema=None, referred_schema_fn=lambda *args: BLANK_SCHEMA)
            else:
                table.to_metadata(metadata)  # Preserve both public and pre_idr_payer identities.
    return metadata


def test_db_dependency(engine, manifest_path, approval_path):
    """Opt-in test override only; application database routing is untouched."""
    from sqlalchemy.orm import Session
    def dependency():
        from scripts.py11_stage5c_verify import reject_pg_environment
        reject_pg_environment()
        approval = load_approval(approval_path, 'runtime')
        manifest = load_manifest(manifest_path, approval)
        verify_engine_target(engine,RUNTIME)
        with engine.connect() as connection:
            verify_connection(connection, manifest, user=RUNTIME)
            connection.rollback()
            with Session(bind=connection, autoflush=False) as session:
                yield session
    return dependency
