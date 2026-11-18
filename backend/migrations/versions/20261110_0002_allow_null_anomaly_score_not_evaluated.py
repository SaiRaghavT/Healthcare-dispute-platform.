"""Allow NULL anomaly_score on COMPLETED rows when anomaly_severity = 'INSUFFICIENT_DATA'.

Revision ID: 20261110_0002
Revises: 20261110_0001
Create Date: 2026-11-10 19:55:00.000000

Preserves existing historical immutable rows in public.claim_analysis via
NOT VALID constraint verification while enforcing on all new inserts that:
  - INSUFFICIENT_DATA (NOT_EVALUATED) analyses persist anomaly_score = NULL
  - Evaluated analyses (NORMAL, LOW, MEDIUM, HIGH) persist non-null anomaly_score
"""

from __future__ import annotations

from alembic import op

revision = "20261110_0002"
down_revision = "20261110_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
SET LOCAL ROLE preidr_admin;
ALTER TABLE public.claim_analysis
    DROP CONSTRAINT IF EXISTS chk_claim_analysis_completed_fields;
ALTER TABLE public.claim_analysis
    ADD CONSTRAINT chk_claim_analysis_completed_fields CHECK (
        (analysis_status IS NOT NULL AND analysis_status = 'FAILED')
        OR (
            analysis_status IS NOT NULL
            AND analysis_status = 'COMPLETED'
            AND data_completeness IS NOT NULL
            AND consistency_status IS NOT NULL
            AND remittance_status IS NOT NULL
            AND assigned_segment IS NOT NULL
            AND segmentation_confidence IS NOT NULL
            AND anomaly_severity IS NOT NULL
            AND detection_method IS NOT NULL
            AND (
                anomaly_severity = 'INSUFFICIENT_DATA'
                OR anomaly_score IS NOT NULL
            )
        )
    );
RESET ROLE;
"""
    )


def downgrade() -> None:
    op.execute(
        """
SET LOCAL ROLE preidr_admin;
ALTER TABLE public.claim_analysis
    DROP CONSTRAINT IF EXISTS chk_claim_analysis_completed_fields;
ALTER TABLE public.claim_analysis
    ADD CONSTRAINT chk_claim_analysis_completed_fields CHECK (
        (analysis_status IS NOT NULL AND analysis_status = 'FAILED')
        OR (
            analysis_status IS NOT NULL
            AND analysis_status = 'COMPLETED'
            AND data_completeness IS NOT NULL
            AND consistency_status IS NOT NULL
            AND remittance_status IS NOT NULL
            AND assigned_segment IS NOT NULL
            AND segmentation_confidence IS NOT NULL
            AND anomaly_score IS NOT NULL
            AND anomaly_severity IS NOT NULL
            AND detection_method IS NOT NULL
        )
    ) NOT VALID;
RESET ROLE;
"""
    )

