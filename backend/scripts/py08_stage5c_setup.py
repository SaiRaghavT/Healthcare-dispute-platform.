"""Explicitly approved Stage 5C setup only; never imported by the application."""
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess

import psycopg


BIN = Path(r"C:\Program Files\PostgreSQL\18\bin")
ROOT = Path(os.environ["LOCALAPPDATA"]) / "PY08" / "Stage5C"
DATA = ROOT / "data"
SHARED = Path(r"C:\Program Files\PostgreSQL\18\data")
SHARED_ID = "7681624301447879204"  # Operator-provided read-only pgAdmin evidence.


def main():
    assert ROOT.resolve() == ROOT.absolute() and SHARED not in ROOT.parents
    assert not ROOT.exists(), "STOP: approved directory already exists"
    assert os.environ.get("PG_RESTRICT_EXEC") != "1", "STOP: token bypass flag is forbidden"
    listing = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, check=True).stdout
    for row in listing.splitlines():
        fields = row.split()
        if len(fields) >= 5 and fields[0] == "TCP" and fields[3] == "LISTENING" and fields[1].endswith(":5433"):
            raise RuntimeError("STOP: approved port is occupied")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 5433))
    ROOT.mkdir(parents=True, exist_ok=False)
    (ROOT / "created_this_run.json").write_text(json.dumps({"root": str(ROOT), "data": str(DATA),
        "port": 5433, "shared_identifier": SHARED_ID}))
    password = secrets.token_urlsafe(48)
    password_file = ROOT / "bootstrap.pw"
    password_file.write_text(password + "\n", encoding="ascii")
    flags = subprocess.CREATE_NO_WINDOW
    result = subprocess.run([str(BIN / "initdb.exe"), "-D", str(DATA), "-U", "py08_test_bootstrap",
        "--auth=scram-sha-256", "--pwfile=" + str(password_file), "--no-locale", "-E", "UTF8"],
        capture_output=True, text=True, timeout=60, creationflags=flags)
    (ROOT / "initdb.log").write_text(result.stdout + result.stderr)
    print("INITDB_EXIT", result.returncode, flush=True)
    if result.returncode:
        print(result.stdout + result.stderr, flush=True)
        raise RuntimeError("STOP: initialization failed")
    with (ROOT / "startup.log").open("w") as stream:
        result = subprocess.run([str(BIN / "pg_ctl.exe"), "-D", str(DATA), "-l", str(ROOT / "server.log"),
            "-o", "-h 127.0.0.1 -p 5433", "-w", "-t", "30", "start"], stdout=stream,
            stderr=subprocess.STDOUT, timeout=45, creationflags=flags)
    print("STARTUP_EXIT", result.returncode, flush=True)
    print((ROOT / "startup.log").read_text(errors="replace"), flush=True)
    if result.returncode:
        if (ROOT / "server.log").exists():
            print((ROOT / "server.log").read_text(errors="replace")[-3000:], flush=True)
        raise RuntimeError("STOP: startup failed; no database or migrations attempted")
    control = subprocess.run([str(BIN / "pg_controldata.exe"), "-D", str(DATA)],
        capture_output=True, text=True, check=True).stdout
    identifier = re.search(r"Database system identifier:\s+(\d+)", control).group(1)
    assert identifier != SHARED_ID, "STOP: cluster identifiers are not distinct"
    pid = (DATA / "postmaster.pid").read_text().splitlines()
    assert pid[3] == "5433" and Path(pid[1]).resolve() == DATA.resolve() and pid[0] != "9064"
    connection = dict(host="127.0.0.1", port=5433, user="py08_test_bootstrap", password=password)
    with psycopg.connect(**connection, dbname="postgres", autocommit=True) as conn:
        row = conn.execute("SELECT current_database(),host(inet_server_addr()),inet_server_port(),"
            "current_setting('data_directory'),system_identifier::text,current_setting('server_version_num') "
            "FROM pg_control_system()").fetchone()
        assert row[:3] == ("postgres", "127.0.0.1", 5433)
        assert Path(row[3]).resolve() == DATA.resolve() and row[4] == identifier and row[5] == "180006"
        conn.execute("CREATE DATABASE py08_stage5c_test")
    with psycopg.connect(**connection, dbname="py08_stage5c_test") as conn:
        row = conn.execute("SELECT current_database(),host(inet_server_addr()),inet_server_port(),"
            "current_setting('data_directory'),system_identifier::text FROM pg_control_system()").fetchone()
        assert row[:3] == ("py08_stage5c_test", "127.0.0.1", 5433)
        assert Path(row[3]).resolve() == DATA.resolve() and row[4] == identifier
    manifest = dict(root=str(ROOT), data_directory=str(DATA), host="127.0.0.1", port=5433,
        database="py08_stage5c_test", system_identifier=identifier, postmaster_pid=int(pid[0]),
        shared_identifier=SHARED_ID, shared_data_directory=str(SHARED), shared_pid=9064,
        bootstrap_user="py08_test_bootstrap", bootstrap_password_file=str(password_file))
    (ROOT / "isolation.json").write_text(json.dumps(manifest, indent=2))
    print("ISOLATION_PASS", json.dumps({key: manifest[key] for key in
        ("host", "port", "database", "data_directory", "system_identifier", "postmaster_pid", "shared_identifier")}), flush=True)


if __name__ == "__main__":
    main()
