from typing import Any, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.app.modules.payer_preidr.services.data_validation_service import (
    validate_dispute_package,
)


class DataValidationState(TypedDict, total=False):
    dispute: dict[str, Any]
    document_result: Optional[dict[str, Any]]
    reconciliation_result: Optional[dict[str, Any]]
    validation_result: dict[str, Any]
    error: str


def validate_input_node(state: DataValidationState) -> dict[str, Any]:
    """Validate input payload shape and types."""
    dispute = state.get("dispute")

    if not isinstance(dispute, dict):
        return {"error": "A valid dispute dictionary is required."}

    doc_result = state.get("document_result")
    if doc_result is not None and not isinstance(doc_result, dict):
        return {"error": "document_result must be a dictionary when provided."}

    recon_result = state.get("reconciliation_result")
    if recon_result is not None and not isinstance(recon_result, dict):
        return {"error": "reconciliation_result must be a dictionary when provided."}

    return {}


def validate_package_node(state: DataValidationState) -> dict[str, Any]:
    """Execute the data validation rules over the dispute package."""
    result = validate_dispute_package(
        dispute=state["dispute"],
        document_result=state.get("document_result"),
        reconciliation_result=state.get("reconciliation_result"),
    )

    rule_outcomes = {
        detail["rule_id"]: detail["outcome"]
        for detail in result.rule_details
    }
    issues = [
        {
            "category": issue.category,
            "rule_id": issue.rule_id,
            "field": issue.field,
            "severity": issue.severity,
            "outcome": rule_outcomes.get(issue.rule_id),
            "message": issue.message,
            "explanation": issue.message,
            "dispute_value": issue.dispute_value,
            "document_value": issue.document_value,
            "recommended_action": issue.recommended_action,
            "details": issue.details,
        }
        for issue in result.issues
    ]
    validation_dict = {
        "status": result.status,
        "is_valid": result.is_valid,
        "review_required": result.review_required,
        "summary": result.summary,
        "rule_results": list(result.rule_results),
        "rule_details": list(result.rule_details),
        "code_reference_status": result.code_reference_status,
        "issues": issues,
        "issues_by_category": result.issues_by_category,
        "missing_fields": list(dict.fromkeys(
            issue["field"]
            for issue in issues
            if issue["category"] == "COMPLETENESS"
        )),
        "invalid_fields": list(dict.fromkeys(
            issue["field"]
            for issue in issues
            if issue["category"] == "FORMAT" and issue["severity"] == "ERROR"
        )),
        "reconciliation_issues": [
            issue
            for issue in issues
            if issue["rule_id"].startswith("conflict.reconciliation")
        ],
        "recommended_actions": list(result.recommended_actions),
    }

    return {"validation_result": validation_dict}


def route_after_input_validation(state: DataValidationState) -> str:
    """Route to execution or terminate on input error."""
    if state.get("error"):
        return "end"
    return "validate_package"


def build_data_validation_graph():
    """Build and compile the PY-04 Data Validation workflow graph."""
    workflow = StateGraph(DataValidationState)

    workflow.add_node("validate_input", validate_input_node)
    workflow.add_node("validate_package", validate_package_node)

    workflow.add_edge(START, "validate_input")

    workflow.add_conditional_edges(
        "validate_input",
        route_after_input_validation,
        {
            "validate_package": "validate_package",
            "end": END,
        },
    )

    workflow.add_edge("validate_package", END)

    return workflow.compile()


data_validation_graph = build_data_validation_graph()
