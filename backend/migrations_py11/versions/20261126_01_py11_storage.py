"""Add eight PY-11 tables only; canonical and other agent tables are untouched."""
from alembic import op
import sqlalchemy as sa

revision = '20261126_01_py11_storage'
down_revision = None
branch_labels = None
depends_on = None

TABLES = ('py11_access_grants', 'py11_assessments', 'py11_scope_members', 'py11_assessment_heads',
          'py11_reviews', 'py11_review_revisions', 'py11_audit_events', 'py11_idempotency')
IMMUTABLE = ('py11_assessments', 'py11_scope_members', 'py11_review_revisions', 'py11_audit_events', 'py11_idempotency')


def upgrade():
    pg = op.get_bind().dialect.name == 'postgresql'
    schema, prefix, parent = ('pre_idr_payer', 'pre_idr_payer.', 'public.') if pg else (None, '', '')
    if not op.get_context().as_sql:
        inspector = sa.inspect(op.get_bind())
        if not {'dispute_case', 'dispute_claim', 'dispute_line_item'} <= set(inspector.get_table_names(schema='public' if pg else None)):
            raise RuntimeError('Existing canonical parents are required; PY-11 never creates them.')
        if set(TABLES) & set(inspector.get_table_names(schema=schema)):
            raise RuntimeError('Existing PY-11 objects require explicit migration history review.')
    if pg:
        op.execute('CREATE SCHEMA IF NOT EXISTS pre_idr_payer')

    def c(name, type_, **kw):
        return sa.Column(name, type_, nullable=False, **kw)

    def dispute_fk():
        return sa.ForeignKeyConstraint(['dispute_id'], [parent+'dispute_case.dispute_id'])

    def member_fks():
        return [sa.ForeignKeyConstraint(['claim_id', 'dispute_id'], [parent+'dispute_claim.dispute_claim_id', parent+'dispute_claim.dispute_id']),
                sa.ForeignKeyConstraint(['line_id', 'dispute_id'], [parent+'dispute_line_item.line_item_id', parent+'dispute_line_item.dispute_id'])]

    def assessment_fk():
        return sa.ForeignKeyConstraint(['assessment_id', 'dispute_id', 'scope_key'],
            [prefix+'py11_assessments.id', prefix+'py11_assessments.dispute_id', prefix+'py11_assessments.scope_key'])

    op.create_table('py11_access_grants', c('subject_reference', sa.String(180), primary_key=True),
        c('dispute_id', sa.Uuid(), primary_key=True), c('member_key', sa.String(64), primary_key=True),
        c('permission', sa.String(60), primary_key=True), c('claim_id', sa.Uuid()), c('line_id', sa.Uuid()),
        sa.Column('cycle_id', sa.String(256)), c('role', sa.String(40)), c('policy_reference', sa.String(180)),
        c('valid_until', sa.DateTime(timezone=True)), c('active', sa.Boolean()), dispute_fk(), *member_fks(), schema=schema)
    op.create_table('py11_assessments', c('id', sa.Uuid(), primary_key=True), c('dispute_id', sa.Uuid()),
        c('scope_key', sa.String(64)), c('revision', sa.Integer()), c('actor_reference', sa.String(180)),
        c('created_at', sa.DateTime(timezone=True)), c('assessment_digest', sa.String(64)),
        c('response_snapshot', sa.Text()), c('governance_snapshot', sa.Text()), c('runtime_digest', sa.String(64)), c('evidence_snapshot', sa.Text()),
        dispute_fk(), sa.UniqueConstraint('id', 'dispute_id', 'scope_key', name='uq_py11_assessment_scope'),
        sa.CheckConstraint('revision > 0', name='ck_py11_assessment_revision'), schema=schema)
    op.create_index('ix_py11_assessment_scope', 'py11_assessments', ['dispute_id', 'scope_key', 'created_at'], schema=schema)
    op.create_table('py11_scope_members', c('assessment_id', sa.Uuid(), primary_key=True), c('line_id', sa.Uuid(), primary_key=True),
        c('dispute_id', sa.Uuid()), c('scope_key', sa.String(64)), c('claim_id', sa.Uuid()), sa.Column('cycle_id', sa.String(256)),
        assessment_fk(), *member_fks(), schema=schema)
    op.create_table('py11_assessment_heads', c('dispute_id', sa.Uuid(), primary_key=True), c('scope_key', sa.String(64), primary_key=True),
        c('assessment_id', sa.Uuid()), c('assessment_digest', sa.String(64)), c('revision', sa.Integer()), assessment_fk(),
        sa.CheckConstraint('revision > 0', name='ck_py11_head_revision'), schema=schema)
    op.create_table('py11_reviews', c('id', sa.Uuid(), primary_key=True), c('assessment_id', sa.Uuid()), c('dispute_id', sa.Uuid()),
        c('scope_key', sa.String(64)), c('assessment_digest', sa.String(64)), c('revision', sa.Integer()), c('state', sa.String(40)),
        c('package_digest', sa.String(64)), assessment_fk(), sa.UniqueConstraint('assessment_id', name='uq_py11_review_assessment'),
        sa.CheckConstraint('revision >= 0', name='ck_py11_review_revision'), schema=schema)
    op.create_table('py11_review_revisions', c('review_id', sa.Uuid(), primary_key=True), c('revision', sa.Integer(), primary_key=True),
        c('package_snapshot', sa.Text()), c('package_digest', sa.String(64)),
        sa.ForeignKeyConstraint(['review_id'], [prefix+'py11_reviews.id']), schema=schema)
    op.create_table('py11_audit_events', c('id', sa.Uuid(), primary_key=True), c('assessment_id', sa.Uuid()),
        sa.Column('review_id', sa.Uuid()), sa.Column('revision', sa.Integer()), c('actor_reference', sa.String(180)),
        c('operation', sa.String(60)), c('occurred_at', sa.DateTime(timezone=True)),
        c('payload_snapshot', sa.Text()), c('payload_digest', sa.String(64)),
        sa.ForeignKeyConstraint(['assessment_id'], [prefix+'py11_assessments.id']),
        sa.ForeignKeyConstraint(['review_id'], [prefix+'py11_reviews.id']),
        sa.UniqueConstraint('review_id', 'revision', name='uq_py11_audit_revision'), schema=schema)
    op.create_table('py11_idempotency', c('actor_reference', sa.String(180), primary_key=True),
        c('operation', sa.String(60), primary_key=True), c('request_key', sa.String(128), primary_key=True), c('dispute_id', sa.Uuid()),
        c('request_digest', sa.String(64)), c('response_snapshot', sa.Text()), dispute_fk(), schema=schema)
    if pg:
        op.execute("""CREATE FUNCTION pre_idr_payer.py11_validate_member() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
              IF NOT EXISTS (SELECT FROM public.dispute_line_item l WHERE l.line_item_id=NEW.line_id
                  AND l.dispute_claim_id=NEW.claim_id AND l.dispute_id=NEW.dispute_id) THEN
                RAISE EXCEPTION 'PY11 canonical member ownership mismatch';
              END IF;
              RETURN NEW;
            END $$""")
        for table in ('py11_access_grants', 'py11_scope_members'):
            op.execute(f'CREATE TRIGGER {table}_owner BEFORE INSERT OR UPDATE ON pre_idr_payer.{table} FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py11_validate_member()')
        op.execute("""CREATE FUNCTION pre_idr_payer.py11_immutable_row() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'PY11 immutable record'; END $$""")
        for table in IMMUTABLE:
            op.execute(f'CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON pre_idr_payer.{table} FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py11_immutable_row()')
            op.execute(f'CREATE TRIGGER {table}_no_truncate BEFORE TRUNCATE ON pre_idr_payer.{table} FOR EACH STATEMENT EXECUTE FUNCTION pre_idr_payer.py11_immutable_row()')
        op.execute("""CREATE FUNCTION pre_idr_payer.py11_lock_grant_change() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE identifier uuid;
            BEGIN
              FOR identifier IN SELECT DISTINCT value FROM unnest(ARRAY[
                CASE WHEN TG_OP<>'INSERT' THEN OLD.dispute_id END,
                CASE WHEN TG_OP<>'DELETE' THEN NEW.dispute_id END]) value WHERE value IS NOT NULL ORDER BY value LOOP
                PERFORM pg_advisory_xact_lock(hashtextextended('py11/dispute/'||identifier::text,0));
              END LOOP;
              IF TG_OP='DELETE' THEN RETURN OLD; END IF; RETURN NEW;
            END $$""")
        op.execute('CREATE TRIGGER py11_access_grants_lock BEFORE INSERT OR UPDATE OR DELETE ON pre_idr_payer.py11_access_grants FOR EACH ROW EXECUTE FUNCTION pre_idr_payer.py11_lock_grant_change()')
        op.execute("""CREATE FUNCTION pre_idr_payer.py11_no_grant_truncate() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'PY11 grants must be revoked under dispute locks'; END $$""")
        op.execute('CREATE TRIGGER py11_access_grants_no_truncate BEFORE TRUNCATE ON pre_idr_payer.py11_access_grants FOR EACH STATEMENT EXECUTE FUNCTION pre_idr_payer.py11_no_grant_truncate()')
    else:
        for table in ('py11_access_grants', 'py11_scope_members'):
            for action in ('INSERT', 'UPDATE'):
                op.execute(f"""CREATE TRIGGER {table}_owner_{action.lower()} BEFORE {action} ON {table}
                    WHEN NOT EXISTS (SELECT 1 FROM dispute_line_item l WHERE l.line_item_id=NEW.line_id
                      AND l.dispute_claim_id=NEW.claim_id AND l.dispute_id=NEW.dispute_id)
                    BEGIN SELECT RAISE(ABORT,'PY11 canonical member ownership mismatch'); END""")
        for table in IMMUTABLE:
            for action in ('UPDATE', 'DELETE'):
                op.execute(f"CREATE TRIGGER {table}_{action.lower()} BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'PY11 immutable record'); END")


def downgrade():
    pg = op.get_bind().dialect.name == 'postgresql'
    for table in reversed(TABLES):
        op.drop_table(table, schema='pre_idr_payer' if pg else None)
    if pg:
        op.execute('DROP FUNCTION pre_idr_payer.py11_no_grant_truncate()')
        op.execute('DROP FUNCTION pre_idr_payer.py11_lock_grant_change()')
        op.execute('DROP FUNCTION pre_idr_payer.py11_immutable_row()')
        op.execute('DROP FUNCTION pre_idr_payer.py11_validate_member()')
