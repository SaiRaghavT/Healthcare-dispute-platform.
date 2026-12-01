"""Future operator-invoked setup. Never run/import for application startup."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
from uuid import uuid4

import psycopg
from scripts.py11_stage5c_common import (
    BIN, HOST, PORT, DATABASE, BOOTSTRAP, Manifest, load_approval, require, root_path, safe_path,
)


def run(args, **kw):
    return subprocess.run([str(item) for item in args], check=True, timeout=60,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), **kw)


def exclusive_json(path, value):
    with Path(path).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2)


def control_identifier(data):
    result = run([BIN/'pg_controldata.exe', '-D', data], capture_output=True, text=True)
    match = re.search(r'Database system identifier:\s+(\d+)', result.stdout)
    require(match is not None, 'could not read isolated control identifier')
    return match.group(1)


def listeners():
    result = run(['netstat', '-ano'], capture_output=True, text=True)
    return [line.split() for line in result.stdout.splitlines()
            if len(line.split()) >= 5 and line.split()[0] == 'TCP'
            and line.split()[3] == 'LISTENING' and line.split()[1].endswith(':'+str(PORT))]


def setup(approval_path):
    from scripts.py11_stage5c_verify import reject_pg_environment
    reject_pg_environment()
    approval = load_approval(approval_path, 'setup')
    require(not os.environ.get('PG_RESTRICT_EXEC'), 'restricted-token bypass flag is forbidden')
    root = safe_path(root_path(), root_path())
    require(not root.exists(), 'target root already exists; never overwrite')
    require(not listeners(), 'test port occupied; never stop its owner')
    version = run([BIN/'postgres.exe', '--version'], capture_output=True, text=True).stdout.strip()
    require(version == 'postgres (PostgreSQL) 18.6', 'PostgreSQL 18.6 is required')
    with socket.socket() as probe:
        probe.bind((HOST, PORT))
    root.parent.mkdir(exist_ok=True)
    root.mkdir(exist_ok=False)
    # Restrict only this newly created directory before writing any credentials.
    principal = run(['whoami.exe'], capture_output=True, text=True).stdout.strip()
    require(bool(principal), 'operator identity unavailable')
    run(['icacls.exe', root, '/inheritance:r', '/grant:r', principal+':(OI)(CI)F', 'SYSTEM:(OI)(CI)F'],
        capture_output=True, text=True)
    run_id = uuid4()
    exclusive_json(root/'created_this_run.json', {'stage':'PY11-5C', 'run_id':str(run_id), 'root':str(root),
                   'approval_reference':approval.reference})
    password = secrets.token_urlsafe(48)
    with (root/'bootstrap.pw').open('x', encoding='ascii') as stream:
        stream.write(password+'\n')
    data = root/'data'
    # Failure retains logs and stops. No retry via an alternate launcher or token policy.
    with (root/'initdb.log').open('x') as log:
        run([BIN/'initdb.exe','-D',data,'-U',BOOTSTRAP,'--auth=scram-sha-256',
             '--pwfile='+str(root/'bootstrap.pw'),'--no-locale','-E','UTF8'], stdout=log, stderr=subprocess.STDOUT)
    with (root/'startup.log').open('x') as log:
        run([BIN/'pg_ctl.exe','-D',data,'-l',root/'server.log','-o',f'-h {HOST} -p {PORT}',
             '-w','-t','30','start'], stdout=log, stderr=subprocess.STDOUT)
    identifier = control_identifier(data)
    pid = (data/'postmaster.pid').read_text().splitlines()
    require(len(pid) >= 4 and pid[3] == str(PORT), 'isolated PID file port mismatch')
    safe_path(pid[1], data)
    require(identifier != approval.shared.system_identifier and int(pid[0]) != approval.shared.postmaster_pid,
            'shared cluster identity/process detected')
    require(any(row[4] == pid[0] for row in listeners()), 'listener PID does not match isolated postmaster')
    args = dict(host=HOST, port=PORT, user=BOOTSTRAP, password=password, connect_timeout=5)
    with psycopg.connect(**args, dbname='postgres', autocommit=True) as connection:
        row = connection.execute("""SELECT current_database(),host(inet_server_addr()),inet_server_port(),
            current_setting('data_directory'),system_identifier::text,current_setting('server_version_num'),
            pg_postmaster_start_time() FROM pg_control_system()""").fetchone()
        require(tuple(row[:3]) == ('postgres',HOST,PORT) and row[4] == identifier and row[5] == '180006',
                'bootstrap SQL identity mismatch; no database creation')
        safe_path(row[3], data)
        # Constant identifier; this connection has already been independently verified.
        connection.execute('CREATE DATABASE py11_stage5c_test')
    manifest = Manifest(stage='PY11-5C', run_id=run_id, approval_reference=approval.reference,
        created_at=datetime.now(timezone.utc), root=str(root), data_directory=str(data), host=HOST, port=PORT,
        database=DATABASE, system_identifier=identifier, postmaster_pid=int(pid[0]), postmaster_started_at=row[6],
        server_version_num='180006', shared=approval.shared)
    from sqlalchemy import URL, create_engine
    from scripts.py11_stage5c_common import verify_connection
    engine = create_engine(URL.create('postgresql+psycopg', username=BOOTSTRAP, password=password,
                           host=HOST, port=PORT, database=DATABASE), hide_parameters=True)
    try:
        with engine.connect() as connection:
            verify_connection(connection, manifest, user=BOOTSTRAP)
        exclusive_json(root/'isolation.json', manifest.model_dump(mode='json'))
    finally:
        engine.dispose()
    print('PY11 isolation manifest created; no migrations applied')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--approval', required=True)
    setup(parser.parse_args().approval)
