from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ..services.intake_service import (
    build_intake_dispute,
    find_duplicate_disputes,
    get_missing_fields,
    validate_intake,
)


class IntakeState(TypedDict, total=False):
    payload: Mapping[str, object]
    existing_disputes: Sequence[Mapping[str, object]]
    audit_actor: str | None
    missing_fields: list[str]
    validation_errors: list[str]
    duplicates: list[Mapping[str, object]]
    dispute: dict[str, object] | None


def build_intake_graph(
    id_generator: Callable[[], str],
    clock: Callable[[], datetime],
):
    """Build the deterministic intake workflow used for each registration."""

    def validate_node(state: IntakeState) -> dict[str, object]:
        payload = state["payload"]
        return {
            "validation_errors": validate_intake(payload),
            "missing_fields": get_missing_fields(payload),
        }

    def duplicate_node(state: IntakeState) -> dict[str, object]:
        return {
            "duplicates": find_duplicate_disputes(
                state["payload"], state["existing_disputes"]
            )
        }

    def registration_node(state: IntakeState) -> dict[str, object]:
        existing_ids = {
            str(dispute.get("id") or "").strip().casefold()
            for dispute in state["existing_disputes"]
        }
        generated_id = id_generator()
        if not isinstance(generated_id, str) or not generated_id.strip():
            return {
                "validation_errors": [
                    "Generated dispute ID must be a non-empty string."
                ]
            }
        dispute_id = f"PD-{generated_id.strip()}"
        if dispute_id.casefold() in existing_ids:
            return {
                "validation_errors": [
                    f"Generated dispute ID {dispute_id} already exists."
                ]
            }

        created_at = clock()
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        timestamp = created_at.astimezone(timezone.utc).isoformat()
        return {
            "dispute": build_intake_dispute(
                state["payload"],
                dispute_id,
                timestamp,
                audit_actor=state.get("audit_actor"),
            )
        }

    def route_after_validation(state: IntakeState) -> str:
        return "invalid" if state.get("validation_errors") else "check_duplicates"

    def route_after_duplicate_check(state: IntakeState) -> str:
        return "duplicate" if state.get("duplicates") else "register"

    graph = StateGraph(IntakeState)
    graph.add_node("validate", validate_node)
    graph.add_node("check_duplicates", duplicate_node)
    graph.add_node("register", registration_node)
    graph.add_edge(START, "validate")
    graph.add_conditional_edges(
        "validate",
        route_after_validation,
        {"invalid": END, "check_duplicates": "check_duplicates"},
    )
    graph.add_conditional_edges(
        "check_duplicates",
        route_after_duplicate_check,
        {"duplicate": END, "register": "register"},
    )
    graph.add_edge("register", END)
    return graph.compile()
