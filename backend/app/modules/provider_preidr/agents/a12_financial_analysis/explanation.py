"""Optional presentation of completed results using model-selected topics."""

import json
import os
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from .schemas import FinancialConsolidationResult


Topic = Literal["underpayment", "costs", "net_recovery", "scenarios"]
PROMPT_VERSION = "a12-explanation-v1"
DEFAULT_TOPICS: tuple[Topic, ...] = ("underpayment", "costs", "net_recovery", "scenarios")


class _TopicSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topics: list[Topic] = Field(min_length=4, max_length=4)


class FinancialExplanation(BaseModel):
    paragraphs: tuple[str, ...]
    model: str | None = None
    prompt_version: str | None = None


def explain_financials(result: FinancialConsolidationResult) -> FinancialExplanation:
    """Let Ollama order the explanation. Render every statement from A12 data."""
    currency = result.currency
    facts = {
        "underpayment": f"A03 reported {currency} {result.total_underpayment_exposure} in potential underpayment.",
        "costs": (
            f"The projection deducts {currency} {result.administrative_fees} in administrative fees "
            f"and {currency} {result.arbitration_costs} in arbitration costs."
        ),
        "net_recovery": (
            f"If the full potential underpayment is recovered, projected net recovery is "
            f"{currency} {result.net_projected_recovery}."
        ),
        "scenarios": (
            f"The {len(result.scenario_projections)} recovery scenarios use caller-supplied assumptions. "
            "Actual recovery may differ."
        ),
    }
    try:
        topics, model = _order_topics(result)
    except (ImportError, OSError, RuntimeError, ValueError, httpx.HTTPError):
        return FinancialExplanation(paragraphs=tuple(facts[topic] for topic in DEFAULT_TOPICS))
    return FinancialExplanation(
        paragraphs=tuple(facts[topic] for topic in topics),
        model=model,
        prompt_version=PROMPT_VERSION,
    )


def _order_topics(result: FinancialConsolidationResult) -> tuple[list[Topic], str]:
    from langchain_ollama import ChatOllama
    from ollama import ResponseError

    model = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
    client = ChatOllama(
        base_url=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
        model=model,
        temperature=0,
        timeout=10,
        format=_TopicSelection.model_json_schema(),
    )
    summary = {
        "net_recovery_is_negative": result.net_projected_recovery < 0,
        "any_scenario_has_a_loss": any(
            scenario.net_projected_recovery < 0 for scenario in result.scenario_projections.values()
        ),
    }
    prompt = (
        "Choose the clearest order for explaining this financial projection. "
        "If there is a projected loss, prioritize net recovery and costs. "
        "Return JSON with a topics array containing each of these exactly once: "
        "underpayment, costs, net_recovery, scenarios. "
        + json.dumps(summary)
    )
    try:
        response = client.invoke(prompt)
    except ResponseError as exc:
        raise RuntimeError("Ollama could not order the explanation.") from exc
    if not isinstance(response.content, str):
        raise ValueError("Ollama returned non-text content.")
    selection = _TopicSelection.model_validate_json(response.content)
    if set(selection.topics) != set(DEFAULT_TOPICS):
        raise ValueError("Ollama returned duplicate explanation topics.")
    return selection.topics, model
