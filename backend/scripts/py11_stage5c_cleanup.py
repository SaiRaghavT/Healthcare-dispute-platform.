"""Future explicit cleanup; no name-based process kills or shared-server SQL."""
import argparse
from pathlib import Path
import shutil

from scripts.py11_stage5c_common import BIN, load_approval, load_manifest, require, root_path, safe_path, check_tree
from scripts.py11_stage5c_setup import control_identifier, listeners, run


def cleanup(approval_path, *, retain=False):
    approval = load_approval(approval_path, 'cleanup')
    root = safe_path(root_path(), root_path())
    manifest = load_manifest(root/'isolation.json', approval, check_pid=False)
    data = safe_path(manifest.data_directory, root/'data')
    # Refuse directory junctions at every depth, including attacker-added children.
    check_tree(root)
    allowed={'data','created_this_run.json','isolation.json','bootstrap.pw','initdb.log','startup.log','server.log',
             'provisioned.json','py11_stage5c_migrator.pw','py11_stage5c_runtime.pw','py11_stage5c_grant_admin.pw'}
    require({path.name for path in root.iterdir()} <= allowed, 'unrecorded resource in test root; retain for review')
    require(control_identifier(data) == manifest.system_identifier, 'control identity differs; do not stop/delete')
    pid = data/'postmaster.pid'
    active = listeners()
    if pid.exists():
        load_manifest(root/'isolation.json', approval, check_pid=True)
        require(bool(active) and all(row[4] == str(manifest.postmaster_pid) for row in active), 'port/PID ownership mismatch')
        from scripts.py11_stage5c_verify import verified_engine
        engine, _ = verified_engine(approval_path,'cleanup')  # Verify live SQL identity before stopping this PID.
        engine.dispose()
        run([BIN/'pg_ctl.exe','-D',data,'-m','fast','-w','-t','30','stop'], capture_output=True, text=True)
    require(not pid.exists() and not listeners(), 'shutdown not confirmed; retain directory')
    if not retain:
        # Recheck immediately before the only recursive deletion. Root was absent
        # at setup, is exact, and is bound to this run's immutable creation marker.
        safe_path(root, root_path())
        load_manifest(root/'isolation.json', approval, check_pid=False)
        check_tree(root)
        shutil.rmtree(root)
    print('PY11 isolated cluster stopped; ' + ('directory retained' if retain else 'recorded test root removed'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--approval', required=True)
    parser.add_argument('--retain', action='store_true')
    args = parser.parse_args()
    cleanup(args.approval, retain=args.retain)
