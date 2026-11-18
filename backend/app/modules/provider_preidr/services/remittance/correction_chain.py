"""Resolve and validate append-only remittance correction lineage."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import text


def lock_correction_lineage(db, *, shared: bool = False) -> None:
    """Serialize writers while allowing concurrent stable lineage snapshot reads."""
    lock_function = (
        "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
    )
    db.execute(
        text(f"SELECT {lock_function}(:lock_namespace, :lock_key)"),
        {"lock_namespace": 83522, "lock_key": 1},
    )


def resolve_cross_batch_chain(
    events: list[dict[str, Any]], start_adjudication_id: str
) -> dict[str, Any]:
    """Resolve the full connected lineage around an adjudication identifier.

    Missing parents or expected successors are reported as ``UNRESOLVED`` so
    callers can retain an out-of-order event as pending. Structural and state
    conflicts are reported as ``CONFLICT`` and must not be treated as payment
    evidence.
    """
    by_id: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        if not isinstance(event, dict) or not event.get("adjudication_id"):
            continue
        by_id[str(event["adjudication_id"])].append(event)

    start = str(start_adjudication_id)
    if start not in by_id:
        return {"status": "NOT_FOUND", "events": [], "findings": [], "active_leaves": []}

    # Include every ancestor and descendant, regardless of arrival order.
    component: set[str] = set()
    pending = [start]
    while pending:
        event_id = pending.pop()
        if event_id in component:
            continue
        component.add(event_id)
        for event in by_id.get(event_id, []):
            lineage = event.get("lineage") or {}
            pending.extend(str(value) for value in lineage.get("predecessor_event_ids", []))
        for candidate_id, candidates in by_id.items():
            if any(
                event_id in {
                    str(value)
                    for value in (candidate.get("lineage") or {}).get(
                        "predecessor_event_ids", []
                    )
                }
                for candidate in candidates
            ):
                pending.append(candidate_id)

    findings: list[dict[str, str]] = []
    conflict = False
    unresolved = False
    edges: dict[str, set[str]] = defaultdict(set)

    def finding(code: str, event_id: str, related_id: str | None = None) -> None:
        item = {"code": code, "event_id": event_id}
        if related_id is not None:
            item["related_event_id"] = related_id
        findings.append(item)

    unique_ids = {event_id for event_id in component if len(by_id[event_id]) == 1}
    for event_id in sorted(component):
        matches = by_id[event_id]
        if not matches:
            # Referenced but not yet received. The referring edge above already
            # records this as pending; absence is not a duplicate identity.
            continue
        if len(matches) != 1:
            conflict = True
            finding("DUPLICATE_ADJUDICATION_ID", event_id)
            continue

        lineage = matches[0].get("lineage") or {}
        event_type = lineage.get("event_type")
        state = lineage.get("chain_state")
        predecessors = [str(value) for value in lineage.get("predecessor_event_ids", [])]

        if len(set(predecessors)) != len(predecessors):
            conflict = True
            finding("DUPLICATE_PREDECESSOR_REFERENCE", event_id)
        if event_id in predecessors:
            conflict = True
            finding("SELF_PREDECESSOR", event_id)
        if event_type not in {"ORIGINAL", "REVERSAL", "REPLACEMENT", "ADJUSTMENT", "UNKNOWN"}:
            conflict = True
            finding("INVALID_EVENT_TYPE", event_id)
        if state not in {"ACTIVE", "REVERSED", "SUPERSEDED", "REVIEW_REQUIRED"}:
            conflict = True
            finding("INVALID_CHAIN_STATE", event_id)
        if state == "REVERSED" and event_type not in {"ORIGINAL", "REPLACEMENT"}:
            conflict = True
            finding("INVALID_REVERSED_EVENT_STATE", event_id)
        if state == "SUPERSEDED" and event_type not in {
            "ORIGINAL", "REVERSAL", "REPLACEMENT"
        }:
            conflict = True
            finding("INVALID_SUPERSEDED_EVENT_STATE", event_id)
        if event_type == "UNKNOWN" and state != "REVIEW_REQUIRED":
            conflict = True
            finding("UNKNOWN_EVENT_NOT_REVIEW_REQUIRED", event_id)

        reverses = lineage.get("reverses_adjudication_id")
        replaces = lineage.get("replaces_adjudication_id")
        if event_type == "REVERSAL" and (not reverses or str(reverses) not in predecessors):
            conflict = True
            finding("INVALID_REVERSAL_REFERENCE", event_id)
        if event_type == "REPLACEMENT" and (not replaces or str(replaces) not in predecessors):
            conflict = True
            finding("INVALID_REPLACEMENT_REFERENCE", event_id)
        if event_type == "ORIGINAL" and predecessors:
            conflict = True
            finding("ORIGINAL_HAS_PREDECESSOR", event_id)
        if predecessors and (
            not lineage.get("link_ruleset_version")
            or not lineage.get("link_evidence_refs")
        ):
            conflict = True
            finding("LINK_MISSING_EVIDENCE", event_id)

        for predecessor_id in predecessors:
            predecessor_matches = by_id.get(predecessor_id, [])
            if not predecessor_matches:
                unresolved = True
                finding("PREDECESSOR_NOT_RECEIVED", event_id, predecessor_id)
                continue
            if len(predecessor_matches) != 1:
                conflict = True
                finding("PREDECESSOR_IDENTITY_CONFLICT", event_id, predecessor_id)
                continue
            edges[predecessor_id].add(event_id)
            predecessor_lineage = predecessor_matches[0].get("lineage") or {}
            predecessor_type = predecessor_lineage.get("event_type")
            predecessor_state = predecessor_lineage.get("chain_state")

            if event_type == "REVERSAL":
                if (
                    str(reverses) != predecessor_id
                    or predecessor_type not in {"ORIGINAL", "REPLACEMENT"}
                    or predecessor_state != "REVERSED"
                ):
                    conflict = True
                    finding("INVALID_REVERSAL_TRANSITION", event_id, predecessor_id)
            elif event_type == "REPLACEMENT":
                if (
                    str(replaces) != predecessor_id
                    or predecessor_type not in {"ORIGINAL", "REVERSAL", "REPLACEMENT"}
                    or predecessor_state != "SUPERSEDED"
                ):
                    conflict = True
                    finding("INVALID_REPLACEMENT_TRANSITION", event_id, predecessor_id)

    # A predecessor marked inactive must be justified by a corresponding
    # successor. Absence is pending (the successor may arrive later).
    for event_id in sorted(unique_ids):
        lineage = by_id[event_id][0].get("lineage") or {}
        children = [
            by_id[child_id][0].get("lineage") or {}
            for child_id in edges.get(event_id, set())
            if child_id in unique_ids
        ]
        if lineage.get("chain_state") == "ACTIVE" and children:
            conflict = True
            finding("ACTIVE_EVENT_HAS_SUCCESSOR", event_id)
        if lineage.get("chain_state") == "REVERSED" and not any(
            child.get("event_type") == "REVERSAL"
            and str(child.get("reverses_adjudication_id")) == event_id
            for child in children
        ):
            unresolved = True
            finding("REVERSAL_SUCCESSOR_PENDING", event_id)
        if lineage.get("chain_state") == "SUPERSEDED" and not any(
            child.get("event_type") == "REPLACEMENT"
            and str(child.get("replaces_adjudication_id")) == event_id
            for child in children
        ):
            unresolved = True
            finding("REPLACEMENT_SUCCESSOR_PENDING", event_id)

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(event_id: str) -> None:
        nonlocal conflict
        if event_id in visiting:
            conflict = True
            finding("CORRECTION_CYCLE", event_id)
            return
        if event_id in visited:
            return
        visiting.add(event_id)
        for child_id in sorted(edges.get(event_id, set()) & unique_ids):
            visit(child_id)
        visiting.remove(event_id)
        visited.add(event_id)

    for event_id in sorted(unique_ids):
        visit(event_id)

    active_leaves = sorted(
        event_id
        for event_id in unique_ids
        if (by_id[event_id][0].get("lineage") or {}).get("chain_state") == "ACTIVE"
        and not (edges.get(event_id, set()) & unique_ids)
    )
    if len(active_leaves) > 1:
        conflict = True
        finding("MULTIPLE_ACTIVE_LEAVES", start)

    findings = sorted(
        {tuple(sorted(item.items())) for item in findings}
    )
    findings = [dict(item) for item in findings]
    status = "CONFLICT" if conflict else "UNRESOLVED" if unresolved else "VALIDATED"
    ordered = [
        event
        for event_id in sorted(component)
        for event in by_id[event_id]
    ]
    return {
        "status": status,
        "events": ordered,
        "findings": findings,
        "active_leaves": active_leaves,
    }


def validate_appended_correction_events(
    existing_events: list[dict[str, Any]], incoming_events: list[dict[str, Any]]
) -> dict[str, Any]:
    """Validate every incoming event against persisted and same-batch history."""
    combined = [*existing_events, *incoming_events]
    incoming_ids = [str(event["adjudication_id"]) for event in incoming_events]
    summaries = [resolve_cross_batch_chain(combined, event_id) for event_id in sorted(set(incoming_ids))]
    conflicts = [summary for summary in summaries if summary["status"] == "CONFLICT"]
    unresolved = [summary for summary in summaries if summary["status"] == "UNRESOLVED"]
    if conflicts:
        findings = sorted(
            {tuple(sorted(item.items())) for summary in conflicts for item in summary["findings"]}
        )
        return {
            "status": "CONFLICT",
            "findings": [dict(item) for item in findings],
            "events": sorted(set(incoming_ids)),
        }
    if unresolved:
        findings = sorted(
            {tuple(sorted(item.items())) for summary in unresolved for item in summary["findings"]}
        )
        return {
            "status": "PENDING",
            "findings": [dict(item) for item in findings],
            "events": sorted(set(incoming_ids)),
        }
    return {"status": "VALIDATED", "findings": [], "events": sorted(set(incoming_ids))}
