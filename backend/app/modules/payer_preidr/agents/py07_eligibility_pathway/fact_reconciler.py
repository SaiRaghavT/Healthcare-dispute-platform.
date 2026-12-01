"""Reconcile observations without selecting a source or inventing values."""
from copy import deepcopy
from .fact_schemas import ReconciledFact


def equivalent(left, right):
    # Python's True == 1 must not make contradictory typed facts equivalent.
    if type(left) is not type(right):
        return False
    return left == right


def reconcile_observations(observations) -> list[ReconciledFact]:
    groups = {}
    for observation in deepcopy(observations):
        groups.setdefault(observation.original.fact_path, []).append(observation)
    results = []
    for path, items in groups.items():
        values = []
        explicit_conflict = any(item.original.availability == "conflict" for item in items)
        for item in items:
            candidates = [item.value] if item.original.availability == "available" else item.competing_values
            for value in candidates:
                if not any(equivalent(value, other) for other in values):
                    values.append(value)
        conflict = explicit_conflict or len(values) > 1
        results.append(ReconciledFact(
            fact_path=path, availability="conflict" if conflict else "available" if values else "missing",
            value=values[0] if len(values) == 1 and not conflict else None,
            competing_values=values if conflict else [], observations=items,
            evidence_references=list(dict.fromkeys(
                ref.evidence_id for item in items for ref in item.original.provenance.evidence)),
        ))
    return results
