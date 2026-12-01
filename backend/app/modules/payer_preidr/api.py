import uuid
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .db import get_db
from .models import Dispute
from .schemas import DisputeCreate, DisputeOut, Page

router = APIRouter(prefix="/api/v1", tags=["payer-preidr"])


@router.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(select(1))
        return {"status": "ok", "database": "connected"}
    except Exception:
        return {"status": "degraded", "database": "unavailable"}


@router.get("/disputes", response_model=Page)
def list_disputes(q: str | None = None, status_filter: str | None = Query(None, alias="status"),
                  priority: str | None = None, provider: str | None = None,
                  service_date_from: date | None = None, service_date_to: date | None = None,
                  sort: str = "created_at", order: str = "desc", page: int = Query(1, ge=1),
                  page_size: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)):
    query = select(Dispute)
    if q: query = query.where(or_(Dispute.reference.ilike(f"%{q}%"), Dispute.claim_number.ilike(f"%{q}%")))
    if status_filter: query = query.where(Dispute.status == status_filter)
    if priority: query = query.where(Dispute.priority == priority)
    if provider: query = query.where(Dispute.provider.ilike(f"%{provider}%"))
    if service_date_from: query = query.where(Dispute.service_date >= service_date_from)
    if service_date_to: query = query.where(Dispute.service_date <= service_date_to)
    allowed_sort = {"created_at": Dispute.created_at, "disputed_amount": Dispute.disputed_amount, "service_date": Dispute.service_date}
    column = allowed_sort.get(sort, Dispute.created_at)
    query = query.order_by(column.asc() if order == "asc" else column.desc())
    total = db.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    items = db.scalars(query.offset((page - 1) * page_size).limit(page_size)).all()
    return Page(items=items, total=total, page=page, page_size=page_size)


@router.get("/disputes/{dispute_id}", response_model=DisputeOut)
def get_dispute(dispute_id: uuid.UUID, db: Session = Depends(get_db)):
    item = db.get(Dispute, dispute_id)
    if not item: raise HTTPException(status_code=404, detail="Dispute not found")
    return item


@router.post("/disputes", response_model=DisputeOut, status_code=status.HTTP_201_CREATED)
def create_dispute(payload: DisputeCreate, db: Session = Depends(get_db)):
    item = Dispute(**payload.model_dump(), reference=f"PIDR-{uuid.uuid4().hex[:8].upper()}",
                    status="Intake", eligibility_status="Pending review", priority="Medium", analyst="Unassigned")
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.get("/disputes/{dispute_id}/claims")
def dispute_claims(dispute_id: uuid.UUID, db: Session = Depends(get_db)):
    item = db.get(Dispute, dispute_id)
    if not item: raise HTTPException(404, "Dispute not found")
    return {"dispute_id": str(item.id), "claim_number": item.claim_number, "service_date": item.service_date, "line_items": []}


@router.get("/disputes/{dispute_id}/financials")
def dispute_financials(dispute_id: uuid.UUID, db: Session = Depends(get_db)):
    item = db.get(Dispute, dispute_id)
    if not item: raise HTTPException(404, "Dispute not found")
    return {"dispute_id": str(item.id), "billed_amount": item.billed_amount, "paid_amount": item.paid_amount,
            "disputed_amount": item.disputed_amount, "qpa": item.qpa, "qpa_variance": (item.disputed_amount - item.qpa) if item.qpa is not None else None}


@router.get("/dashboard/summary")
def dashboard_summary(db: Session = Depends(get_db)):
    rows = db.scalars(select(Dispute)).all()
    amount = sum((row.disputed_amount for row in rows), Decimal("0"))
    return {"total_disputes": len(rows), "open_disputes": sum(row.status not in {"Closed", "Resolved"} for row in rows),
            "pending_eligibility_review": sum(row.eligibility_status == "Pending review" for row in rows),
            "open_negotiations": sum(row.status == "Open negotiation" for row in rows),
            "total_disputed_amount": amount, "estimated_financial_exposure": amount,
            "status_distribution": [{"status": label, "count": sum(r.status == label for r in rows),
                                     "disputed_amount": sum((r.disputed_amount for r in rows if r.status == label), Decimal("0"))}
                                    for label in sorted({r.status for r in rows})]}


@router.get("/dashboard/recent-disputes", response_model=list[DisputeOut])
def recent_disputes(db: Session = Depends(get_db)):
    return db.scalars(select(Dispute).order_by(Dispute.created_at.desc()).limit(8)).all()


@router.get("/dashboard/deadlines")
def deadlines(db: Session = Depends(get_db)):
    today = date.today()
    rows = db.scalars(select(Dispute).where(Dispute.deadline.is_not(None), Dispute.deadline >= today,
                                    Dispute.deadline <= today + timedelta(days=30)).order_by(Dispute.deadline).limit(10)).all()
    return [{"dispute_id": str(r.id), "reference": r.reference, "provider": r.provider, "deadline": r.deadline,
             "days_remaining": (r.deadline - today).days} for r in rows]
