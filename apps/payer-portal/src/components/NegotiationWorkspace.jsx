import { useEffect, useState } from 'react'

function StatusPill({ value }) {
  const tone = ['FAILED', 'REJECTED', 'NOT_IMPLEMENTED', 'DISCREPANCIES_FOUND', 'INVALID', 'INCOMPLETE', 'FLAGGED', 'INELIGIBLE', 'OVERDUE', 'CONFLICT', 'BLOCKED', 'NOT_READY', 'FAIL', 'CRITICAL', 'VALIDATION_ERROR', 'CREDENTIALS_MISSING', 'INVALID_RESPONSE', 'UNAVAILABLE', 'EXPIRED', 'REVOKED'].includes(value)
    ? 'danger'
    : ['COMPLETED', 'PASSED', 'VALID', 'VALIDATED', 'ELIGIBLE', 'RECONCILED', 'READY', 'AGREEMENT_REACHED', 'FULFILLED', 'RESOLVED', 'CLOSED', 'AUTHORIZED', 'MATCHES_FOUND', 'FIELDS_EXTRACTED', 'PASS', 'CONFIGURED', 'APPROVED', 'PRODUCTION', 'RECOMMENDED', 'READY_FOR_NEXT_STAGE', 'SUCCEEDED'].includes(value)
      ? 'success'
      : ['OPEN', 'OPEN_NEGOTIATION', 'COUNTEROFFER_PENDING', 'SUBMITTED', 'ASSESSMENT_COMPLETE', 'REVIEW_REQUIRED', 'PENDING_REVIEW', 'PENDING_APPROVAL', 'DRAFT', 'NOT_YET_EFFECTIVE', 'DETERMINATION_RECORDED', 'NEEDS_REVIEW', 'NEEDS_ATTENTION', 'DUE_SOON', 'UNABLE_TO_VALIDATE', 'UNABLE_TO_DETERMINE', 'UNABLE_TO_CALCULATE', 'ALTERNATIVE_PATHWAY', 'READY_FOR_HUMAN_REVIEW', 'UNCONFIGURED', 'NO_RECOMMENDATION', 'HIGH', 'MOCK', 'SYNTHETIC_DEMO', 'NEEDS_MANUAL_REVIEW'].includes(value)
        ? 'info'
        : 'neutral'
  const display = value === 'SYNTHETIC_DEMO' ? 'BASELINE_POLICY' : value === 'MOCK' ? 'STANDARD' : (value || 'UNKNOWN')
  return <span className={`lc-status ${tone}`}>{display}</span>
}

function RuleGovernanceBar({ governance }) {
  if (!governance) return null
  return (
    <p className="lc-muted" style={{ margin: '0.2rem 0' }}>
      Config: <StatusPill value={governance.configuration_status} /> · Approval:{' '}
      <StatusPill value={governance.approval_status} /> · Origin:{' '}
      <StatusPill value={governance.rule_origin || 'PRODUCTION'} /> · Version:{' '}
      <code>{governance.rule_version || governance.ruleset_version || 'NONE'}</code> · Effective:{' '}
      {governance.effective_date || '—'}
      {governance.expiration_date ? ` → ${governance.expiration_date}` : ''}
      {governance.approving_authority ? ` · Authority: ${governance.approving_authority}` : ''}
      {governance.required_reviewer_role ? ` · Reviewer Role: ${governance.required_reviewer_role}` : ''}
    </p>
  )
}

function Money({ value }) {
  if (value === null || value === undefined || value === '') return '—'
  const num = Number(value)
  return Number.isFinite(num) ? `$${num.toFixed(2)}` : String(value)
}

function Timestamp({ value }) {
  if (!value) return '—'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString()
}

export default function NegotiationWorkspace({
  caseDetail,
  busy,
  initialOfferAction = 'PAYER_OFFER',
  onSyncHandoff,
  onOpenNegotiation,
  onSubmitOffer,
  onRecordCommunication,
  onFailNegotiation,
  onRecordSettlement,
  onFulfillSettlement,
  onAuthorizeIdr,
  onSubmitIdr,
  onRecordIdrOutcome,
  onSelectIdrEntity,
  onSubmitIdrEob,
  onProcessPayment,
  onCloseCase,
  onReviewAction,
}) {
  const [openReason, setOpenReason] = useState('Reviewed Pre-IDR findings and initiating open negotiation.')
  const [offerForm, setOfferForm] = useState({ action_type: initialOfferAction, amount: '', notes: '' })
  const [commForm, setCommForm] = useState({ party: 'PAYER', channel: 'PORTAL', message: '' })
  const [failReason, setFailReason] = useState('Open negotiation did not reach mutual agreement.')
  const [settlementForm, setSettlementForm] = useState({
    settlement_amount: '',
    settlement_terms: '',
    agreed_by_both_parties: false,
    notes: '',
  })
  const [fulfillForm, setFulfillForm] = useState({ fulfillment_reference: '', notes: '' })
  const [idrAuthForm, setIdrAuthForm] = useState({
    human_authorized: false,
    authorization_reason: 'Reviewer verified negotiation failure and authorizes IDR submission.',
  })
  const [idrSubmitForm, setIdrSubmitForm] = useState({
    confirm_human_submission: false,
    idr_reference: '',
    submission_notes: 'Human-authorized IDR filing submitted.',
  })
  const [idrOutcomeForm, setIdrOutcomeForm] = useState({
    outcome: 'SPLIT',
    determination_amount: '',
    determination_notes: '',
  })
  const [idrSelectionForm, setIdrSelectionForm] = useState({ idr_entity: '', selection_notes: '' })
  const [idrEobForm, setIdrEobForm] = useState({ eob_document_ref: '', submission_notes: '' })
  const [paymentForm, setPaymentForm] = useState({ payment_reference: '', notes: '' })
  const [closureNotes, setClosureNotes] = useState('All settlement/IDR obligations verified and closed.')
  const [reviewReason, setReviewReason] = useState('Reviewed Pre-IDR handoff findings.')

  useEffect(() => {
    setOfferForm((current) => ({ ...current, action_type: initialOfferAction }))
  }, [initialOfferAction])

  if (!caseDetail) {
    return (
      <article className="lc-panel">
        <h2>Negotiation Workspace</h2>
        <p className="lc-muted">Select a dispute case from the queue to inspect Pre-IDR findings, offers, communications, settlements, and IDR controls.</p>
      </article>
    )
  }

  const {
    case: c,
    dispute,
    claim,
    handoff,
    reviewLifecycle,
    negotiationEvents = [],
    allowedActions = [],
  } = caseDetail

  const outputs = handoff?.outputs || {}
  const reconciliation = outputs.py03_reconciliation
  const dataValidation = outputs.py04_validation
  const qpaValidation = outputs.py05_qpa_validation
  const paymentValidation = outputs.py06_payment_validation
  const eligibilityPathway = outputs.py07_eligibility_pathway
  const deadlineCompliance = outputs.py08_deadline_compliance
  const evidenceReadiness = outputs.py09_evidence_readiness
  const communicationQuality = outputs.py10_communication_quality
  const batching = outputs.py11_batching
  const financialExposure = outputs.py12_financial_exposure
  const disputeTriage = outputs.py13_dispute_triage
  const similarDisputes = outputs.py14_similar_disputes
  const negotiationStrategy = outputs.py15_negotiation_strategy
  const idrReadiness = outputs.py16_idr_readiness

  const offerEvents = negotiationEvents.filter((ev) =>
    ['OFFER', 'COUNTEROFFER', 'RESPONSE_ACCEPT', 'RESPONSE_REJECT'].includes(ev.event_type),
  )
  const commEvents = negotiationEvents.filter((ev) => ev.event_type === 'COMMUNICATION')
  const can = (action) => allowedActions.includes(action)
  const allowedOfferActions = [
    ...(can('SUBMIT_PAYER_OFFER') ? ['PAYER_OFFER', 'PAYER_COUNTEROFFER'] : []),
    ...(can('RECORD_PROVIDER_OFFER') ? ['PROVIDER_OFFER', 'PROVIDER_COUNTEROFFER'] : []),
  ]
  const effectiveOfferAction = allowedOfferActions.includes(offerForm.action_type)
    ? offerForm.action_type
    : (allowedOfferActions[0] || 'PAYER_COUNTEROFFER')
  const offerActionLabels = {
    PAYER_OFFER: 'Payer Offer',
    PAYER_COUNTEROFFER: 'Payer Counteroffer',
    PROVIDER_OFFER: 'Provider Offer',
    PROVIDER_COUNTEROFFER: 'Provider Counteroffer',
  }
  const latestProviderOffer = [...offerEvents].reverse().find((event) =>
    event.party === 'PROVIDER' && ['OFFER', 'COUNTEROFFER'].includes(event.event_type),
  )
  const latestProviderOfferIndex = latestProviderOffer
    ? negotiationEvents.findIndex((event) => event.id === latestProviderOffer.id)
    : -1
  const providerOfferPending = latestProviderOfferIndex >= 0 && !negotiationEvents
    .slice(latestProviderOfferIndex + 1)
    .some((event) =>
      ['RESPONSE_ACCEPT', 'RESPONSE_REJECT'].includes(event.event_type)
      || (event.party === 'PAYER' && ['OFFER', 'COUNTEROFFER'].includes(event.event_type)),
    )

  return (
    <div className="lc-content" style={{ padding: 0 }}>
      <article className="lc-panel">
        <div className="lc-panel-head">
          <div>
            <h2>Dispute Case · {c.disputeId}</h2>
            <p className="lc-muted">
              Handoff v{c.handoffSchemaVersion} · Source: {c.sourceEvent} · Updated: <Timestamp value={c.handoffUpdatedAt} />
            </p>
          </div>
          <div className="lc-actions">
            <StatusPill value={c.handoffStatus} />
            <StatusPill value={c.negotiationStatus} />
            <StatusPill value={c.idrStatus} />
            <button type="button" className="lc-button secondary" disabled={busy} onClick={() => onSyncHandoff(c.disputeId)}>
              Sync Pre-IDR Handoff
            </button>
          </div>
        </div>

        <div className="lc-kv-grid">
          <div className="lc-kv"><span>Claim ID</span><strong>{dispute.claimId || '—'}</strong></div>
          <div className="lc-kv"><span>Provider</span><strong>{dispute.provider || '—'}</strong></div>
          <div className="lc-kv"><span>Payer (Tenant)</span><strong>{c.payer}</strong></div>
          <div className="lc-kv"><span>Workflow Execution</span><strong>{c.workflowExecutionId || 'Not linked'}</strong></div>
          <div className="lc-kv"><span>Disputed Amount</span><strong><Money value={dispute.amount} /></strong></div>
          <div className="lc-kv"><span>Billed / Allowed / Paid</span><strong><Money value={dispute.billedAmount} /> / <Money value={dispute.allowedAmount} /> / <Money value={dispute.paidAmount} /></strong></div>
          <div className="lc-kv"><span>Received / Deadline</span><strong>{dispute.receivedDate || '—'} / {dispute.deadline || '—'}</strong></div>
          <div className="lc-kv"><span>Stage &amp; Status</span><strong>{dispute.currentStage} · {dispute.status}</strong></div>
          <div className="lc-kv"><span>Priority (Intake)</span><strong>{dispute.priority || '—'}</strong></div>
          <div className="lc-kv"><span>Assigned Reviewer</span><strong>{dispute.assignedUser || 'Unassigned'}</strong></div>
        </div>

        {claim ? (
          <div className="lc-subcard" style={{ marginTop: '0.75rem' }}>
            <strong>Linked Claim Record · {claim.claimNumber} ({claim.status})</strong>
            <p className="lc-muted">
              Claim UUID: {claim.claimRecordId} · NPI: {claim.providerNpi} · Billed: <Money value={claim.totalBilled} /> · Allowed: <Money value={claim.totalAllowed} /> · Simulated Payment: <Money value={claim.paymentAmount} /> ({claim.paymentReference || 'N/A'})
            </p>
          </div>
        ) : null}
      </article>

      <article className="lc-panel">
        <h2>Pre-IDR Review Snapshot</h2>
        <p className="lc-muted">Review findings and readiness before negotiation or IDR handoff.</p>
        <div className="lc-stage-pills" aria-label="Pre-IDR review status">
          {[
            ['Eligibility', eligibilityPathway?.status],
            ['Deadlines', deadlineCompliance?.status],
            ['Evidence', evidenceReadiness?.readiness_status],
            ['Financial Review', financialExposure?.status],
            ['Negotiation Plan', negotiationStrategy?.recommendation_status],
            ['IDR Readiness', idrReadiness?.overall_status],
          ].map(([label, status]) => (
            <div className="lc-stage-pill" key={label}>
              <span>{label}</span>
              <StatusPill value={status || 'NOT_RUN'} />
            </div>
          ))}
        </div>
      </article>

      <div className="lc-two-col">
        <article className="lc-panel">
          <h2>Document Intelligence, Reconciliation, QPA &amp; Payment Findings</h2>
          <div className="lc-subcard" style={{ marginBottom: '0.65rem' }}>
            <div className="lc-panel-head">
              <strong>Document Review</strong>
              <div className="lc-actions">
                <StatusPill value={outputs.py02_document?.status || 'NOT_RUN'} />
                <StatusPill value={outputs.py02_document?.ai_execution?.status || outputs.py02_document?.ai_enrichment?.status || 'NOT_RUN'} />
              </div>
            </div>
            {outputs.py02_document ? (
              <>
                <p className="lc-muted">
                  Type: <strong>{outputs.py02_document.document_type || 'UNKNOWN'}</strong> · Method: {outputs.py02_document.classification_method || '—'} / {outputs.py02_document.extraction_method || '—'} · Confidence: {outputs.py02_document.overall_quality ?? 'N/A'} · Provider: {outputs.py02_document.ai_execution?.provider || '—'} ({outputs.py02_document.ai_execution?.model || '—'})
                </p>
                {outputs.py02_document.ai_execution?.executed === false && outputs.py02_document.ai_execution?.message ? (
                  <p className="lc-muted">AI failure: {outputs.py02_document.ai_execution.message}</p>
                ) : null}
                <details>
                  <summary>View extracted document details</summary>
                  <pre className="lc-json">{JSON.stringify({ extracted_fields: outputs.py02_document.extracted_fields, field_confidences: outputs.py02_document.field_confidences, ai_classification: outputs.py02_document.ai_classification, ai_execution: outputs.py02_document.ai_execution, review_reasons: outputs.py02_document.review_reasons }, null, 2)}</pre>
                </details>
              </>
            ) : <p className="lc-muted">No document review results recorded yet.</p>}
          </div>

          <div className="lc-subcard">
            <div className="lc-panel-head">
              <strong>Claim Reconciliation</strong>
              <StatusPill value={reconciliation?.status || 'NOT_RUN'} />
            </div>
            {reconciliation ? (
              <>
                <p className="lc-muted">Review required: {String(Boolean(reconciliation.review_required))}</p>
                <details>
                  <summary>View reconciliation comparison details</summary>
                  <pre className="lc-json">{JSON.stringify({ summary: reconciliation.summary, comparisons: reconciliation.comparisons }, null, 2)}</pre>
                </details>
              </>
            ) : <p className="lc-muted">No reconciliation results recorded yet.</p>}
          </div>

          <div className="lc-subcard" style={{ marginTop: '0.65rem' }}>
            <div className="lc-panel-head">
              <strong>QPA Validation</strong>
              <StatusPill value={qpaValidation?.status || 'NOT_RUN'} />
            </div>
            {qpaValidation ? (
              <>
                <RuleGovernanceBar governance={qpaValidation.configuration_governance} />
                <p className="lc-muted">
                  Supplied QPA: <Money value={qpaValidation.supplied_qpa} /> · Validated QPA: {qpaValidation.validated_qpa !== null && qpaValidation.validated_qpa !== undefined ? <Money value={qpaValidation.validated_qpa} /> : 'Unavailable'} · Methodology: {qpaValidation.methodology_reference?.methodology_id || 'None'}
                </p>
                <p>{qpaValidation.explanation}</p>
                {qpaValidation.discrepancies?.length ? (
                  <p className="lc-muted">
                    Discrepancies ({qpaValidation.discrepancies.length}): {qpaValidation.discrepancies.map((d) => d.message).join(' | ')}
                  </p>
                ) : null}
                {qpaValidation.missing_evidence?.length ? (
                  <p className="lc-muted">
                    Missing evidence: {qpaValidation.missing_evidence.join('; ')}
                  </p>
                ) : null}
                {qpaValidation.limitations?.length ? (
                  <p className="lc-muted">
                    Limitations: {qpaValidation.limitations.join('; ')}
                  </p>
                ) : null}
                <details>
                  <summary>View QPA validation details</summary>
                  <pre className="lc-json">{JSON.stringify({ methodology_reference: qpaValidation.methodology_reference, validation_checks: qpaValidation.validation_checks, discrepancies: qpaValidation.discrepancies, missing_evidence: qpaValidation.missing_evidence, limitations: qpaValidation.limitations, confidence: qpaValidation.confidence }, null, 2)}</pre>
                </details>
              </>
            ) : <p className="lc-muted">No QPA validation results recorded yet.</p>}
          </div>

          <div className="lc-subcard" style={{ marginTop: '0.65rem' }}>
            <div className="lc-panel-head">
              <strong>Payment Validation</strong>
              <StatusPill value={paymentValidation?.status || 'NOT_RUN'} />
            </div>
            {paymentValidation ? (
              <>
                <RuleGovernanceBar governance={paymentValidation.configuration_governance} />
                <p className="lc-muted">
                  Review required: {String(Boolean(paymentValidation.review_required))} · Issues: {paymentValidation.issues?.length ?? 0} · Warnings: {paymentValidation.warnings?.length ?? 0}
                </p>
                <details>
                  <summary>View payment validation &amp; reason codes</summary>
                  <pre className="lc-json">{JSON.stringify({ summary: paymentValidation.summary, calculated_differences: paymentValidation.calculated_differences, reason_codes: paymentValidation.reason_codes, issues: paymentValidation.issues, warnings: paymentValidation.warnings }, null, 2)}</pre>
                </details>
              </>
            ) : <p className="lc-muted">No payment validation results recorded yet.</p>}
          </div>

          {dataValidation ? (
            <div className="lc-subcard" style={{ marginTop: '0.65rem' }}>
              <div className="lc-panel-head">
                <strong>Data Validation</strong>
                <StatusPill value={dataValidation.status} />
              </div>
              <p className="lc-muted">Valid: {String(Boolean(dataValidation.is_valid))} · Issues: {dataValidation.issues?.length ?? 0}</p>
            </div>
          ) : null}
        </article>

        <article className="lc-panel">
          <h2>Eligibility, Deadlines, Evidence &amp; Similar Disputes</h2>
          <div className="lc-subcard">
            <div className="lc-panel-head">
              <strong>Eligibility Assessment</strong>
              <StatusPill value={eligibilityPathway?.status || 'NOT_RUN'} />
            </div>
            {eligibilityPathway ? (
              <>
                <RuleGovernanceBar governance={eligibilityPathway.configuration_governance} />
                <p className="lc-muted">
                  Dispute type: {eligibilityPathway.dispute_type} · Selected pathway: <strong>{eligibilityPathway.selected_pathway}</strong> · Federal IDR: {eligibilityPathway.federal_idr_eligibility}
                </p>
                <p>{eligibilityPathway.explanation}</p>
                {eligibilityPathway.failed_conditions?.length ? (
                  <p className="lc-muted">
                    Failed conditions: {eligibilityPathway.failed_conditions.map((f) => f.reason).join(' | ')}
                  </p>
                ) : null}
                {eligibilityPathway.applicable_exclusions?.length ? (
                  <p className="lc-muted">
                    Exclusions: {eligibilityPathway.applicable_exclusions.map((e) => e.reason).join(' | ')}
                  </p>
                ) : null}
                {eligibilityPathway.missing_information?.length ? (
                  <p className="lc-muted">
                    Missing information: {eligibilityPathway.missing_information.join('; ')}
                  </p>
                ) : null}
                {eligibilityPathway.rule_references?.length ? (
                  <p className="lc-muted">
                    Rule references: {eligibilityPathway.rule_references.map((r) => `${r.rule_id} (${r.provenance})`).join(', ')}
                  </p>
                ) : null}
                <details>
                  <summary>View eligibility conditions &amp; recommendations</summary>
                  <pre className="lc-json">{JSON.stringify({ coverage_context: eligibilityPathway.coverage_context, eligibility_conditions: eligibilityPathway.eligibility_conditions, failed_conditions: eligibilityPathway.failed_conditions, applicable_exclusions: eligibilityPathway.applicable_exclusions, missing_information: eligibilityPathway.missing_information, rule_references: eligibilityPathway.rule_references, recommended_actions: eligibilityPathway.recommended_actions, metadata: eligibilityPathway.metadata }, null, 2)}</pre>
                </details>
              </>
            ) : <p className="lc-muted">No eligibility assessment results recorded yet.</p>}
          </div>

          <div className="lc-subcard" style={{ marginTop: '0.65rem' }}>
            <div className="lc-panel-head">
              <strong>Deadline &amp; Compliance Review</strong>
              <StatusPill value={deadlineCompliance?.status || 'NOT_RUN'} />
            </div>
            {deadlineCompliance ? (() => {
              const allDeadlines = deadlineCompliance.deadlines || []
              const overdueList = deadlineCompliance.overdue_deadlines || []
              const upcomingList = deadlineCompliance.upcoming_deadlines || []
              const completedList = deadlineCompliance.completed_deadlines || []
              const otherList = allDeadlines.filter((d) => ['NOT_APPLICABLE', 'UNABLE_TO_CALCULATE'].includes(d.status))
              const dueSoonCount = upcomingList.filter((d) => d.status === 'DUE_SOON').length
              const renderDeadlineCard = (dl, variant = 'neutral') => (
                <div
                  key={`${dl.deadline_id}-${dl.status}`}
                  className={`lc-deadline-card ${variant}`}
                >
                  <div className="lc-panel-head">
                    <strong>{dl.deadline_name} ({dl.stage})</strong>
                    <StatusPill value={dl.status} />
                  </div>
                  <p className="lc-muted" style={{ margin: '0.2rem 0' }}>
                    Trigger: {dl.trigger_event} ({dl.trigger_date || '—'}) · Due: <strong>{dl.due_date || '—'}</strong>
                    {dl.status === 'OVERDUE' && dl.overdue_days !== null && dl.overdue_days !== undefined ? ` · Overdue by ${dl.overdue_days}d` : ''}
                    {(dl.status === 'UPCOMING' || dl.status === 'DUE_SOON') && dl.remaining_days !== null && dl.remaining_days !== undefined ? ` · ${dl.remaining_days}d remaining` : ''}
                    {dl.status === 'COMPLETED' && dl.completed_at ? ` · Completed: ${dl.completed_at}` : ''}
                  </p>
                  <p className="lc-muted" style={{ margin: '0.15rem 0' }}>
                    Rule: {dl.rule_id} v{dl.rule_version} ({dl.calculation_method}, {dl.timezone})
                  </p>
                  <p style={{ margin: '0.2rem 0' }}>{dl.explanation}</p>
                  {dl.recommended_action ? (
                    <p className="lc-muted" style={{ margin: '0.15rem 0' }}>
                      Recommended action: {dl.recommended_action}
                    </p>
                  ) : null}
                </div>
              )
              return (
                <>
                  <RuleGovernanceBar governance={deadlineCompliance.configuration_governance} />
                  <p className="lc-muted">
                    Pathway: <strong>{deadlineCompliance.selected_pathway || '—'}</strong> · Tracked: {allDeadlines.length} · Overdue: {overdueList.length} · Upcoming: {upcomingList.length} ({dueSoonCount} due soon) · Completed: {completedList.length} · TZ: {deadlineCompliance.metadata?.timezone || 'UTC'}
                  </p>
                  {(overdueList.length > 0 || dueSoonCount > 0) ? (
                    <div
                      role="alert"
                      className={`lc-deadline-alert ${overdueList.length > 0 ? 'overdue' : 'due-soon'}`}
                    >
                      <strong>Urgency Alert:</strong>{' '}
                      {overdueList.length > 0
                        ? `${overdueList.length} overdue deadline(s) require immediate reviewer action.`
                        : `${dueSoonCount} deadline(s) are due soon within the configured alert threshold.`}
                    </div>
                  ) : null}
                  <p>{deadlineCompliance.explanation}</p>
                  {deadlineCompliance.missing_information?.length ? (
                    <p className="lc-muted">
                      Missing information: {deadlineCompliance.missing_information.join('; ')}
                    </p>
                  ) : null}
                  {deadlineCompliance.rule_references?.length ? (
                    <p className="lc-muted">
                      Rule references: {deadlineCompliance.rule_references.map((r) => `${r.rule_id} v${r.version} (${r.provenance})`).join(', ')}
                    </p>
                  ) : null}
                  {overdueList.length ? (
                    <div>
                      <strong>Overdue Deadlines ({overdueList.length})</strong>
                      {overdueList.map((dl) => renderDeadlineCard(dl, 'overdue'))}
                    </div>
                  ) : null}
                  {upcomingList.length ? (
                    <div>
                      <strong>Upcoming Deadlines ({upcomingList.length})</strong>
                      {upcomingList.map((dl) => renderDeadlineCard(dl, dl.status === 'DUE_SOON' ? 'due-soon' : 'upcoming'))}
                    </div>
                  ) : null}
                  {completedList.length ? (
                    <div>
                      <strong>Completed Deadlines ({completedList.length})</strong>
                      {completedList.map((dl) => renderDeadlineCard(dl, 'completed'))}
                    </div>
                  ) : null}
                  {otherList.length ? (
                    <div>
                      <strong>Other / Non-Applicable Rules ({otherList.length})</strong>
                      {otherList.map((dl) => renderDeadlineCard(dl, 'neutral'))}
                    </div>
                  ) : null}
                  {deadlineCompliance.recommended_actions?.length ? (
                    <p className="lc-muted">
                      Recommended actions: {deadlineCompliance.recommended_actions.join(' | ')}
                    </p>
                  ) : null}
                  <details>
                    <summary>View compliance findings &amp; deadline details</summary>
                    <pre className="lc-json">{JSON.stringify({ eligibility_reference: deadlineCompliance.eligibility_reference, compliance_findings: deadlineCompliance.compliance_findings, deadlines: deadlineCompliance.deadlines, rule_references: deadlineCompliance.rule_references, metadata: deadlineCompliance.metadata }, null, 2)}</pre>
                  </details>
                </>
              )
            })() : (
              <p className="lc-muted">
                No deadline and compliance review recorded yet. Dispute intake dates: Received {dispute.receivedDate || '—'} · Deadline {dispute.deadline || '—'}.
              </p>
            )}
          </div>

          <div className="lc-subcard" style={{ marginTop: '0.65rem' }}>
            <div className="lc-panel-head">
              <strong>Evidence Review</strong>
              <StatusPill value={evidenceReadiness?.readiness_status || 'NOT_RUN'} />
            </div>
            {evidenceReadiness ? (
              <>
                <RuleGovernanceBar governance={evidenceReadiness.configuration_governance} />
                <p className="lc-muted">
                  Score: {evidenceReadiness.evidence_score ?? 'N/A'} · Rule source: {evidenceReadiness.evidence_rule_source} · Missing evidence: {(evidenceReadiness.missing_evidence || []).join(', ') || 'None'}
                </p>
                <details>
                  <summary>View evidence review details</summary>
                  <pre className="lc-json">{JSON.stringify({ available_evidence: evidenceReadiness.available_evidence, missing_evidence: evidenceReadiness.missing_evidence, findings: evidenceReadiness.findings, recommended_actions: evidenceReadiness.recommended_actions }, null, 2)}</pre>
                </details>
              </>
            ) : <p className="lc-muted">No evidence review results recorded yet.</p>}
          </div>

          <div className="lc-subcard" style={{ marginTop: '0.65rem' }}>
            <div className="lc-panel-head">
              <strong>Communication Review</strong>
              <div className="lc-actions">
                <StatusPill value={communicationQuality?.communication_status || 'NOT_RUN'} />
                <StatusPill value={communicationQuality?.ai_execution?.status || communicationQuality?.ai_enrichment?.status || 'NOT_RUN'} />
              </div>
            </div>
            {communicationQuality ? (
              <>
                <p className="lc-muted">
                  Quality: <strong>{communicationQuality.quality_score ?? 'N/A'}</strong> · Tone: {communicationQuality.tone_assessment} · Clarity: {communicationQuality.clarity_score ?? 'N/A'} · Completeness: {communicationQuality.completeness_score ?? 'N/A'} · Provider: {communicationQuality.ai_execution?.provider || '—'} ({communicationQuality.ai_execution?.model || '—'})
                </p>
                {communicationQuality.explanation ? <p>{communicationQuality.explanation}</p> : null}
                {communicationQuality.ai_execution?.executed === false && communicationQuality.ai_execution?.message ? (
                  <p className="lc-muted">AI status: {communicationQuality.ai_execution.message}</p>
                ) : null}
                <details>
                  <summary>View communication review &amp; draft guidance</summary>
                  <pre className="lc-json">{JSON.stringify({ evaluation_dimensions: communicationQuality.evaluation_dimensions, identified_issues: communicationQuality.identified_issues, ambiguous_statements: communicationQuality.ambiguous_statements, suggested_improvements: communicationQuality.suggested_improvements, generated_draft: communicationQuality.generated_draft, ai_execution: communicationQuality.ai_execution }, null, 2)}</pre>
                </details>
              </>
            ) : <p className="lc-muted">No communication review results recorded yet.</p>}
          </div>

          <div className="lc-subcard" style={{ marginTop: '0.65rem' }}>
            <div className="lc-panel-head">
              <strong>Similar Case Analysis</strong>
              <div className="lc-actions">
                <StatusPill value={similarDisputes?.status || 'NOT_RUN'} />
                <StatusPill value={similarDisputes?.ai_execution?.status || similarDisputes?.ai_enrichment?.status || 'NOT_RUN'} />
              </div>
            </div>
            {similarDisputes ? (
              <>
                <p className="lc-muted">
                  Matches: {similarDisputes.similar_disputes?.length ?? 0} · Patterns: {(similarDisputes.pattern_categories || []).join(', ') || 'None'} · Vector model: {similarDisputes.vector_search_metadata?.model || '—'}
                </p>
                {similarDisputes.historical_resolution_summary ? <p>{similarDisputes.historical_resolution_summary}</p> : null}
                {similarDisputes.ai_execution?.executed === false && similarDisputes.ai_execution?.message ? (
                  <p className="lc-muted">AI status: {similarDisputes.ai_execution.message}</p>
                ) : null}
                {(similarDisputes.similar_disputes?.length || similarDisputes.ai_execution) ? (
                  <details>
                    <summary>View similar disputes &amp; vector search metadata</summary>
                    <pre className="lc-json">{JSON.stringify({ similar_disputes: similarDisputes.similar_disputes, vector_search_metadata: similarDisputes.vector_search_metadata, similarity_explanation: similarDisputes.similarity_explanation, ai_execution: similarDisputes.ai_execution }, null, 2)}</pre>
                  </details>
                ) : null}
              </>
            ) : <p className="lc-muted">No similar case analysis recorded yet.</p>}
          </div>

          <div className="lc-subcard" style={{ marginTop: '0.65rem' }}>
            <div className="lc-panel-head">
              <strong>Batching Assessment</strong>
              <StatusPill value={batching?.overall_status || 'NOT_RUN'} />
            </div>
            {batching ? (
              <>
                <RuleGovernanceBar governance={batching.configuration_governance} />
                <p className="lc-muted">
                  Proposed groups: {batching.proposed_groups?.length ?? 0} · Unassigned: {batching.unassigned_line_items?.length ?? 0} · Human review: {String(Boolean(batching.human_review_required))}
                </p>
                {batching.warnings?.length ? <p className="lc-muted">{batching.warnings.join(' | ')}</p> : null}
                <details>
                  <summary>View batching groups &amp; rules</summary>
                  <pre className="lc-json">{JSON.stringify({ overall_status: batching.overall_status, proposed_groups: batching.proposed_groups, unassigned_line_items: batching.unassigned_line_items, missing_information: batching.missing_information, applied_rules: batching.applied_rules }, null, 2)}</pre>
                </details>
              </>
            ) : <p className="lc-muted">No batching assessment recorded yet.</p>}
          </div>

          <div className="lc-subcard" style={{ marginTop: '0.65rem' }}>
            <div className="lc-panel-head">
              <strong>Financial Exposure Assessment</strong>
              <StatusPill value={financialExposure?.status || 'NOT_RUN'} />
            </div>
            {financialExposure ? (
              <>
                <RuleGovernanceBar governance={financialExposure.configuration_governance} />
                <p className="lc-muted">
                  Baseline exposure: <Money value={financialExposure.baseline_exposure} /> · Remaining disputed: <Money value={financialExposure.remaining_disputed_amount} /> · Current payments: <Money value={financialExposure.current_payment_total} />
                </p>
                {financialExposure.warnings?.length ? <p className="lc-muted">{financialExposure.warnings.join(' | ')}</p> : null}
                <details>
                  <summary>View exposure scenarios &amp; calculations</summary>
                  <pre className="lc-json">{JSON.stringify({ status: financialExposure.status, baseline_exposure: financialExposure.baseline_exposure, remaining_disputed_amount: financialExposure.remaining_disputed_amount, scenarios: financialExposure.scenarios, limitations: financialExposure.limitations }, null, 2)}</pre>
                </details>
              </>
            ) : <p className="lc-muted">No financial exposure assessment recorded yet.</p>}
          </div>

          <div className="lc-subcard" style={{ marginTop: '0.65rem' }}>
            <div className="lc-panel-head">
              <strong>Dispute Prioritization</strong>
              <StatusPill value={disputeTriage?.priority || disputeTriage?.priority_status || 'NOT_RUN'} />
            </div>
            {disputeTriage ? (
              <>
                <RuleGovernanceBar governance={disputeTriage.configuration_governance} />
                <p className="lc-muted">
                  Status: {disputeTriage.priority_status} · Score: {disputeTriage.overall_score ?? 'N/A'} · Escalation: {String(Boolean(disputeTriage.escalation_required))}
                </p>
                {disputeTriage.warnings?.length ? <p className="lc-muted">{disputeTriage.warnings.join(' | ')}</p> : null}
                <details>
                  <summary>View prioritization dimensions &amp; actions</summary>
                  <pre className="lc-json">{JSON.stringify({ priority: disputeTriage.priority, priority_status: disputeTriage.priority_status, overall_score: disputeTriage.overall_score, dimensions: disputeTriage.dimensions, recommended_actions: disputeTriage.recommended_actions, human_review_reasons: disputeTriage.human_review_reasons }, null, 2)}</pre>
                </details>
              </>
            ) : <p className="lc-muted">No prioritization assessment recorded yet.</p>}
          </div>

          <div className="lc-subcard" style={{ marginTop: '0.65rem' }}>
            <div className="lc-panel-head">
              <strong>Negotiation Strategy</strong>
              <StatusPill value={negotiationStrategy?.recommendation_status || 'NOT_RUN'} />
            </div>
            {negotiationStrategy ? (
              <>
                <RuleGovernanceBar governance={negotiationStrategy.configuration_governance} />
                <p className="lc-muted">
                  Strategy: <strong>{negotiationStrategy.strategy || '—'}</strong> · Offer range: <Money value={negotiationStrategy.offer_range?.minimum} /> – <Money value={negotiationStrategy.offer_range?.maximum} /> · Initial offer: <Money value={negotiationStrategy.initial_offer_recommendation?.recommended_amount} />
                </p>
                {negotiationStrategy.rationale?.length ? <p>{negotiationStrategy.rationale.join(' ')}</p> : null}
                <details>
                  <summary>View strategy factors &amp; next actions</summary>
                  <pre className="lc-json">{JSON.stringify({ recommendation_status: negotiationStrategy.recommendation_status, strategy: negotiationStrategy.strategy, offer_range: negotiationStrategy.offer_range, initial_offer_recommendation: negotiationStrategy.initial_offer_recommendation, next_actions: negotiationStrategy.next_actions, escalation_reasons: negotiationStrategy.escalation_reasons }, null, 2)}</pre>
                </details>
              </>
            ) : <p className="lc-muted">No negotiation strategy recorded yet.</p>}
          </div>

          <div className="lc-subcard" style={{ marginTop: '0.65rem' }}>
            <div className="lc-panel-head">
              <strong>IDR Readiness</strong>
              <StatusPill value={idrReadiness?.overall_status || 'NOT_RUN'} />
            </div>
            {idrReadiness ? (
              <>
                <RuleGovernanceBar governance={idrReadiness.configuration_governance} />
                <p>{idrReadiness.overall_explanation}</p>
                {idrReadiness.blockers?.length ? (
                  <p className="lc-muted">Blockers: {idrReadiness.blockers.join(' | ')}</p>
                ) : null}
                <details>
                  <summary>View IDR readiness dimensions &amp; corrective actions</summary>
                  <pre className="lc-json">{JSON.stringify({ overall_status: idrReadiness.overall_status, blockers: idrReadiness.blockers, missing_requirements: idrReadiness.missing_requirements, recommended_corrective_actions: idrReadiness.recommended_corrective_actions, dimensions: idrReadiness.dimensions }, null, 2)}</pre>
                </details>
              </>
            ) : <p className="lc-muted">No IDR readiness assessment recorded yet.</p>}
          </div>
        </article>
      </div>

      {reviewLifecycle ? (
        <article className="lc-panel">
          <div className="lc-panel-head">
            <h2>Human Reviewer Assessment · {reviewLifecycle.status}</h2>
            <StatusPill value={reviewLifecycle.status} />
          </div>
          <p className="lc-muted">
            Current reviewer: {reviewLifecycle.current_reviewer || 'Pending'} · Last action: {reviewLifecycle.last_action || '—'} · Human approved: {String(Boolean(reviewLifecycle.human_approved))}
          </p>
          {c.workflowExecutionId && onReviewAction ? (
            <div className="lc-form-grid compact" style={{ margin: '0.5rem 0' }}>
              <label>
                Review decision reason
                <input value={reviewReason} onChange={(e) => setReviewReason(e.target.value)} />
              </label>
              <div className="lc-actions">
                {['APPROVE', 'REQUEST_CHANGES', 'REJECT', 'RESUBMIT'].map((action) => (
                  <button key={action} type="button" className="lc-button secondary" disabled={busy} onClick={() => onReviewAction(c.workflowExecutionId, action, reviewReason)}>
                    {action.replaceAll('_', ' ')}
                  </button>
                ))}
              </div>
            </div>
          ) : null}
        </article>
      ) : null}

      <div className="lc-two-col">
        <article className="lc-panel">
          <h2>Negotiation Controls, Offers &amp; Settlement</h2>

          {can('OPEN_NEGOTIATION') ? (
            <form
              className="lc-form-grid compact"
              onSubmit={(e) => {
                e.preventDefault()
                onOpenNegotiation(c.disputeId, openReason)
              }}
            >
              <h3>1. Initiate Open Negotiation</h3>
              <label>
                Reviewer opening rationale
                <input required minLength="3" value={openReason} onChange={(e) => setOpenReason(e.target.value)} />
              </label>
              <button className="lc-button primary" disabled={busy}>Open Negotiation</button>
            </form>
          ) : null}

          {(can('SUBMIT_PAYER_OFFER') || can('RECORD_PROVIDER_OFFER')) ? (
            <form
              className="lc-form-grid compact"
              onSubmit={async (e) => {
                e.preventDefault()
                const ok = await onSubmitOffer(c.disputeId, {
                  action_type: effectiveOfferAction,
                  amount: offerForm.amount || null,
                  notes: offerForm.notes,
                })
                if (ok) setOfferForm({ ...offerForm, amount: '', notes: '' })
              }}
            >
              <h3>2. Enter Offer or Counteroffer</h3>
              <label>
                Action
                <select value={effectiveOfferAction} onChange={(e) => setOfferForm({ ...offerForm, action_type: e.target.value })}>
                  {allowedOfferActions.map((action) => (
                    <option key={action} value={action}>{offerActionLabels[action]}</option>
                  ))}
                </select>
              </label>
              <label>
                {effectiveOfferAction.includes('COUNTEROFFER') ? 'Counteroffer amount ($)' : 'Offer amount ($)'}
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  required
                  value={offerForm.amount}
                  onChange={(e) => setOfferForm({ ...offerForm, amount: e.target.value })}
                />
              </label>
              <label>
                Offer terms / notes
                <input required minLength="3" value={offerForm.notes} onChange={(e) => setOfferForm({ ...offerForm, notes: e.target.value })} />
              </label>
              {effectiveOfferAction === 'PAYER_COUNTEROFFER' ? (
                <p className="lc-muted" style={{ gridColumn: '1 / -1', margin: 0 }}>
                  POC only: this is saved in the case as prepared for provider review; no external message is sent.
                </p>
              ) : null}
              <button className="lc-button primary" disabled={busy}>
                {effectiveOfferAction === 'PAYER_COUNTEROFFER'
                  ? 'Send Counteroffer to Provider'
                  : effectiveOfferAction.startsWith('PROVIDER_')
                    ? 'Record Provider Offer (POC)'
                    : 'Record Payer Offer'}
              </button>
            </form>
          ) : null}

          <section className="lc-subcard" aria-label="Negotiation offer history">
            <h3>3. Offer and Counteroffer History</h3>
            {offerEvents.length ? (
              <ul className="lc-timeline">
                {[...offerEvents].reverse().map((event) => {
                  const isProviderOffer = event.id === latestProviderOffer?.id
                  const isPayerCounteroffer = event.party === 'PAYER' && event.event_type === 'COUNTEROFFER'
                  const decisionPending = isProviderOffer && providerOfferPending
                  const eventLabel = event.event_type === 'RESPONSE_ACCEPT'
                    ? 'Payer accepted offer'
                    : event.event_type === 'RESPONSE_REJECT'
                      ? 'Payer denied offer'
                      : `${event.party} ${event.event_type === 'COUNTEROFFER' ? 'Counteroffer' : 'Offer'}`
                  const amountText = event.amount ? `$${Number(event.amount).toFixed(2)}` : 'the proposed amount'
                  return (
                    <li key={event.id}>
                      <div className="lc-timeline-head">
                        <strong>{eventLabel}</strong>
                        {event.amount ? <strong><Money value={event.amount} /></strong> : null}
                      </div>
                      <p>{event.message || 'No offer notes provided.'}</p>
                      {isPayerCounteroffer ? (
                        <p className="lc-muted">
                          Prepared for provider review (POC only; no external delivery).
                        </p>
                      ) : null}
                      <small className="lc-muted"><Timestamp value={event.created_at} /></small>
                      {decisionPending ? (
                        <div className="lc-actions" style={{ marginTop: '0.5rem' }}>
                          {can('ACCEPT_OFFER') ? (
                            <button
                              className="lc-button primary"
                              type="button"
                              disabled={busy}
                              onClick={() => onSubmitOffer(c.disputeId, {
                                action_type: 'ACCEPT',
                                amount: null,
                                notes: `Payer accepted the provider ${event.event_type === 'COUNTEROFFER' ? 'counteroffer' : 'offer'} of ${amountText}.`,
                              })}
                            >
                              Accept Offer
                            </button>
                          ) : null}
                          {can('REJECT_OFFER') ? (
                            <button
                              className="lc-button"
                              type="button"
                              disabled={busy}
                              onClick={() => onSubmitOffer(c.disputeId, {
                                action_type: 'REJECT',
                                amount: null,
                                notes: `Payer denied the provider ${event.event_type === 'COUNTEROFFER' ? 'counteroffer' : 'offer'} of ${amountText}.`,
                              })}
                            >
                              Deny Offer
                            </button>
                          ) : null}
                        </div>
                      ) : null}
                    </li>
                  )
                })}
              </ul>
            ) : <p className="lc-muted">No offers or counteroffers have been recorded for this case.</p>}
          </section>

          {can('RECORD_SETTLEMENT') ? (
            <form
              className="lc-form-grid compact"
              onSubmit={(e) => {
                e.preventDefault()
                if (!window.confirm(`Approve and record mutual settlement of $${settlementForm.settlement_amount} for ${c.disputeId}?`)) return
                onRecordSettlement(c.disputeId, settlementForm)
              }}
            >
              <h3>3. Record Mutual Settlement &amp; Approval</h3>
              <label>
                Agreed settlement amount ($)
                <input
                  type="number"
                  step="0.01"
                  min="0.01"
                  required
                  value={settlementForm.settlement_amount}
                  onChange={(e) => setSettlementForm({ ...settlementForm, settlement_amount: e.target.value })}
                />
              </label>
              <label>
                Settlement terms
                <input
                  required
                  minLength="3"
                  value={settlementForm.settlement_terms}
                  onChange={(e) => setSettlementForm({ ...settlementForm, settlement_terms: e.target.value })}
                />
              </label>
              <label>
                Approval notes
                <input value={settlementForm.notes} onChange={(e) => setSettlementForm({ ...settlementForm, notes: e.target.value })} />
              </label>
              <label className="lc-check">
                <input
                  type="checkbox"
                  required
                  checked={settlementForm.agreed_by_both_parties}
                  onChange={(e) => setSettlementForm({ ...settlementForm, agreed_by_both_parties: e.target.checked })}
                />
                Confirm both parties agreed and human reviewer approves settlement
              </label>
              <button className="lc-button primary" disabled={busy}>Approve &amp; Record Settlement</button>
            </form>
          ) : null}

          {c.negotiationStatus === 'AGREEMENT_REACHED' ? (
            <div className="lc-subcard" style={{ marginTop: '0.75rem' }}>
              <strong>Settlement Summary · <Money value={c.settlementAmount} /></strong>
              <p className="lc-muted">
                Approved by: {c.settlementApprovedBy} at <Timestamp value={c.settlementApprovedAt} /> · Fulfillment: {c.settlementFulfillmentStatus}
              </p>
              <p>{c.settlementTerms}</p>
              {can('FULFILL_SETTLEMENT') ? (
                <form
                  className="lc-form-grid compact"
                  onSubmit={(e) => {
                    e.preventDefault()
                    onFulfillSettlement(c.disputeId, fulfillForm)
                  }}
                >
                  <label>
                    Fulfillment reference
                    <input required minLength="2" value={fulfillForm.fulfillment_reference} onChange={(e) => setFulfillForm({ ...fulfillForm, fulfillment_reference: e.target.value })} />
                  </label>
                  <label>
                    Fulfillment notes
                    <input value={fulfillForm.notes} onChange={(e) => setFulfillForm({ ...fulfillForm, notes: e.target.value })} />
                  </label>
                  <button className="lc-button primary" disabled={busy}>Mark Settlement Fulfilled</button>
                </form>
              ) : null}
              {can('PROCESS_PAYMENT') ? (
                <form
                  className="lc-form-grid compact"
                  onSubmit={async (e) => {
                    e.preventDefault()
                    const ok = await onProcessPayment(c.disputeId, paymentForm)
                    if (ok) setPaymentForm({ payment_reference: '', notes: '' })
                  }}
                >
                  <h3>Judgment &amp; Final Payment</h3>
                  <label>
                    Payment reference
                    <input required minLength="2" value={paymentForm.payment_reference} onChange={(e) => setPaymentForm({ ...paymentForm, payment_reference: e.target.value })} />
                  </label>
                  <label>
                    Payment notes
                    <input value={paymentForm.notes} onChange={(e) => setPaymentForm({ ...paymentForm, notes: e.target.value })} />
                  </label>
                  <button className="lc-button primary" disabled={busy}>Process Final Payment</button>
                </form>
              ) : null}
              {c.paymentStatus === 'COMPLETED' ? (
                <p className="lc-muted">Payment: <Money value={c.paymentAmount} /> · Reference: {c.paymentReference} · Remittance: {c.remittanceReference}</p>
              ) : null}
            </div>
          ) : null}

          {can('FAIL_NEGOTIATION') ? (
            <form
              className="lc-form-grid compact"
              onSubmit={(e) => {
                e.preventDefault()
                if (!window.confirm(`Mark negotiation failed for ${c.disputeId} and escalate to IDR Management?`)) return
                onFailNegotiation(c.disputeId, failReason)
              }}
            >
              <h3>4. Escalate Failed Negotiation to IDR</h3>
              <label>
                Failure reason
                <input required minLength="3" value={failReason} onChange={(e) => setFailReason(e.target.value)} />
              </label>
              <button className="lc-button secondary" disabled={busy}>Mark Negotiation Failed (Proceed to IDR)</button>
            </form>
          ) : null}

          {c.negotiationStatus === 'FAILED' ? (
            <div className="lc-subcard" style={{ marginTop: '0.75rem' }}>
              <div className="lc-panel-head">
                <strong>IDR Lifecycle (Human-Controlled)</strong>
                <StatusPill value={c.idrStatus} />
              </div>
              <p className="lc-muted">
                IDR Readiness: <StatusPill value={idrReadiness?.overall_status || 'NOT_RUN'} /> {idrReadiness?.overall_explanation || 'Human reviewer authorization is required before IDR submission.'}
              </p>
              {can('SELECT_IDR_ENTITY') ? (
                <form
                  className="lc-form-grid compact"
                  onSubmit={async (e) => {
                    e.preventDefault()
                    const ok = await onSelectIdrEntity(c.disputeId, idrSelectionForm)
                    if (ok) setIdrSelectionForm({ idr_entity: '', selection_notes: '' })
                  }}
                >
                  <h3>IDR Selection · 4-Day Window</h3>
                  <label>
                    Selected IDR entity
                    <input required minLength="2" value={idrSelectionForm.idr_entity} onChange={(e) => setIdrSelectionForm({ ...idrSelectionForm, idr_entity: e.target.value })} />
                  </label>
                  <label>
                    Selection notes
                    <input value={idrSelectionForm.selection_notes} onChange={(e) => setIdrSelectionForm({ ...idrSelectionForm, selection_notes: e.target.value })} />
                  </label>
                  <button className="lc-button primary" disabled={busy}>Record IDR Selection</button>
                </form>
              ) : null}
              {can('SUBMIT_IDR_EOB') ? (
                <form
                  className="lc-form-grid compact"
                  onSubmit={async (e) => {
                    e.preventDefault()
                    const ok = await onSubmitIdrEob(c.disputeId, idrEobForm)
                    if (ok) setIdrEobForm({ eob_document_ref: '', submission_notes: '' })
                  }}
                >
                  <h3>EOB Submission to IDR</h3>
                  <label>
                    EOB document reference
                    <input required minLength="2" value={idrEobForm.eob_document_ref} onChange={(e) => setIdrEobForm({ ...idrEobForm, eob_document_ref: e.target.value })} />
                  </label>
                  <label>
                    Submission notes
                    <input value={idrEobForm.submission_notes} onChange={(e) => setIdrEobForm({ ...idrEobForm, submission_notes: e.target.value })} />
                  </label>
                  <button className="lc-button primary" disabled={busy}>Record EOB Submission</button>
                </form>
              ) : null}
              {c.idrAuthorizedBy ? (
                <p className="lc-muted">Authorized by {c.idrAuthorizedBy} at <Timestamp value={c.idrAuthorizedAt} /> — {c.idrAuthorizationReason}</p>
              ) : null}
              {c.idrSelectedEntity ? (
                <p className="lc-muted">Selected entity: {c.idrSelectedEntity} · <Timestamp value={c.idrSelectedAt} /></p>
              ) : null}
              {c.eobSubmissionStatus === 'SUBMITTED' ? (
                <p className="lc-muted">EOB reference: {c.eobDocumentRef} · Submitted <Timestamp value={c.eobSubmittedAt} /></p>
              ) : null}
              {c.idrSubmittedBy ? (
                <p className="lc-muted">Submitted by {c.idrSubmittedBy} at <Timestamp value={c.idrSubmittedAt} /> (Ref: {c.idrReference})</p>
              ) : null}
              {c.idrDeterminationOutcome ? (
                <p><strong>Determination:</strong> {c.idrDeterminationOutcome} · <Money value={c.idrDeterminationAmount} /> — {c.idrDeterminationNotes}</p>
              ) : null}

              {can('AUTHORIZE_IDR') ? (
                <form
                  className="lc-form-grid compact"
                  onSubmit={(e) => {
                    e.preventDefault()
                    if (!window.confirm(`Authorize Federal/Alternative IDR escalation for ${c.disputeId}?`)) return
                    onAuthorizeIdr(c.disputeId, idrAuthForm)
                  }}
                >
                  <label className="lc-check">
                    <input
                      type="checkbox"
                      required
                      checked={idrAuthForm.human_authorized}
                      onChange={(e) => setIdrAuthForm({ ...idrAuthForm, human_authorized: e.target.checked })}
                    />
                    Human reviewer explicitly authorizes IDR submission
                  </label>
                  <label>
                    Authorization reason
                    <input required minLength="3" value={idrAuthForm.authorization_reason} onChange={(e) => setIdrAuthForm({ ...idrAuthForm, authorization_reason: e.target.value })} />
                  </label>
                  <button className="lc-button primary" disabled={busy}>Authorize IDR</button>
                </form>
              ) : null}

              {can('SUBMIT_IDR') ? (
                <form
                  className="lc-form-grid compact"
                  onSubmit={(e) => {
                    e.preventDefault()
                    if (!window.confirm(`Submit IDR filing (${idrSubmitForm.idr_reference}) for ${c.disputeId}?`)) return
                    onSubmitIdr(c.disputeId, idrSubmitForm)
                  }}
                >
                  <label className="lc-check">
                    <input
                      type="checkbox"
                      required
                      checked={idrSubmitForm.confirm_human_submission}
                      onChange={(e) => setIdrSubmitForm({ ...idrSubmitForm, confirm_human_submission: e.target.checked })}
                    />
                    Confirm human IDR filing submission
                  </label>
                  <label>
                    IDR filing reference
                    <input required minLength="3" value={idrSubmitForm.idr_reference} onChange={(e) => setIdrSubmitForm({ ...idrSubmitForm, idr_reference: e.target.value })} />
                  </label>
                  <label>
                    Submission notes
                    <input required minLength="3" value={idrSubmitForm.submission_notes} onChange={(e) => setIdrSubmitForm({ ...idrSubmitForm, submission_notes: e.target.value })} />
                  </label>
                  <button className="lc-button primary" disabled={busy}>Submit IDR</button>
                </form>
              ) : null}

              {can('RECORD_IDR_OUTCOME') ? (
                <form
                  className="lc-form-grid compact"
                  onSubmit={(e) => {
                    e.preventDefault()
                    onRecordIdrOutcome(c.disputeId, idrOutcomeForm)
                  }}
                >
                  <label>
                    Determination outcome
                    <select value={idrOutcomeForm.outcome} onChange={(e) => setIdrOutcomeForm({ ...idrOutcomeForm, outcome: e.target.value })}>
                      <option value="PAYER_PREVAILED">Payer Prevailed</option>
                      <option value="PROVIDER_PREVAILED">Provider Prevailed</option>
                      <option value="SPLIT">Split Decision</option>
                      <option value="SETTLED_IN_IDR">Settled in IDR</option>
                      <option value="DISMISSED">Dismissed</option>
                    </select>
                  </label>
                  <label>
                    Determination amount ($)
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      required
                      value={idrOutcomeForm.determination_amount}
                      onChange={(e) => setIdrOutcomeForm({ ...idrOutcomeForm, determination_amount: e.target.value })}
                    />
                  </label>
                  <label>
                    Determination notes
                    <input required minLength="3" value={idrOutcomeForm.determination_notes} onChange={(e) => setIdrOutcomeForm({ ...idrOutcomeForm, determination_notes: e.target.value })} />
                  </label>
                  <button className="lc-button primary" disabled={busy}>Record IDR Outcome</button>
                </form>
              ) : null}
            </div>
          ) : null}

          {can('CLOSE_CASE') ? (
            <form
              className="lc-form-grid compact"
              onSubmit={(e) => {
                e.preventDefault()
                if (!window.confirm(`Permanently close dispute case ${c.disputeId}?`)) return
                onCloseCase(c.disputeId, closureNotes)
              }}
            >
              <h3>Close Dispute Case</h3>
              <label>
                Closure notes
                <input required minLength="3" value={closureNotes} onChange={(e) => setClosureNotes(e.target.value)} />
              </label>
              <button className="lc-button primary" disabled={busy}>Close Case</button>
            </form>
          ) : null}
        </article>

        <article className="lc-panel">
          <h2>Offers, Communications &amp; Audit Trail</h2>

          {can('RECORD_COMMUNICATION') ? (
            <form
              className="lc-form-grid compact"
              style={{ marginTop: 0, paddingTop: 0, borderTop: 0 }}
              onSubmit={async (e) => {
                e.preventDefault()
                const ok = await onRecordCommunication(c.disputeId, commForm)
                if (ok) setCommForm({ ...commForm, message: '' })
              }}
            >
              <label>
                Party
                <select value={commForm.party} onChange={(e) => setCommForm({ ...commForm, party: e.target.value })}>
                  <option value="PAYER">Payer</option>
                  <option value="PROVIDER">Provider</option>
                  <option value="REVIEWER">Reviewer</option>
                </select>
              </label>
              <label>
                Channel
                <select value={commForm.channel} onChange={(e) => setCommForm({ ...commForm, channel: e.target.value })}>
                  <option value="PORTAL">Portal</option>
                  <option value="EMAIL">Email</option>
                  <option value="PHONE">Phone</option>
                  <option value="LETTER">Letter</option>
                  <option value="INTERNAL_NOTE">Internal Note</option>
                </select>
              </label>
              <label>
                Communication message
                <input required minLength="3" value={commForm.message} onChange={(e) => setCommForm({ ...commForm, message: e.target.value })} />
              </label>
              <button className="lc-button secondary" disabled={busy}>Log Communication</button>
            </form>
          ) : null}

          <div className="lc-subcard" style={{ marginTop: '0.75rem' }}>
            <strong>Offer &amp; Counteroffer History ({offerEvents.length})</strong>
            {offerEvents.length ? (
              <ul className="lc-timeline">
                {offerEvents.map((ev) => (
                  <li key={ev.id}>
                    <div className="lc-timeline-head">
                      <strong>{ev.party} · {ev.decision || ev.event_type}</strong>
                      <span>{ev.amount ? <Money value={ev.amount} /> : '—'} · <Timestamp value={ev.created_at} /></span>
                    </div>
                    <p className="lc-muted">{ev.message} (by {ev.actor_subject} [{ev.actor_role}])</p>
                  </li>
                ))}
              </ul>
            ) : <p className="lc-muted">No offers or counteroffers recorded yet.</p>}
          </div>

          <div className="lc-subcard" style={{ marginTop: '0.75rem' }}>
            <strong>Negotiation Communications ({commEvents.length})</strong>
            {commEvents.length ? (
              <ul className="lc-timeline">
                {commEvents.map((ev) => (
                  <li key={ev.id}>
                    <div className="lc-timeline-head">
                      <strong>{ev.party} ({ev.metadata?.channel || 'PORTAL'})</strong>
                      <span><Timestamp value={ev.created_at} /></span>
                    </div>
                    <p>{ev.message}</p>
                    <small className="lc-muted">Logged by {ev.actor_subject} [{ev.actor_role}]</small>
                  </li>
                ))}
              </ul>
            ) : <p className="lc-muted">No negotiation communications logged yet.</p>}
          </div>

          <div className="lc-subcard" style={{ marginTop: '0.75rem' }}>
            <strong>Full Negotiation &amp; Reviewer Audit Trail ({negotiationEvents.length} CRM events · {dispute.auditHistory?.length ?? 0} Dispute audit entries)</strong>
            <ul className="lc-timeline">
              {negotiationEvents.map((ev) => (
                <li key={ev.id}>
                  <div className="lc-timeline-head">
                    <strong>{ev.event_type} ({ev.party})</strong>
                    <span><Timestamp value={ev.created_at} /></span>
                  </div>
                  <p className="lc-muted">{ev.message || ev.decision || 'Recorded'} · {ev.actor_subject} [{ev.actor_role}]</p>
                </li>
              ))}
              {(dispute.auditHistory || []).map((entry, idx) => (
                <li key={`${entry.timestamp}-${idx}`}>
                  <div className="lc-timeline-head">
                    <strong>DISPUTE_AUDIT</strong>
                    <span><Timestamp value={entry.timestamp} /></span>
                  </div>
                  <p className="lc-muted">{entry.action} · {entry.user}</p>
                </li>
              ))}
            </ul>
          </div>
        </article>
      </div>
    </div>
  )
}
