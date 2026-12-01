"""PY-11 capabilities are independent of PY-07/PY-08 grants."""
from uuid import UUID
from sqlalchemy import select, text

from .py07_security import api_error, require_py07_subject, utc
from .py11_persistence_models import PY11AccessGrant
from .agents.py07_eligibility_pathway.governance_schemas import snapshot_digest

require_py11_subject = require_py07_subject
READ = {'assessment.read', 'review.read'}
ROLE_PERMISSIONS = {
    'ASSESSOR': READ | {'assessment.execute', 'review.create'},
    'REVIEWER': READ | {'review.create', 'review.start', 'review.observe', 'review.request_information', 'review.complete'},
    'SUPERVISOR': READ | {'assessment.execute', 'review.create', 'review.start', 'review.observe',
                          'review.request_information', 'review.complete', 'review.cancel'},
}


def member_key(member):
    return snapshot_digest((str(member.claim_id), str(member.line_id), member.negotiation_cycle_id))


def scope_key(scope):
    return snapshot_digest((str(scope.dispute_id), sorted(member_key(member) for member in scope.lines)))


def lock_dispute(session, dispute_id):
    dialect = session.get_bind().dialect.name
    if dialect == 'sqlite':
        session.execute(text('BEGIN IMMEDIATE'))
        return
    if dialect != 'postgresql':
        raise api_error(503, 'locking_unavailable', 'Unsupported PY-11 database.')
    if session.execute(text('SHOW transaction_isolation')).scalar() != 'read committed':
        raise api_error(503, 'locking_unavailable', 'PY-11 requires read committed isolation.')
    installed = session.execute(text("""SELECT EXISTS (
        SELECT FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace pn ON pn.oid=p.pronamespace
        WHERE n.nspname='pre_idr_payer' AND c.relname='py11_access_grants'
          AND t.tgname='py11_access_grants_lock' AND t.tgtype=31 AND t.tgenabled='O'
          AND pn.nspname='pre_idr_payer' AND p.proname='py11_lock_grant_change'
          AND NOT t.tgisinternal) AND current_setting('session_replication_role')='origin'""")).scalar()
    if not installed:
        raise api_error(503, 'locking_unavailable', 'Trusted PY-11 grant locking is unavailable.')
    session.execute(text("SET LOCAL lock_timeout='5s'"))
    session.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:key,0))'),
                    {'key': f'py11/dispute/{UUID(str(dispute_id))}'})


def authorize(session, subject, scope, permission, now, *, conceal=False, provider=None):
    for member in scope.lines:
        row = session.scalar(select(PY11AccessGrant).where(
            PY11AccessGrant.subject_reference == subject, PY11AccessGrant.dispute_id == scope.dispute_id,
            PY11AccessGrant.member_key == member_key(member), PY11AccessGrant.permission == permission
        ).execution_options(populate_existing=True))
        if (row is None or not row.active or utc(row.valid_until) <= now or not row.policy_reference.strip()
                or permission not in ROLE_PERMISSIONS.get(row.role, set())
                or (row.claim_id, row.line_id, row.cycle_id) != (member.claim_id, member.line_id, member.negotiation_cycle_id)):
            raise api_error(404 if conceal else 403, 'not_found' if conceal else 'permission_denied',
                            'Batching scope is unavailable or unauthorized.')
    if provider is not None:
        try:
            allowed = provider(session, subject, scope, permission, now)
        except Exception:
            raise api_error(503, 'authorization_unavailable', 'Trusted authorization is unavailable.') from None
        if allowed is not True:
            raise api_error(403, 'permission_denied', 'Trusted policy denied this operation.')
