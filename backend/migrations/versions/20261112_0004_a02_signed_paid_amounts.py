"""Allow signed payment evidence in immutable A02 analyses.

Revision ID: 20261112_0004
Revises: 20261111_0003
"""

from alembic import op


revision = "20261112_0004"
down_revision = "20261111_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL ROLE preidr_admin;")
    op.drop_constraint(
        "chk_claim_analysis_non_negative_amounts",
        "claim_analysis",
        schema="public",
        type_="check",
    )
    op.create_check_constraint(
        "chk_claim_analysis_non_negative_amounts",
        "claim_analysis",
        "(header_billed_amount IS NULL OR (header_billed_amount >= 0 AND header_billed_amount <> 'NaN'::numeric)) "
        "AND (header_allowed_amount IS NULL OR (header_allowed_amount >= 0 AND header_allowed_amount <> 'NaN'::numeric)) "
        "AND (header_paid_amount IS NULL OR header_paid_amount NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)) "
        "AND (line_total_billed_amount IS NULL OR (line_total_billed_amount >= 0 AND line_total_billed_amount <> 'NaN'::numeric)) "
        "AND (line_total_allowed_amount IS NULL OR (line_total_allowed_amount >= 0 AND line_total_allowed_amount <> 'NaN'::numeric)) "
        "AND (line_total_paid_amount IS NULL OR line_total_paid_amount NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)) "
        "AND (effective_billed_amount IS NULL OR (effective_billed_amount >= 0 AND effective_billed_amount <> 'NaN'::numeric)) "
        "AND (effective_allowed_amount IS NULL OR (effective_allowed_amount >= 0 AND effective_allowed_amount <> 'NaN'::numeric)) "
        "AND (effective_paid_amount IS NULL OR effective_paid_amount NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)) "
        "AND (total_disputed_amount IS NULL OR (total_disputed_amount >= 0 AND total_disputed_amount <> 'NaN'::numeric))",
        schema="public",
    )
    op.drop_constraint(
        "chk_claim_analysis_ratios",
        "claim_analysis",
        schema="public",
        type_="check",
    )
    op.create_check_constraint(
        "chk_claim_analysis_ratios",
        "claim_analysis",
        "(payment_ratio_billed IS NULL OR payment_ratio_billed NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)) "
        "AND (payment_ratio_allowed IS NULL OR payment_ratio_allowed NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric))",
        schema="public",
    )
    op.drop_constraint(
        "chk_claim_line_analysis_amounts",
        "claim_line_analysis",
        schema="public",
        type_="check",
    )
    op.create_check_constraint(
        "chk_claim_line_analysis_amounts",
        "claim_line_analysis",
        "(billed_amount IS NULL OR (billed_amount >= 0 AND billed_amount <> 'NaN'::numeric)) "
        "AND (allowed_amount IS NULL OR (allowed_amount >= 0 AND allowed_amount <> 'NaN'::numeric)) "
        "AND (paid_amount IS NULL OR paid_amount NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)) "
        "AND (disputed_amount IS NULL OR (disputed_amount >= 0 AND disputed_amount <> 'NaN'::numeric))",
        schema="public",
    )
    op.drop_constraint(
        "chk_claim_line_analysis_ratios",
        "claim_line_analysis",
        schema="public",
        type_="check",
    )
    op.create_check_constraint(
        "chk_claim_line_analysis_ratios",
        "claim_line_analysis",
        "(payment_ratio_billed IS NULL OR payment_ratio_billed NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric)) "
        "AND (payment_ratio_allowed IS NULL OR payment_ratio_allowed NOT IN ('NaN'::numeric, 'Infinity'::numeric, '-Infinity'::numeric))",
        schema="public",
    )
    op.execute("RESET ROLE;")


def downgrade() -> None:
    op.execute("SET LOCAL ROLE preidr_admin;")
    op.drop_constraint(
        "chk_claim_analysis_non_negative_amounts",
        "claim_analysis",
        schema="public",
        type_="check",
    )
    op.create_check_constraint(
        "chk_claim_analysis_non_negative_amounts",
        "claim_analysis",
        "(header_billed_amount IS NULL OR (header_billed_amount >= 0 AND header_billed_amount <> 'NaN'::numeric)) "
        "AND (header_allowed_amount IS NULL OR (header_allowed_amount >= 0 AND header_allowed_amount <> 'NaN'::numeric)) "
        "AND (header_paid_amount IS NULL OR (header_paid_amount >= 0 AND header_paid_amount <> 'NaN'::numeric)) "
        "AND (line_total_billed_amount IS NULL OR (line_total_billed_amount >= 0 AND line_total_billed_amount <> 'NaN'::numeric)) "
        "AND (line_total_allowed_amount IS NULL OR (line_total_allowed_amount >= 0 AND line_total_allowed_amount <> 'NaN'::numeric)) "
        "AND (line_total_paid_amount IS NULL OR (line_total_paid_amount >= 0 AND line_total_paid_amount <> 'NaN'::numeric)) "
        "AND (effective_billed_amount IS NULL OR (effective_billed_amount >= 0 AND effective_billed_amount <> 'NaN'::numeric)) "
        "AND (effective_allowed_amount IS NULL OR (effective_allowed_amount >= 0 AND effective_allowed_amount <> 'NaN'::numeric)) "
        "AND (effective_paid_amount IS NULL OR (effective_paid_amount >= 0 AND effective_paid_amount <> 'NaN'::numeric)) "
        "AND (total_disputed_amount IS NULL OR (total_disputed_amount >= 0 AND total_disputed_amount <> 'NaN'::numeric))",
        schema="public",
    )
    op.drop_constraint(
        "chk_claim_analysis_ratios",
        "claim_analysis",
        schema="public",
        type_="check",
    )
    op.create_check_constraint(
        "chk_claim_analysis_ratios",
        "claim_analysis",
        "(payment_ratio_billed IS NULL OR (payment_ratio_billed >= 0 AND payment_ratio_billed <> 'NaN'::numeric)) "
        "AND (payment_ratio_allowed IS NULL OR (payment_ratio_allowed >= 0 AND payment_ratio_allowed <> 'NaN'::numeric))",
        schema="public",
    )
    op.drop_constraint(
        "chk_claim_line_analysis_amounts",
        "claim_line_analysis",
        schema="public",
        type_="check",
    )
    op.create_check_constraint(
        "chk_claim_line_analysis_amounts",
        "claim_line_analysis",
        "(billed_amount IS NULL OR (billed_amount >= 0 AND billed_amount <> 'NaN'::numeric)) "
        "AND (allowed_amount IS NULL OR (allowed_amount >= 0 AND allowed_amount <> 'NaN'::numeric)) "
        "AND (paid_amount IS NULL OR (paid_amount >= 0 AND paid_amount <> 'NaN'::numeric)) "
        "AND (disputed_amount IS NULL OR (disputed_amount >= 0 AND disputed_amount <> 'NaN'::numeric))",
        schema="public",
    )
    op.drop_constraint(
        "chk_claim_line_analysis_ratios",
        "claim_line_analysis",
        schema="public",
        type_="check",
    )
    op.create_check_constraint(
        "chk_claim_line_analysis_ratios",
        "claim_line_analysis",
        "(payment_ratio_billed IS NULL OR (payment_ratio_billed >= 0 AND payment_ratio_billed <> 'NaN'::numeric)) "
        "AND (payment_ratio_allowed IS NULL OR (payment_ratio_allowed >= 0 AND payment_ratio_allowed <> 'NaN'::numeric))",
        schema="public",
    )
    op.execute("RESET ROLE;")
