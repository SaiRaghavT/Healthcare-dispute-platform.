"""Schema availability check shared by canonical registration and analysis."""
from fastapi import HTTPException
from sqlalchemy import text


def require_storage(db):
    deployed = db.execute(text("SELECT to_regclass('public.canonical_claim'), to_regclass('public.canonical_claim_analysis')")).one()
    if not all(deployed):
        raise HTTPException(503, "Dispute-independent registration requires migration 20261117_0012. No fallback registration was performed.")
    columns = db.execute(text("SELECT count(*) FROM information_schema.columns WHERE table_schema='public' AND table_name='canonical_claim' AND column_name IN ('registration_version','supersedes_canonical_claim_id','resource_version')")).scalar_one()
    if columns != 3:
        raise HTTPException(503, "Versioned canonical registration requires migration 20261117_0015.")
