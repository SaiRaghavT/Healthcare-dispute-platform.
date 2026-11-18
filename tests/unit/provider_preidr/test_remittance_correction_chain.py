from backend.app.modules.provider_preidr.services.remittance.correction_chain import resolve_cross_batch_chain


def event(event_id, event_type="ORIGINAL", state="ACTIVE", predecessors=(), *, reverses=None, replaces=None, linked=True, batch="batch-a"):
    lineage = {
        "event_type": event_type,
        "chain_state": state,
        "predecessor_event_ids": list(predecessors),
        "reverses_adjudication_id": reverses,
        "replaces_adjudication_id": replaces,
        "link_ruleset_version": "lineage-v1" if linked else None,
        "link_evidence_refs": [{"segment_id": "REF", "segment_ordinal": 4}] if linked else [],
    }
    return {"batch_id": batch, "adjudication_id": event_id, "lineage": lineage}


def test_cross_batch_out_of_order_reversal_resolves_when_predecessor_arrives():
    reversal = event("reversal", "REVERSAL", "ACTIVE", ("original",), reverses="original", batch="batch-2")
    first = resolve_cross_batch_chain([reversal], "reversal")
    assert first["status"] == "UNRESOLVED"
    assert first["findings"][0]["code"] == "PREDECESSOR_NOT_RECEIVED"

    original = event("original", "ORIGINAL", "REVERSED", batch="batch-1")
    resolved = resolve_cross_batch_chain([reversal, original], "reversal")
    assert resolved["status"] == "VALIDATED"
    assert {item["batch_id"] for item in resolved["events"]} == {"batch-1", "batch-2"}
    assert resolved["active_leaves"] == ["reversal"]


def test_valid_same_batch_original_reversal_replacement_has_one_active_leaf():
    original = event("original", "ORIGINAL", "REVERSED", batch="batch-1")
    reversal = event(
        "reversal", "REVERSAL", "SUPERSEDED", ("original",),
        reverses="original", batch="batch-1",
    )
    replacement = event(
        "replacement", "REPLACEMENT", "ACTIVE", ("reversal",),
        replaces="reversal", batch="batch-1",
    )
    result = resolve_cross_batch_chain([replacement, original, reversal], "original")

    assert result["status"] == "VALIDATED"
    assert result["active_leaves"] == ["replacement"]
    assert [row["adjudication_id"] for row in result["events"]] == [
        "original", "replacement", "reversal"
    ]


def test_cross_batch_cycle_is_conflict():
    a = event("a", "ADJUSTMENT", "ACTIVE", ("b",), batch="batch-1")
    b = event("b", "ADJUSTMENT", "ACTIVE", ("a",), batch="batch-2")
    result = resolve_cross_batch_chain([a, b], "a")
    assert result["status"] == "CONFLICT"
    assert any(item["code"] == "CORRECTION_CYCLE" for item in result["findings"])


def test_duplicate_event_identity_and_multiple_active_leaves_conflict():
    duplicate = resolve_cross_batch_chain(
        [event("same", batch="batch-1"), event("same", batch="batch-2")], "same"
    )
    assert duplicate["status"] == "CONFLICT"

    root = event("root", "ORIGINAL", "SUPERSEDED")
    left = event("left", "REPLACEMENT", "ACTIVE", ("root",), replaces="root", batch="batch-2")
    right = event("right", "REPLACEMENT", "ACTIVE", ("root",), replaces="root", batch="batch-3")
    leaves = resolve_cross_batch_chain([root, left, right], "root")
    assert leaves["status"] == "CONFLICT"
    assert any(item["code"] == "MULTIPLE_ACTIVE_LEAVES" for item in leaves["findings"])


def test_link_without_evidence_remains_conflicting_not_accepted():
    prior = event("prior", "ORIGINAL", "REVERSED")
    reversal = event("rev", "REVERSAL", "ACTIVE", ("prior",), reverses="prior", linked=False)
    assert resolve_cross_batch_chain([prior, reversal], "rev")["status"] == "CONFLICT"


def test_missing_predecessor_and_missing_successor_are_pending():
    orphan_reversal = event(
        "reversal", "REVERSAL", "ACTIVE", ("original",),
        reverses="original", batch="batch-2",
    )
    result = resolve_cross_batch_chain([orphan_reversal], "reversal")
    assert result["status"] == "UNRESOLVED"
    assert any(item["code"] == "PREDECESSOR_NOT_RECEIVED" for item in result["findings"])

    reversed_original = event("original", "ORIGINAL", "REVERSED", batch="batch-1")
    pending = resolve_cross_batch_chain([reversed_original], "original")
    assert pending["status"] == "UNRESOLVED"
    assert any(item["code"] == "REVERSAL_SUCCESSOR_PENDING" for item in pending["findings"])


def test_reversal_of_active_predecessor_is_an_invalid_transition():
    original = event("original", "ORIGINAL", "ACTIVE", batch="batch-1")
    reversal = event(
        "reversal", "REVERSAL", "ACTIVE", ("original",),
        reverses="original", batch="batch-2",
    )
    result = resolve_cross_batch_chain([original, reversal], "reversal")
    assert result["status"] == "CONFLICT"
    assert any(item["code"] == "INVALID_REVERSAL_TRANSITION" for item in result["findings"])


def test_replacement_must_reference_superseded_predecessor():
    original = event("original", "ORIGINAL", "ACTIVE")
    replacement = event(
        "replacement", "REPLACEMENT", "ACTIVE", ("original",),
        replaces="original", batch="batch-2",
    )
    result = resolve_cross_batch_chain([original, replacement], "replacement")
    assert result["status"] == "CONFLICT"
    assert any(item["code"] == "INVALID_REPLACEMENT_TRANSITION" for item in result["findings"])
