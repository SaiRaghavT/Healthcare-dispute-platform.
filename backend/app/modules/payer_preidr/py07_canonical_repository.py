"""Canonical scope selection and facts; no legacy fallback or private-source reads."""
from uuid import UUID, NAMESPACE_URL, uuid5

from sqlalchemy import select

from .py07_canonical_models import CanonicalClaim, CanonicalLine, CanonicalOrganization, CanonicalDocument
from .py07_security import api_error
from .agents.py07_eligibility_pathway.fact_schemas import PreparationScope, SourceAdapterResult
from .agents.py07_eligibility_pathway.adapters import _observation


def scope_key(claim_id, line_id):
    return f"claim:{claim_id}/line:{line_id or '-'}"


def head_id(dispute_id, key):
    return uuid5(NAMESPACE_URL, f"py07/canonical/{dispute_id}/{key}")


def resolve_scope(session, dispute, claim_id=None, line_id=None, *, lock=False):
    query = select(CanonicalClaim).where(CanonicalClaim.dispute_id == dispute.id)
    if claim_id is not None:
        query = query.where(CanonicalClaim.dispute_claim_id == claim_id)
    # The service serializes PY-07 writes with an advisory transaction lock.
    # Keep the legacy keyword for trusted callers, but never lock source rows.
    claims = session.scalars(query.execution_options(populate_existing=True)).all()
    if not claims:
        raise api_error(422, "claim_scope_unavailable", "A claim belonging to this dispute is required.")
    if len(claims) != 1:
        raise api_error(409, "claim_scope_required", "Select an explicit claim for this dispute.")
    claim, line = claims[0], None
    if line_id is not None:
        query = select(CanonicalLine).where(CanonicalLine.line_item_id == line_id,
            CanonicalLine.dispute_claim_id == claim.dispute_claim_id,
            CanonicalLine.dispute_id == dispute.id)
        line = session.scalar(query.execution_options(populate_existing=True))
        if line is None:
            raise api_error(422, "line_scope_mismatch", "Selected line does not belong to this claim and dispute.")
    scope = PreparationScope(dispute_id=str(dispute.id), claim_number=claim.claim_number,
                             line_item_id=str(line.line_item_id) if line is not None else None)
    return claim, line, scope


def read_canonical_snapshot(session, scope, *, claim_id):
    """Read only; provenance references actual public row keys and columns."""
    from .py07_canonical_models import CanonicalDispute
    from .agents.py07_eligibility_pathway.adapters import _failure
    from sqlalchemy.exc import SQLAlchemyError
    from fastapi import HTTPException
    try:
        with session.no_autoflush:
            dispute = session.get(CanonicalDispute, UUID(scope.dispute_id))
            if dispute is None:
                return _failure("dispute_db", scope, "not_found", "Dispute is unavailable.")
            claim, line, checked = resolve_scope(session, dispute, claim_id,
                                                UUID(scope.line_item_id) if scope.line_item_id else None)
            if checked != scope:
                return _failure("dispute_db", scope, "identity_mismatch", "Claim identity does not match scope.")
            items = []
            def add(path, value, table, identifier, column):
                items.append(_observation(scope, path, value, "dispute_db",
                    f"public.{table}/{identifier}/{column}", availability="missing" if value is None else "available",
                    details={"dispute_claim_id": str(claim.dispute_claim_id), "source_system": dispute.source_system}))
            add("other.dispute_id", str(dispute.id), "dispute_case", dispute.id, "dispute_id")
            add("other.claim_number", claim.claim_number, "dispute_claim", claim.dispute_claim_id, "claim_number")
            if line is not None:
                add("other.line_item_id", str(line.line_item_id), "dispute_line_item", line.line_item_id, "line_item_id")
            else:
                # A claim-wide service date is unambiguous only for a single line.
                lines = session.scalars(select(CanonicalLine).where(
                    CanonicalLine.dispute_claim_id == claim.dispute_claim_id,
                    CanonicalLine.dispute_id == dispute.id)).all()
                line = lines[0] if len(lines) == 1 else None
            if line is not None:
                for path, column in (("service.service_date", "service_date"), ("service.service_code", "service_code"),
                                     ("service.code_system", "service_code_system"), ("service.place_of_service", "place_of_service")):
                    add(path, getattr(line, column), "dispute_line_item", line.line_item_id, column)
            for identifier, declared_type in ((dispute.organization_id, dispute.organization_type),
                                               (dispute.opposing_organization_id, dispute.opposing_organization_type)):
                if identifier is not None and declared_type in {"PAYER", "PROVIDER"}:
                    org = session.get(CanonicalOrganization, identifier)
                    if org is not None and org.is_active is True and org.organization_type == declared_type:
                        add("payer.name" if declared_type == "PAYER" else "provider.name", org.organization_name,
                            "organization", org.organization_id, "organization_name")
            return SourceAdapterResult(source="dispute_db", scope=scope, observations=items)
    except SQLAlchemyError:
        return _failure("dispute_db", scope, "unavailable", "Canonical data is unavailable.")
    except (HTTPException, ValueError, TypeError):
        return _failure("dispute_db", scope, "scope_mismatch", "Canonical claim or line scope is invalid.")


def check_submitted_documents(session, dispute_id, observations):
    """Opaque external assertions remain unverified; known UUIDs obey DB visibility.

    No trusted organization identity provider exists yet, so private documents are
    denied even to dispute grantees. No URI, content or private metadata is returned.
    """
    check_evidence_links(session, dispute_id, (e for item in observations for e in item.evidence))


def check_evidence_links(session, dispute_id, links):
    for evidence in links:
        if evidence.document is None:
            continue
        try:
            identifier = UUID(evidence.document.document_id)
        except ValueError:
            continue
        doc = session.get(CanonicalDocument, identifier, populate_existing=True)
        if doc is None or doc.dispute_id != dispute_id or doc.visibility != "SHARED":
            raise api_error(403, "evidence_access_denied", "Referenced evidence is unavailable or not authorized.")
