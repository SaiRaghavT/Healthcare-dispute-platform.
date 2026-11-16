from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable
from uuid import uuid4

from ..graph.intake_graph import build_intake_graph
from ..services.intake_service import get_duplicate_check_status


@dataclass(frozen=True)
class IntakeResult:
    dispute: dict[str, object] | None
    duplicates: tuple[Mapping[str, object], ...] = ()
    missing_fields: tuple[str, ...] = ()
    validation_errors: tuple[str, ...] = ()
    duplicate_check_status: str = "COMPLETED"
    duplicate_check_review_required: bool = False


class DisputeIntakeAgent:
    def __init__(
        self,
        id_generator: Callable[[], str] | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._id_generator = id_generator or (lambda: uuid4().hex[:8].upper())
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._graph = build_intake_graph(self._id_generator, self._clock)

    def register(
        self,
        payload: Mapping[str, object],
        existing_disputes: Sequence[Mapping[str, object]],
        *,
        audit_actor: str | None = None,
    ) -> IntakeResult:
        if not isinstance(payload, Mapping):
            raise TypeError("payload must be a mapping")
        if isinstance(existing_disputes, (str, bytes)) or not isinstance(
            existing_disputes, Sequence
        ):
            raise TypeError("existing_disputes must be a sequence of mappings")
        if any(not isinstance(item, Mapping) for item in existing_disputes):
            raise TypeError("each existing dispute must be a mapping")

        state = self._graph.invoke({
            "payload": payload,
            "existing_disputes": existing_disputes,
            "audit_actor": audit_actor,
        })
        duplicates = tuple(state.get("duplicates", ()))
        duplicate_status = get_duplicate_check_status(
            payload,
            existing_disputes,
            duplicates,
        )
        return IntakeResult(
            dispute=state.get("dispute"),
            duplicates=duplicates,
            missing_fields=tuple(state.get("missing_fields", ())),
            validation_errors=tuple(state.get("validation_errors", ())),
            duplicate_check_status=duplicate_status,
            duplicate_check_review_required=duplicate_status == "INDETERMINATE",
        )
