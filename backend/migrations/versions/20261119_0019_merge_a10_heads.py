"""Merge 5139a06974a1 and 20261119_0018 heads.

Revision ID: 20261119_0019
Revises: 5139a06974a1, 20261119_0018
Create Date: 2026-11-23 13:40:00.000000

Reconciles the A10 review persistence migration (20261119_0018)
with the document checksum unique index migration (5139a06974a1)
to unify the migration history into a single head.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "20261119_0019"
down_revision: Union[str, Sequence[str], None] = ("5139a06974a1", "20261119_0018")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass

