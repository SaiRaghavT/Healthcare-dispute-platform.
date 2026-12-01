"""Pure, explicit conversions that retain raw observations and structured errors."""
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re

from pydantic import ValidationError

from .fact_schemas import FACT_TYPES, FactObservation, NormalizationResult, NormalizedObservation, PreparationIssue


def normalize_value(path, raw):
    kind = FACT_TYPES[path]
    if kind == "boolean":
        if type(raw) is not bool:
            raise ValueError("boolean facts require true or false")
        return raw
    if kind in {"identifier", "text", "currency", "state"}:
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("text and identifiers require nonblank strings")
        value = raw.strip()
        if kind in {"currency", "state"}:
            value = value.upper()
            length = 3 if kind == "currency" else 2
            if re.fullmatch(f"[A-Z]{{{length}}}", value) is None:
                raise ValueError("unsupported currency or state format")
        if path == "provider.npi" and re.fullmatch(r"[0-9]{10}", value) is None:
            raise ValueError("NPI requires ten digits; format is not authentication")
        return value
    if kind == "decimal":
        if isinstance(raw, bool) or not isinstance(raw, (Decimal, int, str)):
            raise ValueError("money requires Decimal, integer or decimal text; floats are not accepted")
        if isinstance(raw, str) and re.fullmatch(
            r"[+]?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", raw.strip(),
        ) is None:
            raise ValueError("money requires unambiguous decimal text")
        value = Decimal(raw)
        if not value.is_finite() or value < 0:
            raise ValueError("money must be finite and nonnegative")
        return value
    if kind == "date":
        if type(raw) is date:
            return raw
        if not isinstance(raw, str) or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw) is None:
            raise ValueError("dates require an ISO calendar date without time truncation")
        return date.fromisoformat(raw)
    if kind == "timestamp":
        value = datetime.fromisoformat(raw) if isinstance(raw, str) else raw
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("timestamps require a timezone offset")
        return value
    raise ValueError("unsupported fact kind")


def normalize_observations(observations) -> NormalizationResult:
    result = NormalizationResult()
    for index, raw in enumerate(observations):
        try:
            data = raw.model_dump(mode="python") if isinstance(raw, FactObservation) else raw
            observation = FactObservation.model_validate(deepcopy(data))
            value = (normalize_value(observation.fact_path, observation.raw_value)
                     if observation.availability == "available" else None)
            competing = [normalize_value(observation.fact_path, v) for v in observation.competing_raw_values]
            result.observations.append(NormalizedObservation(
                original=observation, value=value, competing_values=competing,
            ))
        except (ValidationError, ValueError, TypeError, InvalidOperation):
            result.errors.append(PreparationIssue(
                code="invalid_observation", source=f"observation[{index}]",
                message="Observation schema, value or provenance failed validation.",
            ))
    return result
