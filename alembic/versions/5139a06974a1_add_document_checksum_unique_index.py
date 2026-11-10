from alembic import op

revision = "5139a06974a1"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_document_org_checksum",
        "document",
        ["organization_id", "content_sha256"],
        unique=True,
        postgresql_where=op.f("content_sha256 IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_document_org_checksum",
        table_name="document",
    )