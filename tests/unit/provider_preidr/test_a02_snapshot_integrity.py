"""Database-free regression tests for A02 source snapshot coverage."""

from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import NAMESPACE_URL, uuid4, uuid5

import pytest

from backend.app.modules.provider_preidr.agents.a02_claim_analysis import analysis_persistence
from backend.app.modules.provider_preidr.agents.a02_claim_analysis.analysis_persistence import (
    StaleSourceConflictError,
    build_canonical_source_snapshot,
    build_staged_source_snapshot,
    canonicalize_snapshot,
    persist_claim_analysis,
)
from backend.app.modules.provider_preidr.services.A02_claim_analysis.a02_remittance_snapshot import (
    accepted_remittance_snapshot,
    accepted_target_for_claim,
    build_accepted_remittance_section,
)


def _valid_remittance_contract(artifact_id, sha256):
    return {
        "contract_version": "1.0",
        "provenance": {
            "source_format": "X12_835_5010", "source_file_id": str(artifact_id),
            "source_received_at": "2026-01-01T00:00:00+00:00",
            "ingested_at": "2026-01-01T00:00:00+00:00",
            "parser_name": "snapshot-test", "parser_version": "1",
            "implementation_guide": "005010X221A1", "ruleset_name": "snapshot-test", "ruleset_version": "1",
            "artifact": {"artifact_id": str(artifact_id), "content_sha256": sha256,
                         "storage_key": f"protected/{artifact_id}",
                         "access_policy_id": "test", "retention_policy_id": "test"},
        },
        "ingestion": {"disposition": "ACCEPTED"},
        "validation": {"status": "VALID", "issues": []},
    }


def _staged_rows(*, pos: str = "11", payer_id: str = "payer-a"):
    return (
        {
            "intake_id": "intake-1",
            "source_system": "ehr",
            "source_claim_id": "claim-1",
            "claim_type": "institutional",
            "claim_status": "active",
            "payer_organization_id": payer_id,
            "billed_amount": Decimal("100.00"),
            "allowed_amount": None,
            "paid_amount": None,
            "currency": "USD",
            "intake_status": "READY_FOR_REVIEW",
            "raw_source": {
                "item": [
                    {
                        "sequence": 1,
                        "locationCodeableConcept": {
                            "coding": [{"code": pos}],
                        },
                    }
                ],
                "note": "not consumed by A02",
            },
        },
        [
            {
                "intake_line_id": "line-1",
                "intake_id": "intake-1",
                "line_number": 1,
                "service_code_system": "CPT",
                "service_code": "99285",
                "units": Decimal("1"),
                "source_net_amount": Decimal("100.00"),
                "currency": "USD",
                "service_date": "2026-01-01",
                "description": "not consumed by A02",
            }
        ],
    )


def _canonical_rows(*, pos: str = "11", payer_id: str = "payer-a"):
    dispute_id = "dispute-1"
    claim_id = "canonical-claim-1"
    return (
        {
            "dispute_claim_id": claim_id,
            "dispute_id": dispute_id,
            "claim_number": "claim-1",
            "claim_type": "professional",
            "claim_status": "active",
            "billed_amount": Decimal("100.00"),
            "allowed_amount": Decimal("80.00"),
            "paid_amount": Decimal("70.00"),
            "currency": "USD",
            "source_system": "ehr",
            "opposing_organization_id": payer_id,
        },
        [
            {
                "line_item_id": "line-1",
                "dispute_claim_id": claim_id,
                "dispute_id": dispute_id,
                "line_number": 1,
                "service_code_system": "CPT",
                "service_code": "99285",
                "place_of_service": pos,
                "units": Decimal("1"),
                "billed_amount": Decimal("100.00"),
                "allowed_amount": Decimal("80.00"),
                "paid_amount": Decimal("70.00"),
                "disputed_amount": Decimal("30.00"),
                "currency": "USD",
                "service_date": "2026-01-01",
                "service_description": "not consumed by A02",
            }
        ],
        [
            {
                "adjustment_id": "adjustment-1",
                "dispute_claim_id": claim_id,
                "group_code": "CO",
                "reason_code": "45",
                "adjustment_amount": Decimal("10.00"),
                "source_system": "835",
                "source_reference": "remit-1",
            }
        ],
    )


def _snapshot_hash(snapshot: dict) -> str:
    return canonicalize_snapshot(snapshot)[2]


def _staged_hash(claim_changes: dict | None = None, line_changes: dict | None = None) -> str:
    claim, lines = _staged_rows()
    claim.update(claim_changes or {})
    lines[0].update(line_changes or {})
    return _snapshot_hash(build_staged_source_snapshot(claim, lines))


def _canonical_hash(
    claim_changes: dict | None = None,
    line_changes: dict | None = None,
    adjustment_changes: dict | None = None,
) -> str:
    claim, lines, adjustments = _canonical_rows()
    claim.update(claim_changes or {})
    lines[0].update(line_changes or {})
    adjustments[0].update(adjustment_changes or {})
    return _snapshot_hash(build_canonical_source_snapshot(claim, lines, adjustments))


def test_identical_source_data_produces_identical_staged_and_canonical_hashes():
    staged_claim, staged_lines = _staged_rows()
    staged_snapshot = build_staged_source_snapshot(staged_claim, staged_lines)
    staged_snapshot_copy = build_staged_source_snapshot(
        deepcopy(staged_claim), deepcopy(staged_lines)
    )
    assert _snapshot_hash(staged_snapshot) == _snapshot_hash(staged_snapshot_copy)

    canonical_claim, canonical_lines, adjustments = _canonical_rows()
    canonical_snapshot = build_canonical_source_snapshot(
        canonical_claim, canonical_lines, adjustments
    )
    canonical_snapshot_copy = build_canonical_source_snapshot(
        deepcopy(canonical_claim), deepcopy(canonical_lines), deepcopy(adjustments)
    )
    assert _snapshot_hash(canonical_snapshot) == _snapshot_hash(canonical_snapshot_copy)


@pytest.mark.parametrize(
    "claim_changes,line_changes",
    [
        ({}, {"source_net_amount": Decimal("101.00")}),
        ({}, {"service_code": "99284"}),
        ({}, {"units": Decimal("2")}),
        ({"payer_organization_id": "payer-b"}, {}),
        (
            {
                "raw_source": {
                    "item": [
                        {
                            "sequence": 1,
                            "locationCodeableConcept": {"coding": [{"code": "23"}]},
                        }
                    ],
                    "note": "not consumed by A02",
                }
            },
            {},
        ),
    ],
)
def test_analysis_driving_staged_source_changes_change_hash(claim_changes, line_changes):
    assert _staged_hash(claim_changes, line_changes) != _staged_hash()


@pytest.mark.parametrize(
    "claim_changes,line_changes,adjustment_changes",
    [
        ({}, {"place_of_service": "23"}, {}),
        ({"opposing_organization_id": "payer-b"}, {}, {}),
        ({}, {"billed_amount": Decimal("101.00")}, {}),
        ({}, {"service_code": "99284"}, {}),
        ({}, {"units": Decimal("2")}, {}),
        ({}, {}, {"adjustment_amount": Decimal("11.00")}),
    ],
)
def test_analysis_driving_canonical_source_changes_change_hash(
    claim_changes, line_changes, adjustment_changes
):
    assert _canonical_hash(claim_changes, line_changes, adjustment_changes) != _canonical_hash()


def test_service_dates_used_for_remittance_matching_change_hash_but_descriptions_do_not():
    staged_claim, staged_lines = _staged_rows()
    staged_base = _snapshot_hash(build_staged_source_snapshot(staged_claim, staged_lines))
    staged_lines[0]["service_date"] = "2026-02-02"
    staged_with_new_date = _snapshot_hash(
        build_staged_source_snapshot(staged_claim, staged_lines)
    )
    assert staged_with_new_date != staged_base
    staged_claim["raw_source"]["note"] = "updated unrelated note"
    staged_lines[0]["description"] = "updated unrelated description"
    assert (
        _snapshot_hash(build_staged_source_snapshot(staged_claim, staged_lines))
        == staged_with_new_date
    )

    canonical_claim, canonical_lines, adjustments = _canonical_rows()
    canonical_base = _snapshot_hash(
        build_canonical_source_snapshot(canonical_claim, canonical_lines, adjustments)
    )
    canonical_lines[0]["service_date"] = "2026-02-02"
    canonical_with_new_date = _snapshot_hash(
        build_canonical_source_snapshot(canonical_claim, canonical_lines, adjustments)
    )
    assert canonical_with_new_date != canonical_base
    canonical_lines[0]["service_description"] = "updated unrelated description"
    assert (
        _snapshot_hash(build_canonical_source_snapshot(canonical_claim, canonical_lines, adjustments))
        == canonical_with_new_date
    )


def _snapshot_with_remittance(items):
    base = build_staged_source_snapshot(*_staged_rows())
    base["accepted_remittance"] = build_accepted_remittance_section(items)
    return _snapshot_hash(base)


def _canonical_snapshot_with_remittance(items):
    claim, lines, adjustments = _canonical_rows()
    base = build_canonical_source_snapshot(claim, lines, adjustments)
    base["accepted_remittance"] = build_accepted_remittance_section(items)
    return _snapshot_hash(base)


def _accepted_remittance_item(amount: str = "70.00", *, batch="batch-a", adjudication="adj-a", correction_state="ACTIVE", ruleset="match-v1"):
    return {
        "batch": {"batch_id": batch, "content_sha256": "a" * 64, "contract_version": "1.0"},
        "transaction": {"transaction_id": "tx-a", "provider_adjustments": []},
        "adjudication": {"adjudication_id": adjudication, "adjudication_version": "1.0", "evidence": {"paid": Decimal(amount), "allowed": None}, "correction_state": {"event_type": "ORIGINAL", "chain_state": correction_state, "predecessor_event_ids": []}},
        "matching": {"status": "MATCHED", "ruleset_version": ruleset, "accepted_target": {"source_type": "STAGED", "claim_intake_id": "intake-1"}, "evidence": []},
        "reconciliations": [],
    }


def test_accepted_remittance_changes_a02_snapshot_hash_and_identical_evidence_is_stable():
    evidence = _accepted_remittance_item()
    assert _snapshot_with_remittance([evidence]) == _snapshot_with_remittance([deepcopy(evidence)])
    assert _snapshot_with_remittance([evidence]) != _snapshot_with_remittance([_accepted_remittance_item("71.00")])
    assert _snapshot_with_remittance([evidence]) != _snapshot_with_remittance([_accepted_remittance_item(ruleset="match-v2")])
    assert _snapshot_with_remittance([evidence]) != _snapshot_with_remittance([_accepted_remittance_item(correction_state="REVERSED")])
    assert _canonical_snapshot_with_remittance([evidence]) == _canonical_snapshot_with_remittance([deepcopy(evidence)])
    assert _canonical_snapshot_with_remittance([evidence]) != _canonical_snapshot_with_remittance([_accepted_remittance_item("71.00")])
    with_cas = deepcopy(evidence)
    with_cas["adjudication"]["evidence"]["adjustments"] = [{
        "adjustment_id": "cas-1",
        "scope": "CLAIM",
        "group_code": "CO",
        "carc": "45",
        "amount": {"amount": "-5.00", "currency": "USD"},
    }]
    changed_cas = deepcopy(with_cas)
    changed_cas["adjudication"]["evidence"]["adjustments"][0]["amount"]["amount"] = "-6.00"
    assert _snapshot_with_remittance([with_cas]) == _snapshot_with_remittance([deepcopy(with_cas)])
    assert _snapshot_with_remittance([with_cas]) != _snapshot_with_remittance([changed_cas])


def test_remittance_collection_order_does_not_change_a02_snapshot_hash():
    first = _accepted_remittance_item(batch="batch-a", adjudication="adj-a")
    second = _accepted_remittance_item(batch="batch-b", adjudication="adj-b")
    assert _snapshot_with_remittance([first, second]) == _snapshot_with_remittance([second, first])


def test_nested_remittance_evidence_order_does_not_change_hash_and_old_snapshot_is_unchanged():
    item = _accepted_remittance_item()
    item["adjudication"]["evidence"]["source_refs"] = [
        {"segment_id": "CLP", "segment_ordinal": 12, "scope": "CLAIM"},
        {"segment_id": "CAS", "segment_ordinal": 14, "scope": "CLAIM"},
    ]
    original = _snapshot_with_remittance([item])
    prior_snapshot = build_staged_source_snapshot(*_staged_rows())
    prior_snapshot["accepted_remittance"] = build_accepted_remittance_section([item])
    prior_copy = deepcopy(prior_snapshot)
    prior_canonical = canonicalize_snapshot(prior_snapshot)[1]
    prior_hash = canonicalize_snapshot(prior_snapshot)[2]
    reordered = deepcopy(item)
    reordered["adjudication"]["evidence"]["source_refs"].reverse()
    assert _snapshot_with_remittance([item]) == _snapshot_with_remittance([reordered])
    assert _snapshot_with_remittance([_accepted_remittance_item("71.00")]) != original
    assert prior_snapshot == prior_copy
    changed_snapshot = build_staged_source_snapshot(*_staged_rows())
    changed_snapshot["accepted_remittance"] = build_accepted_remittance_section([_accepted_remittance_item("71.00")])
    assert canonicalize_snapshot(prior_snapshot)[1] == prior_canonical
    assert canonicalize_snapshot(prior_snapshot)[2] == prior_hash
    assert canonicalize_snapshot(changed_snapshot)[2] != prior_hash


@pytest.mark.parametrize("status", ["UNMATCHED", "AMBIGUOUS", "CONFLICT", "DUPLICATE_REVIEW", "REJECTED"])
def test_unaccepted_remittance_is_excluded_from_a02_snapshot_projection(status):
    payload = {"result": {"target": {"source_type": "STAGED", "claim_intake_id": "intake-1"}}}
    target = accepted_target_for_claim(status=status, decision_payload=payload, source_type="STAGED", source_id="intake-1")
    assert target is None
    assert _snapshot_with_remittance([]) == _snapshot_with_remittance([] if target is None else [_accepted_remittance_item()])


def test_rejected_target_does_not_enter_a02_snapshot_projection():
    payload = {"accepted_target": {"source_type": "STAGED", "claim_intake_id": "other-claim"}}
    assert accepted_target_for_claim(status="MATCHED", decision_payload=payload, source_type="STAGED", source_id="intake-1") is None


def test_a02_projection_reads_only_latest_accepted_matching_decisions_and_is_order_stable():
    source_id = "intake-1"
    batch_id = "00000000-0000-4000-8000-000000000002"
    transaction_id = "00000000-0000-4000-8000-000000000003"

    class Result:
        def __init__(self, rows):
            self.rows = rows

        def all(self):
            return self.rows

    class FakeDb:
        def __init__(self, rows):
            self.rows = rows
            self.records = [record for record, _ in rows]
            self.objects = {}
            for record, _ in rows:
                self.objects[("batch", record.batch_id)] = SimpleNamespace(
                    batch_id=record.batch_id,
                    artifact_id=uuid5(NAMESPACE_URL, str(record.batch_id)),
                    source_file_sha256="a" * 64,
                    contract_payload=_valid_remittance_contract(uuid5(NAMESPACE_URL, str(record.batch_id)), "a" * 64),
                )
                self.objects[("transaction", record.transaction_id)] = SimpleNamespace(
                    transaction_id=record.transaction_id,
                    transaction_control_number="0001",
                    evidence_payload={"payment_amount": None, "provider_adjustments": []},
                )

        def execute(self, _statement):
            return Result(self.rows)

        def get(self, model, key):
            name = "batch" if model.__name__ == "RemittanceBatchRecord" else "transaction"
            return self.objects.get((name, key))

        def scalars(self, _statement):
            entity = _statement.column_descriptions[0]["entity"]
            if entity.__name__ == "RemittanceAdjudicationRecord":
                return Result(self.records)
            return Result([])

        def scalar(self, _statement):
            return None

    def decision_record(adjudication_id, status, amount):
        record = SimpleNamespace(
            batch_id=batch_id,
            transaction_id=transaction_id,
            adjudication_id=adjudication_id,
            evidence_payload={"payer_paid_amount": {"amount": amount}, "service_lines": [], "lineage": {"event_type": "ORIGINAL", "chain_state": "ACTIVE", "predecessor_event_ids": []}},
        )
        decision = SimpleNamespace(
            status=status,
            ruleset_version="match-v1",
            decision_payload={"result": {"target": {"source_type": "STAGED", "claim_intake_id": source_id}, "evidence": []}},
        )
        return record, decision

    accepted = decision_record("accepted-1", "MATCHED", "10.00")
    unmatched = decision_record("unmatched-1", "UNMATCHED", "90.00")
    section_a = accepted_remittance_snapshot(FakeDb([accepted, unmatched]), source_type="STAGED", source_id=source_id)
    section_b = accepted_remittance_snapshot(FakeDb([unmatched, accepted]), source_type="STAGED", source_id=source_id)
    assert section_a == section_b
    assert [item["adjudication"]["adjudication_id"] for item in section_a["adjudications"]] == ["accepted-1"]
    assert [item["adjudication"]["adjudication_id"] for item in section_a["active_adjudications"]] == ["accepted-1"]

    base = build_staged_source_snapshot(*_staged_rows())
    base["accepted_remittance"] = section_a
    hash_a = _snapshot_hash(base)
    changed = deepcopy(accepted)
    changed[0].evidence_payload["payer_paid_amount"]["amount"] = "11.00"
    changed_section = accepted_remittance_snapshot(FakeDb([changed, unmatched]), source_type="STAGED", source_id=source_id)
    changed_snapshot = build_staged_source_snapshot(*_staged_rows())
    changed_snapshot["accepted_remittance"] = changed_section
    assert _snapshot_hash(changed_snapshot) != hash_a


def test_a02_projection_keeps_correction_history_but_selects_only_active_replacement():
    source_id = "intake-1"
    batch_ids = [
        "00000000-0000-4000-8000-000000000101",
        "00000000-0000-4000-8000-000000000102",
        "00000000-0000-4000-8000-000000000103",
    ]
    transaction_ids = [
        "00000000-0000-4000-8000-000000000201",
        "00000000-0000-4000-8000-000000000202",
        "00000000-0000-4000-8000-000000000203",
    ]
    lineages = [
        {
            "event_type": "ORIGINAL", "chain_state": "REVERSED",
            "predecessor_event_ids": [], "link_ruleset_version": "lineage-v1",
            "link_evidence_refs": [{"segment_id": "CLP", "segment_ordinal": 1}],
        },
        {
            "event_type": "REVERSAL", "chain_state": "SUPERSEDED",
            "predecessor_event_ids": ["original"], "reverses_adjudication_id": "original",
            "link_ruleset_version": "lineage-v1",
            "link_evidence_refs": [{"segment_id": "CLP", "segment_ordinal": 2}],
        },
        {
            "event_type": "REPLACEMENT", "chain_state": "ACTIVE",
            "predecessor_event_ids": ["reversal"], "replaces_adjudication_id": "reversal",
            "link_ruleset_version": "lineage-v1",
            "link_evidence_refs": [{"segment_id": "CLP", "segment_ordinal": 3}],
        },
    ]
    ids = ["original", "reversal", "replacement"]
    records = []
    decisions = []
    objects = {}
    for index, (batch_id, transaction_id, adjudication_id, lineage) in enumerate(
        zip(batch_ids, transaction_ids, ids, lineages)
    ):
        record = SimpleNamespace(
            record_id=uuid4(), batch_id=batch_id, transaction_id=transaction_id,
            adjudication_id=adjudication_id,
            evidence_payload={
                "lineage": lineage,
                "payer_paid_amount": {"amount": f"{70 + index}.00"},
                "service_lines": [],
            },
        )
        decision = SimpleNamespace(
            status="MATCHED", ruleset_version="match-v1",
            decision_payload={"result": {
                "target": {"source_type": "STAGED", "claim_intake_id": source_id},
                "evidence": [],
            }},
        )
        records.append(record)
        decisions.append(decision)
        objects[("batch", batch_id)] = SimpleNamespace(
            batch_id=batch_id, source_file_sha256=str(index) * 64,
            artifact_id=uuid5(NAMESPACE_URL, str(batch_id)),
            contract_payload=_valid_remittance_contract(uuid5(NAMESPACE_URL, str(batch_id)), str(index) * 64),
        )
        objects[("transaction", transaction_id)] = SimpleNamespace(
            transaction_id=transaction_id,
            transaction_control_number=f"00{index + 1}",
            evidence_payload={"payment_amount": None, "provider_adjustments": []},
        )

    class Result:
        def __init__(self, rows):
            self.rows = rows

        def all(self):
            return self.rows

    class FakeDb:
        def execute(self, _statement):
            return Result(list(zip(records, decisions)))

        def scalars(self, statement):
            entity = statement.column_descriptions[0]["entity"]
            return Result(records if entity.__name__ == "RemittanceAdjudicationRecord" else [])

        def scalar(self, _statement):
            return None

        def get(self, model, key):
            name = "batch" if model.__name__ == "RemittanceBatchRecord" else "transaction"
            return objects.get((name, str(key))) or objects.get((name, key))

    section = accepted_remittance_snapshot(
        FakeDb(), source_type="STAGED", source_id=source_id
    )

    assert [item["adjudication"]["adjudication_id"] for item in section["adjudications"]] == ids
    assert [item["adjudication"]["adjudication_id"] for item in section["active_adjudications"]] == ["replacement"]
    assert [item["adjudication"]["active_for_payment"] for item in section["adjudications"]] == [False, False, True]
    assert all(
        item["adjudication"]["lineage_validation"]["status"] == "VALIDATED"
        for item in section["adjudications"]
    )


def test_persist_analysis_still_rejects_a_stale_source_hash(monkeypatch):
    locked_source = SimpleNamespace(snapshot_hash="current-source-hash")
    monkeypatch.setattr(
        analysis_persistence,
        "acquire_locked_staged_source",
        lambda db, intake_id: locked_source,
    )
    db = MagicMock()

    with pytest.raises(StaleSourceConflictError, match="Source claim mutated"):
        persist_claim_analysis(
            db,
            intake_id=uuid4(),
            analysis_status="FAILED",
            expected_snapshot_hash="previous-source-hash",
        )

    db.rollback.assert_called_once()


def test_persisting_changed_remittance_snapshot_appends_version_without_overwriting_history(
    monkeypatch,
):
    """Exercise A02 version append behavior without a database session or migrations."""
    intake_id = uuid4()
    prior_snapshot = {
        "snapshot_schema_version": "1.0",
        "source_type": "STAGED",
        "accepted_remittance": build_accepted_remittance_section(
            [_accepted_remittance_item("70.00")]
        ),
    }
    prior_canonical, prior_hash = canonicalize_snapshot(prior_snapshot)[1:]
    historical = SimpleNamespace(
        analysis_id=uuid4(),
        analysis_version=1,
        is_latest=True,
        source_snapshot=deepcopy(prior_snapshot),
        source_snapshot_canonical=prior_canonical,
        source_snapshot_hash=prior_hash,
    )
    changed_snapshot = {
        "snapshot_schema_version": "1.0",
        "source_type": "STAGED",
        "accepted_remittance": build_accepted_remittance_section(
            [_accepted_remittance_item("71.00")]
        ),
    }
    changed_canonical, changed_hash = canonicalize_snapshot(changed_snapshot)[1:]
    locked = SimpleNamespace(
        target_type="STAGED",
        snapshot=changed_snapshot,
        canonical_text=changed_canonical,
        snapshot_hash=changed_hash,
        dispute_id=None,
        claim_id=intake_id,
        line_id_by_number={},
    )
    monkeypatch.setattr(
        analysis_persistence,
        "acquire_locked_staged_source",
        lambda _db, _intake_id: locked,
    )

    class Result:
        def __init__(self, *, row=None, version=None):
            self.row = row
            self.version = version

        def scalar_one_or_none(self):
            return self.row

        def scalar_one(self):
            return self.version

    db = MagicMock()
    # Call order: SET LOCAL, prior latest, max version, then the latest-row update.
    execute_results = iter(
        [MagicMock(), Result(row=historical), Result(version=1)]
    )

    def execute(_statement):
        try:
            return next(execute_results)
        except StopIteration:
            historical.is_latest = False
            return MagicMock()

    db.execute.side_effect = execute
    persisted_rows = []
    db.add.side_effect = persisted_rows.append

    new_analysis = persist_claim_analysis(
        db,
        intake_id=intake_id,
        analysis_status="FAILED",
        expected_snapshot_hash=changed_hash,
    )

    assert new_analysis.analysis_version == 2
    assert new_analysis.is_latest is True
    assert new_analysis.source_snapshot_hash == changed_hash
    assert new_analysis.source_snapshot_hash != historical.source_snapshot_hash
    assert historical.analysis_version == 1
    assert historical.is_latest is False
    assert historical.source_snapshot == prior_snapshot
    assert historical.source_snapshot_canonical == prior_canonical
    assert historical.source_snapshot_hash == prior_hash
    assert persisted_rows == [new_analysis]
