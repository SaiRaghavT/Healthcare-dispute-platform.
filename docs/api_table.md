| # | Method | Endpoint | Module / Agent | Authentication | Purpose | Status |
|---|---|---|---|---|---|---|
| 1 | GET | /health | System / Health | Public | Health check | **PASS** |
| 2 | POST | /api/v1/auth/login | Human Authentication | Public | login_endpoint | **PASS** |
| 3 | GET | /api/v1/auth/csrf | Human Authentication | Public | login_csrf | **PASS** |
| 4 | POST | /api/v1/auth/refresh | Human Authentication | Public | refresh_endpoint | **PASS** |
| 5 | POST | /api/v1/auth/logout | Human Authentication | Public | logout_endpoint | **PASS** |
| 6 | GET | /api/v1/auth/me | Human Authentication | Authenticated Human / JWT | current_user | **PASS** |
| 7 | GET | /api/v1/auth/me/authorization | Human Authentication | Authenticated Human / JWT | current_authorization | **PASS** |
| 8 | GET | /api/v1/provider-preidr/claim-approvals | A01 Claim Intake & Staging | Authorized (Role / Permission Check) | claim_approval_queue | **PASS** |
| 9 | GET | /api/v1/provider-preidr/claim-intakes/{intake_id}/approval-history | A01 Claim Intake & Staging | Authorized (Role / Permission Check) | claim_approval_history | **PASS** |
| 10 | POST | /api/v1/provider-preidr/claim-intakes/{intake_id}/approval | A01 Claim Intake & Staging | Authorized (Role / Permission Check) | decide_intake_approval | **PASS** |
| 11 | GET | /api/v1/provider-preidr/claims | A01 Claim Intake & Staging | Authorized (Role / Permission Check) | List staged and canonical claims | **PASS** |
| 12 | POST | /api/v1/provider-preidr/claims/intake | A01 Claim Intake & Staging | Authorized (Role / Permission Check) | Receive and stage a FHIR Claim | **PASS** |
| 13 | POST | /api/v1/provider-preidr/disputes/{dispute_id}/claims | A01 Claim Intake & Staging | Authorized (Role / Permission Check) | Receive a claim for an existing dispute | **PASS** |
| 14 | GET | /api/v1/provider-preidr/claim-intakes | A01 Claim Intake & Staging | Public | List staged claim intakes | **PASS** |
| 15 | GET | /api/v1/provider-preidr/claim-intakes/{intake_id} | A01 Claim Intake & Staging | Public | Get staged claim intake details | **PASS** |
| 16 | GET | /api/v1/provider-preidr/disputes/{dispute_id}/claims | A01 Claim Intake & Staging | Public | List claims associated with a dispute | **PASS** |
| 17 | GET | /api/v1/provider-preidr/disputes/{dispute_id}/claims/{dispute_claim_id} | A01 Claim Intake & Staging | Public | Get a specific claim associated with a dispute | **PASS** |
| 18 | POST | /api/v1/provider-preidr/organizations/{provider_id}/claim-submissions | Canonical Claims (A01/A02/Dispute) | Authorized (Role / Permission Check) | Raw submission boundary: authenticate before validation/quarantine. | **PASS** |
| 19 | POST | /api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/dispute-link | Canonical Claims (A01/A02/Dispute) | Authorized (Role / Permission Check) | link_dispute | **PASS** |
| 20 | POST | /api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/remittance-associations | Canonical Claims (A01/A02/Dispute) | Authorized (Role / Permission Check) | associate_remittance | **PASS** |
| 21 | POST | /api/v1/provider-preidr/organizations/{provider_id}/claim-imports | Canonical Claims (A01/A02/Dispute) | Authorized (Role / Permission Check) | FHIR API and JSON-file imports share this A01 contract; no direct DB writes by connectors. | **PASS** |
| 22 | POST | /api/v1/provider-preidr/organizations/{provider_id}/claim-intakes/{intake_id}/duplicate-review | Canonical Claims (A01/A02/Dispute) | Authorized (Role / Permission Check) | review_duplicate | **PASS** |
| 23 | POST | /api/v1/provider-preidr/organizations/{provider_id}/claim-intakes/{intake_id}/registration | Canonical Claims (A01/A02/Dispute) | Authorized (Role / Permission Check) | register_claim | **PASS** |
| 24 | POST | /api/v1/provider-preidr/organizations/{provider_id}/claim-intakes/{intake_id}/revision-registration | Canonical Claims (A01/A02/Dispute) | Authorized (Role / Permission Check) | register_revision | **PASS** |
| 25 | GET | /api/v1/provider-preidr/organizations/{provider_id}/claim-intakes/duplicate-review | Canonical Claims (A01/A02/Dispute) | Authorized (Role / Permission Check) | duplicate_queue | **PASS** |
| 26 | GET | /api/v1/provider-preidr/organizations/{provider_id}/canonical-claims | Canonical Claims (A01/A02/Dispute) | Authorized (Role / Permission Check) | list_claims | **PASS** |
| 27 | GET | /api/v1/provider-preidr/organizations/{provider_id}/claim-intakes/{intake_id}/history | Canonical Claims (A01/A02/Dispute) | Authorized (Role / Permission Check) | intake_history | **PASS** |
| 28 | POST | /api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/analysis | Canonical Claims (A01/A02/Dispute) | Authorized (Role / Permission Check) | analyze_claim | **PASS** |
| 29 | GET | /api/v1/provider-preidr/organizations/{provider_id}/canonical-claims/{claim_id}/analysis/history | Canonical Claims (A01/A02/Dispute) | Authorized (Role / Permission Check) | analysis_history | **PASS** |
| 30 | POST | /api/v1/provider-preidr/claim-intakes/{intake_id}/analysis | A02 Claim Analysis | Authorized (Role / Permission Check) | Run DIAGNOSTIC PREVIEW analysis for a staged claim | **PASS** |
| 31 | POST | /api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis | A02 Claim Analysis | Authorized (Role / Permission Check) | Run analysis for a canonical dispute claim | **PASS** |
| 32 | GET | /api/v1/provider-preidr/analysis/{analysis_id} | A02 Claim Analysis | Authorized (Role / Permission Check) | Retrieve persisted analysis by ID | **PASS** |
| 33 | GET | /api/v1/provider-preidr/claim-intakes/{intake_id}/analysis/latest | A02 Claim Analysis | Authorized (Role / Permission Check) | Retrieve latest analysis for a staged claim | **PASS** |
| 34 | GET | /api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis/latest | A02 Claim Analysis | Authorized (Role / Permission Check) | Retrieve latest analysis for a canonical dispute claim | **PASS** |
| 35 | GET | /api/v1/provider-preidr/claim-intakes/{intake_id}/analysis/history | A02 Claim Analysis | Authorized (Role / Permission Check) | Retrieve analysis version history for a staged claim | **PASS** |
| 36 | GET | /api/v1/provider-preidr/dispute-claims/{dispute_claim_id}/analysis/history | A02 Claim Analysis | Authorized (Role / Permission Check) | Retrieve analysis version history for a canonical dispute claim | **PASS** |
| 37 | POST | /api/v1/provider-preidr/analysis/{analysis_id}/underpayment | A03 Underpayment Detection | Authorized (Role / Permission Check) | Execute underpayment assessment for a persisted A02 analysis | **PASS** |
| 38 | POST | /api/v1/provider-preidr/underpayment/assess | A03 Underpayment Detection | Authorized (Role / Permission Check) | Execute underpayment assessment via request payload | **PASS** |
| 39 | GET | /api/v1/provider-preidr/underpayment/{assessment_id} | A03 Underpayment Detection | Authorized (Role / Permission Check) | Retrieve persisted underpayment assessment by ID | **PASS** |
| 40 | GET | /api/v1/provider-preidr/analysis/{analysis_id}/underpayment/latest | A03 Underpayment Detection | Authorized (Role / Permission Check) | Retrieve latest underpayment assessment for a claim analysis | **PASS** |
| 41 | GET | /api/v1/provider-preidr/analysis/{analysis_id}/underpayment/history | A03 Underpayment Detection | Authorized (Role / Permission Check) | Retrieve underpayment assessment version history for a claim analysis | **PASS** |
| 42 | POST | /api/v1/provider-preidr/canonical-analysis/{analysis_id}/underpayment | A03 Underpayment Detection | Authorized (Role / Permission Check) | execute_independent_underpayment | **PASS** |
| 43 | GET | /api/v1/provider-preidr/canonical-analysis/{analysis_id}/underpayment/latest | A03 Underpayment Detection | Authorized (Role / Permission Check) | read_independent_underpayment | **PASS** |
| 44 | GET | /api/v1/provider-preidr/canonical-analysis/{analysis_id}/underpayment/history | A03 Underpayment Detection | Authorized (Role / Permission Check) | read_independent_underpayment | **PASS** |
| 45 | POST | /api/v1/provider-preidr/remittance-batches | Remittance Evidence & Reconciliation | Public | create_remittance_batch | **PASS** |
| 46 | POST | /api/v1/provider-preidr/remittance-artifacts | Remittance Evidence & Reconciliation | Public | upload_remittance_artifact | **PASS** |
| 47 | GET | /api/v1/provider-preidr/remittance-artifacts/{artifact_id}/projection | Remittance Evidence & Reconciliation | Public | Recompute an unverified projection from an immutable artifact for its uploader. | **PASS** |
| 48 | GET | /api/v1/provider-preidr/remittance-artifacts/{artifact_id} | Remittance Evidence & Reconciliation | Public | retrieve_remittance_artifact | **PASS** |
| 49 | GET | /api/v1/provider-preidr/remittance-batches | Remittance Evidence & Reconciliation | Public | list_remittance_batches | **PASS** |
| 50 | GET | /api/v1/provider-preidr/remittance-batches/{batch_id} | Remittance Evidence & Reconciliation | Public | get_remittance_batch | **PASS** |
| 51 | GET | /api/v1/provider-preidr/remittance-transactions/{transaction_id} | Remittance Evidence & Reconciliation | Public | Retrieve persisted transaction and adjudication evidence without storage metadata. | **PASS** |
| 52 | GET | /api/v1/provider-preidr/remittance-batches/{batch_id}/validation-findings | Remittance Evidence & Reconciliation | Public | validation_findings | **PASS** |
| 53 | GET | /api/v1/provider-preidr/remittance-batches/{batch_id}/reconciliations | Remittance Evidence & Reconciliation | Public | reconciliation_results | **PASS** |
| 54 | POST | /api/v1/provider-preidr/remittance-transactions/{transaction_id}/reconcile | Remittance Evidence & Reconciliation | Public | Explicitly recalculate from persisted transaction and correction evidence. | **PASS** |
| 55 | GET | /api/v1/provider-preidr/remittance-batches/{batch_id}/correction-history | Remittance Evidence & Reconciliation | Public | correction_history | **PASS** |
| 56 | GET | /api/v1/provider-preidr/remittance-adjudications/{adjudication_id}/correction-history | Remittance Evidence & Reconciliation | Public | cross_batch_correction_history | **PASS** |
| 57 | GET | /api/v1/provider-preidr/remittance-batches/{batch_id}/unmatched-claims | Remittance Evidence & Reconciliation | Public | list_unmatched | **PASS** |
| 58 | POST | /api/v1/provider-preidr/remittance-adjudications/{record_id}/match | Remittance Evidence & Reconciliation | Public | run_adjudication_match | **PASS** |
| 59 | GET | /api/v1/provider-preidr/remittance-adjudications/{record_id}/match-candidates | Remittance Evidence & Reconciliation | Public | get_match_candidates | **PASS** |
| 60 | POST | /api/v1/provider-preidr/remittance-adjudications/{record_id}/match-resolution | Remittance Evidence & Reconciliation | Public | resolve_match | **PASS** |
| 61 | POST | /api/v1/provider-preidr/remittance-batches/{batch_id}/review | Remittance Evidence & Reconciliation | Public | review_remittance_batch | **PASS** |
| 62 | GET | /api/v1/provider-preidr/claim-intakes/{intake_id}/remittance-evidence | Remittance Evidence & Reconciliation | Public | staged_claim_evidence | **PASS** |
| 63 | GET | /api/v1/provider-preidr/dispute-claims/{claim_id}/remittance-evidence | Remittance Evidence & Reconciliation | Public | canonical_claim_evidence | **PASS** |
| 64 | GET | /api/v1/provider-preidr/claim-intakes/{intake_id}/remittance-service-line-evidence | Remittance Evidence & Reconciliation | Public | staged_service_line_evidence | **PASS** |
| 65 | GET | /api/v1/provider-preidr/dispute-claims/{claim_id}/remittance-service-line-evidence | Remittance Evidence & Reconciliation | Public | canonical_service_line_evidence | **PASS** |
| 66 | GET | /api/v1/provider-preidr/remittance-batches/{batch_id}/provider-adjustments | Remittance Evidence & Reconciliation | Public | provider_adjustments | **PASS** |
| 67 | GET | /api/v1/provider-preidr/remittance-associations/pending | Remittance Evidence & Reconciliation | Authenticated Human / JWT | Retrieve pending association proposals requiring human reviewer action. | **PASS** |
| 68 | POST | /api/v1/provider-preidr/remittance-associations/{proposal_id}/decision | Remittance Evidence & Reconciliation | Authenticated Human / JWT | Submit an authorized review decision for an association proposal. | **PASS** |
| 69 | GET | /api/v1/provider-preidr/remittance-associations/decisions | Remittance Evidence & Reconciliation | Authenticated Human / JWT | Retrieve persisted reviewer decisions for audit traceability. | **PASS** |
| 70 | POST | /api/v1/provider-preidr/remittance-artifacts/{artifact_id}/integrate-canonical | Remittance Evidence & Reconciliation | Authenticated Human / JWT | Integrate reviewed and semantically verified 835 evidence into the canonical remittance pipeline. | **PASS** |