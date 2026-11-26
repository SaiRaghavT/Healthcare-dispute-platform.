"""A12 entry point for the shared financial consolidation service."""

from backend.app.modules.provider_preidr.services.A12_financial_analysis.service import (
    FinancialConsolidationBlocked,
    consolidate_financials,
)

__all__ = ["FinancialConsolidationBlocked", "consolidate_financials"]
