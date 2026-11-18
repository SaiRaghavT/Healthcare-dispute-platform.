"""Stable serialization for the persisted analysis snapshot contract."""
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
import math
from typing import Any
from uuid import UUID


SNAPSHOT_SCHEMA_VERSION = "1.0"


def _normalize_for_snapshot(value: Any) -> Any:
    """Convert domain/Python objects into deterministic JSON-compatible primitives."""
    if value is None or isinstance(value, (bool, str, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite float not permitted in canonical JSON: {value}")
        return value
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"Non-finite Decimal not permitted in canonical JSON: {value}")
        return format(value, "f")
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _normalize_for_snapshot(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalize_for_snapshot(item) for item in value]
    return str(value)


def _format_rfc8785_number(num: int | float) -> str:
    """Format finite numbers using ECMAScript/RFC 8785 shortest representation."""
    if isinstance(num, bool):
        return "true" if num else "false"
    if isinstance(num, int):
        return str(num)
    if not math.isfinite(num):
        raise ValueError(f"Non-finite float cannot be serialized per RFC 8785: {num}")
    if num == 0.0:
        return "0"
    if num.is_integer() and abs(num) < 1e21:
        return str(int(num))
    return json.dumps(num)


def _serialize_rfc8785(node: Any) -> str:
    """Serialize normalized JSON data strictly following RFC 8785 JCS ordering & syntax."""
    if node is None:
        return "null"
    if isinstance(node, bool):
        return "true" if node else "false"
    if isinstance(node, (int, float)):
        return _format_rfc8785_number(node)
    if isinstance(node, str):
        return json.dumps(node, ensure_ascii=False)
    if isinstance(node, list):
        return "[" + ",".join(_serialize_rfc8785(item) for item in node) + "]"
    if isinstance(node, dict):
        # RFC 8785 Section 3.2.3: sort object keys by UTF-16 code unit lexicographical order
        sorted_items = sorted(node.items(), key=lambda kv: kv[0].encode("utf-16-be"))
        members = [
            f"{json.dumps(k, ensure_ascii=False)}:{_serialize_rfc8785(v)}"
            for k, v in sorted_items
        ]
        return "{" + ",".join(members) + "}"
    raise TypeError(f"Unsupported type for RFC 8785 serialization: {type(node)!r}")


def canonicalize_snapshot(payload: dict[str, Any]) -> tuple[dict[str, Any], str, str]:
    """
    Build the normalized snapshot dict, RFC 8785 canonical UTF-8 text, and SHA-256 hex digest.

    Verifies that snapshot_schema_version == '1.0'.
    """
    normalized = _normalize_for_snapshot(payload)
    if normalized.get("snapshot_schema_version") != SNAPSHOT_SCHEMA_VERSION:
        raise ValueError(
            f"source_snapshot must declare snapshot_schema_version == '{SNAPSHOT_SCHEMA_VERSION}'."
        )
    canonical_text = _serialize_rfc8785(normalized)
    digest = hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()
    return normalized, canonical_text, digest
