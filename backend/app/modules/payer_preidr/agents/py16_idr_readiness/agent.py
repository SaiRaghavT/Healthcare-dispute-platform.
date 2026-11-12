"""Public standalone PY-16 invocation."""
from typing import Any

from .graph import build_py16_graph
from .schemas import PY16Config, PY16Request, PY16Response


def run_py16(payload: PY16Request | dict[str, Any],
             config: PY16Config | dict[str, Any] | None = None) -> PY16Response:
    """Assess readiness from supplied agent outputs without authorizing IDR submission."""
    result = build_py16_graph().invoke({"payload": payload, "config": config})
    return PY16Response.model_validate(result["response"])
