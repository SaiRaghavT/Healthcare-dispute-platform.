def _normalize_identifier(value: str | None, field_name: str) -> str | None:
    if value is None:
        return None

    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")

    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_name} cannot be empty.")

    return normalized


def validate_retrieval_scope(
    document_id: str | None,
    dispute_id: str | None,
) -> tuple[str | None, str | None]:
    """Normalize and require exactly one non-empty retrieval scope."""
    document_id = _normalize_identifier(document_id, "document_id")
    dispute_id = _normalize_identifier(dispute_id, "dispute_id")

    if (document_id is None) == (dispute_id is None):
        raise ValueError("Provide exactly one of document_id or dispute_id.")

    return document_id, dispute_id


def validate_organization_id(organization_id: str) -> str:
    normalized = _normalize_identifier(organization_id, "organization_id")
    if normalized is None:
        raise ValueError("organization_id is required.")
    return normalized
