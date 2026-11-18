# A02 Payment Anomaly Detection ML

## Assessment and implementation plan

Initial repository inspection found the robust MAD/CMS PUF statistical
baseline, but no Isolation Forest implementation, model artifact, reviewed
training dataset, or D1 ML design/traceability document. The existing normalized remittance
projection provides evidence-quality and correction-lineage statuses. A02
analysis details are JSON-backed and hydrated through its retrieval API, so ML
provenance can be added without a database migration.

The implementation adds an offline unsupervised training/evaluation workflow,
strictly gates inference, preserves the existing baseline, and records the
result separately. No application database was queried for training or tests.

## Problem and model

This is unsupervised ranking of payment behavior within one validated peer
cohort. There is no representative, provenance-reviewed real labeled set in
the repository. A controlled synthetic benchmark now carries scenario labels
only for evaluation; those labels never enter model fitting, features, or
threshold selection. Isolation Forest is a candidate review signal, not a
fraud classifier, definitive underpayment decision, or production capability.

The existing MAD/CMS PUF result remains independent. `anomaly` and its
`detection_method` continue to describe that statistical baseline.
`anomaly.ml_results[]` carries the separate ML status, score, threshold, scope,
and provenance. Results are review indicators only; the two methods are not
silently combined.

## Evidence and feature contract

Training CSVs use exactly the `PaymentTrainingRecord` fields in
`payment_anomaly_ml.py`. The record includes an opaque unique `record_id`, an
adjudication date used only for temporal splitting, scope, currency, one peer
cohort key, evidence and attribution statuses, validated active-leaf flags,
and source billed/allowed/paid Decimals. Extra columns are rejected. Record IDs,
cohort keys, dates, currency, and scope are metadata, never model features.
The live cohort key is `PAYER:<payer-id>|CPT:<service-code>|POS:<place-of-service>`
(`UNKNOWN` or `ALL` when that identifier is absent); use the exact same key in
the training export. Dataset provenance references should be non-sensitive
version/run identifiers, not claim or patient data.

Each model is trained for exactly one scope (`CLAIM` or `SERVICE_LINE`), one
currency, and one cohort. Claim totals and line components are never mixed.
Eligible rows must have complete evidence, consistent currency, exact
attribution, and validated active correction lineage. Duplicate record IDs,
invalid evidence, mixed cohorts, and insufficient rows fail training instead
of being silently dropped.

The fixed feature schema `a02-payment-features-v1` contains:

1. `paid_to_billed_ratio = paid / billed`
2. `paid_to_allowed_ratio = paid / allowed`
3. `contractual_reduction_ratio = (billed - allowed) / billed`

All three ratios are calculated with `Decimal`; conversion to finite numeric
model inputs happens only afterward. Missing/non-finite amounts, nonpositive
denominators, invalid currency, incomplete or conflicting evidence, unvalidated
lineage, and ambiguous attribution produce `INSUFFICIENT_EVIDENCE`. Negative
active payments are not scored by either detector or used for training because
the contract does not identify their economic meaning from sign alone; A02
retains the financial value and reports anomaly evaluation as not evaluated.
Zero payments remain eligible when the other evidence gates pass; zero is not
itself an anomaly.
CAS, PLB, and adjustment codes are not model features.

The three ratios are not independent:
`paid_to_billed_ratio = paid_to_allowed_ratio * (1 - contractual_reduction_ratio)`
when denominators are positive. This effectively represents two underlying
dimensions more than once in an axis-aligned Isolation Forest. Monetary scale,
units, service dates, CAS amounts/codes, PLB, payer policy, and clinical context
are absent from the model feature vector. The ratios cannot tell a legitimate
low partial payment from an erroneous underpayment when the observed amounts
are identical, nor distinguish an unusually large contractual adjustment from
an incorrectly allowed amount. An extreme payment ratio may also be legitimate
under coordination of benefits or other unmodeled circumstances.

At A02 inference, a payment must be `REMITTANCE_VERIFIED` and complete in the
existing projection; source-only payments, currency conflicts, incomplete
correction chains, and ambiguous service-line matches are not model-scored.
Claim-level payments are not assigned to heterogeneous service lines. The
input snapshot hash and persisted enclosing A02 analysis version are retained
with each ML result.

## Training, evaluation, and release gates

Run the trainer against an explicitly reviewed CSV:

```text
python -m backend.app.modules.provider_preidr.agents.a02_claim_analysis.payment_anomaly_ml <csv> --dataset-kind SYNTHETIC --dataset-provenance <reference> --report <report.json>
```

The dataset kind and provenance reference must be supplied. The CLI writes an
unsupervised evaluation report; `--artifact` optionally saves a model and JSON
manifest. Saved Python model artifacts are executable serialization and must
only be loaded from a trusted, access-controlled location. The loader verifies
the artifact SHA-256, model version, feature-schema version, and explicit
approval status.

Training sorts by adjudication date and holds out the latest 20% of unique
dates; dates do not enter the feature vector. The preprocessing is a fitted
`RobustScaler`, followed by a 200-tree Isolation Forest with fixed random seed,
single-threaded inference, and 5% contamination. The artifact records the
estimator count, effective `max_samples`, scaler quantile range, contamination,
random seed, and score-quantile threshold. The model score is a rank-based tail
indicator, not a probability.

Without labels, evaluation reports:

- Temporal train/holdout dates and counts.
- Pairwise Spearman ranking stability across three fixed seeds.
- Spearman ranking correlation and top-5%-overlap against A02's robust MAD
  max-modified-Z ranking over the three shared ratio features. The comparator
  excludes `paid_amount`, which is not an ML feature.
- Decision agreement after deterministic 1% feature perturbations.
- Holdout score behavior and the threshold configuration.

No supervised metrics or human-review labels are fabricated. The initial
automated release gates require at least 500 training records, 100 temporal
holdout records, seed-rank stability of at least 0.90, and 1% perturbation
decision agreement of at least 0.95. Even when those checks pass, a real-data
model remains `PENDING_REVIEW`; a recorded external approval reference is
required before the artifact loader permits inference. Synthetic datasets are
always blocked from inference.

### Previous zero-detection diagnosis

The earlier 120-row test fixture was ordered with 96 ordinary observations
before 24 later holdout observations; only its final 12 rows used the
constructed low-payment pattern. Thus the fitting data contained no such
pattern, but the holdout anomalies were identical copies of one three-feature
point: `(paid/billed=0.03, paid/allowed=0.05, contractual_reduction=0.40)`.
For seed 42, its Isolation Forest raw score was `-0.560777`; the 5th-percentile
in-sample fit threshold was `-0.568055`. Since a smaller raw score is more
anomalous and the implementation tests `raw_score < threshold`, none of those
points crossed the decision boundary. This is the direct cause of the
zero-detection result.

This is not evidence that the solution is simply a larger contamination
parameter. The score was on the non-anomalous side of the trained cutoff, and
the feature vector has algebraically dependent ratios and a nearly fixed
adjustment ratio. A larger cutoff can trade false positives for recall; it
cannot establish that the newly flagged records are incorrect payments.
Contamination configures the estimator and the code's separate training-score
quantile threshold; the estimator's own `offset_` is not used for inference.
The prior 96/24 fixture reported rank stability `0.998`, MAD rank correlation
`0.757`, top-5% overlap `0`, perturbation agreement `1.0`, and holdout
anomaly rate `0`. Stability and MAD agreement are ranking diagnostics, not
detection-quality metrics.

### Controlled synthetic diagnostic benchmark

Run the offline-only benchmark with:

```text
python -m backend.app.modules.provider_preidr.agents.a02_claim_analysis.payment_anomaly_benchmark --seed 20261112
```

It generates 400 normal-only training cases and 88 later eligible holdout
cases (40 normal, 48 labeled anomaly), with eight cases per scenario. The
training rows have no labels; the holdout labels are stored only in benchmark
metadata and used after scoring for metrics. The model's existing chronological
split fits the earlier 80% of these training rows; it does not see holdout
features or labels during fitting or threshold selection. All approaches share
the same fit reference rows and eligible holdout cases. Five additional
ineligible evidence probes (missing payment, currency conflict, ambiguous
attribution, incomplete evidence, and unsupported negative payment) must
remain unscored.

Normal holdout scenarios: typical, partial, low-but-legitimate payment,
different claim size, and a high billed-to-allowed reduction. Labeled
evaluation-only anomalies: severe underpayment, unusually low paid-to-allowed,
unusually low paid-to-billed, complete-evidence zero payment, extreme
billed-to-allowed reduction, and unusually high payment ratio. These labels
are designed test cases, not financial-contract or payer-policy conclusions.
In particular, the benchmark deliberately places a legitimate low payment
near an anomalous low-payment scenario to measure the feature ambiguity.

The deterministic rule is benchmark-only and fixed before evaluation:
`paid == 0 OR paid / allowed <= 0.05` for eligible evidence. It is not a
production rule or a universal definition of underpayment. MAD uses A02's
existing strict modified-Z threshold of `2.0`; its dollar and ratio features
use A02's current dispersion floors. Isolation Forest uses each seeded model's
existing 5th-percentile in-sample fit-score threshold. Precision, recall, F1,
and false-positive rate are meaningful only against the synthetic scenario
labels, not as estimates of real-world performance.

Seed results for Isolation Forest (`TP=8`, `FP=0`, `FN=40`, `TN=40` on seeds
42 and 43; `TP=0`, `FP=0`, `FN=48`, `TN=40` on seed 44) yield mean precision
`0.667`, recall `0.111`, F1 `0.190`, and false-positive rate `0.000`. Seeds 42
and 43 flagged only the unusual-high-payment-ratio category; seed 44 flagged
none. All three seeds detected zero severe underpayments, zero-payment cases,
and low-payment categories. MAD flagged some high ratios and adjustment
patterns but missed severe and zero payments.

| Approach | Threshold | Precision | Recall | F1 | False-positive rate | Detection summary |
|---|---:|---:|---:|---:|---:|---|
| Isolation Forest (mean, 3 seeds) | 5th percentile of fit scores | 0.667 | 0.111 | 0.190 | 0.000 | Seed sensitivity; only high-payment-ratio cases detected |
| A02 MAD baseline | modified-Z > 2.0 | 0.571 | 0.250 | 0.348 | 0.225 | 0% severe/zero; 100% high-ratio; 38% extreme-reduction |
| Deterministic severe-payment rule | zero or paid/allowed <= 0.05 | 1.000 | 0.333 | 0.500 | 0.000 | 100% severe/zero; does not detect other categories |

These are synthetic-only results from benchmark version
`a02-payment-anomaly-benchmark-v1`, seed `20261112`. The exact per-seed,
per-category, ineligible-case, and score-distribution results are available
from the benchmark command. They must not be read as real-world accuracy.

Threshold sensitivity shows why simply increasing the Isolation Forest cutoff
is unsafe: at the 1st percentile it detected `0/48` anomalies; at the 5th it
detected `8/48` with `0/40` false positives; at the 10th and 20th it detected
`16/48` but also flagged `8/40` normal cases (20% false-positive rate). The
extra detections were not low-payment cases. MAD's existing 2.0 threshold had
`12/48` true positives and `9/40` false positives; lowering it to 1.5 raised
recall to `17/48` but false positives to `16/40`. No threshold was selected
from the holdout labels.

The benchmark does not justify changing Isolation Forest features, estimator
parameters, or A02 MAD behavior. It documents the current model's poor
low-payment detection and supports preferring separately reviewed, explicit
financial rules for narrowly defined severe conditions over presenting this
model as an underpayment detector.

The repository still contains no representative, provenance-verified
claim-payment training data. The earlier 96/24 unit fixture and the controlled
benchmark are synthetic only. Neither establishes real-world accuracy or
shows that the candidate reliably separates valid adjustments, underpayments,
or recoupments. Synthetic artifacts remain blocked from inference.

## Versioning, persistence, API, and failure behavior

Each ML result records model name/version, deterministic artifact ID, optional
artifact hash, feature-schema version, training dataset fingerprint and
provenance reference, training timestamp, evaluation-report version, inference
timestamp, input snapshot hash, enclosing A02 analysis version, scope,
currency, peer cohort, evaluated features, score, and decision thresholds.
Training records and identifiers are not copied into the model artifact.

The result is persisted in existing A02 analysis-details JSON and exposed
additively in the hydrated A02 response. Idempotency ignores only inference
timestamp and the enclosing analysis-version bookkeeping; model, dataset,
feature, score, and decision changes remain part of the persisted result. A02
history remains append-only. No schema migration was needed.

`MODEL_UNAVAILABLE`, `INSUFFICIENT_EVIDENCE`, `NOT_EVALUATED`, and
`EVALUATION_GATE_FAILED` are explicit no-score statuses. They never inherit a
MAD score or zero. The normal A02 detector has no approved model configured in
this repository, so it reports model unavailability for otherwise eligible
evidence. An approved artifact can be supplied by constructing
`PaymentAnomalyDetector(ml_model=load_approved_model(path),
enable_experimental_ml=True)` and passing that detector through the existing
`run_a02_analysis_pipeline` injection point. The explicit experimental flag is
off by default, including when a model object is injected. It is intended for
isolated evaluation only; no application code automatically loads a model,
trains a model, or enables this flag.

## Requirements traceability

| Requirement | Status | Evidence / limitation |
|---|---|---|
| Unsupervised model, explicit features, Decimal derivation, evidence gates | Implemented and tested | `payment_anomaly_ml.py`; synthetic unit tests |
| Temporal separation, deterministic training/inference, versioned artifact | Implemented and tested | Fixed seeds; strict schema and artifact manifest |
| Unlabeled evaluation and MAD comparison | Implemented but not sufficiently validated | Synthetic evaluation only; no ground truth |
| Inference status and MAD/ML distinction | Implemented and tested | Additive `ml_results`; default model is unavailable |
| Production-disabled inference default | Implemented and tested | Model injection alone cannot enable inference; experimental flag defaults off |
| Controlled scenario benchmark and labeled metrics | Implemented and tested | Synthetic labels are evaluation-only; no real-world performance claim |
| Snapshot/version provenance and immutable idempotency | Implemented and tested | JSON persistence; volatile timestamp/version excluded from fingerprint |
| Real-data model evaluation and production release approval | Blocked by missing data | No representative, reviewed training cohort in the repository |
| Supervised metrics / expert-review outcomes | Blocked by missing data | No reliable labels or review feedback |
| Production inference | Blocked by missing data | No real-data artifact has passed release review |
| UI presentation changes | Not implemented | Separate UI task; consumers should display baseline and ML status independently |
| X12/payer-guide semantic labeling | Not implemented | Requires licensed implementation-guide and payer-specific review |

## Known limitations and future work

- The synthetic cohort is not representative and cannot certify real-world
  model performance.
- Peer cohort construction and dataset provenance must be reviewed by the
  training-data owner before a `REAL` dataset is trusted.
- The initial model requires complete allowed, billed, and paid values. Adding
  missing-value imputation or additional evidence features requires a new
  feature-schema version and evaluation.
- Negative payments are deliberately not scored until event context can
  distinguish valid recoupments/reversals from other signed adjustments.
- Model artifacts use Python serialization; never load an untrusted artifact.
- UI consumers need a separate change to display model status, score, and
  provenance without presenting an anomaly as confirmed fraud or underpayment.
- Licensed X12 implementation-guide semantics and payer companion guides are
  external dependencies. This model does not add X12 conformance.
