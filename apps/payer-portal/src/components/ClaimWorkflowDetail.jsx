import { useState } from 'react'
import { OFFICIAL_PY_AGENTS } from '../utils/workflowGuidance'

function StatusBadge({ value }) {
  const tone = ['FAILED', 'REJECTED', 'EXPIRED', 'INVALID', 'OVERDUE', 'BLOCKED', 'NOT_READY', 'INCOMPLETE'].includes(value)
    ? 'danger'
    : ['COMPLETED', 'VALIDATED', 'ADJUDICATED', 'REMITTANCE_GENERATED', 'APPROVED', 'READY', 'ELIGIBLE', 'COMPLIANT', 'HANDED_OVER', 'CLOSED_AGREED'].includes(value)
      ? 'success'
      : ['PARTIAL', 'PARTIAL_ASSESSMENT', 'PENDING_REVIEW', 'URGENT', 'HIGH', 'IN_PROGRESS', 'RUNNING', 'DISPUTED'].includes(value)
        ? 'info'
        : 'neutral'
  return <span className={`lc-status ${tone}`}>{value || 'PENDING'}</span>
}

function money(val) {
  if (val === null || val === undefined || val === '') return 'Pending'
  const num = Number(val)
  return Number.isFinite(num) ? `$${num.toFixed(2)}` : 'Pending'
}

export default function ClaimWorkflowDetail({
  claimDetail,
  linkedDispute,
  workflowResult,
  busy,
  hasPermission,
  adjudication,
  setAdjudication,
  disputeForm,
  setDisputeForm,
  documentFile,
  setDocumentFile,
  onBackDashboard,
  onBackClaims,
  onAdjudicate,
  onProcessPayment,
  onProviderAgree,
  onInitiateDispute,
  onRunAssessment,
  onHandOverToCrm,
}) {
  const [confirmAgree, setConfirmAgree] = useState(false)
  const [confirmHandover, setConfirmHandover] = useState(false)
  const [decisionChoice, setDecisionChoice] = useState(linkedDispute ? 'dispute' : 'agree')

  const claim = claimDetail.claim || {}
  const status = claimDetail.claim_status
  const adj = claimDetail.adjudication_result
  const pay = claimDetail.payment_result
  const wfData = workflowResult?.data || {}
  const wfStatus = workflowResult?.workflow_status || linkedDispute?.workflowStatus
  const evidenceStatus = wfData?.evidence_readiness_result?.readiness_status
  const eligibilityStatus = wfData?.eligibility_pathway_result?.status
  const isBlocked = wfStatus === 'FAILED'
    || ['NOT_READY', 'INCOMPLETE', 'MISSING_EVIDENCE'].includes(evidenceStatus)
    || eligibilityStatus === 'NOT_ELIGIBLE'

  const billed = claimDetail.claim_intake_result?.total_billed
    ?? (Array.isArray(claim.lines) ? claim.lines.reduce((s, l) => s + Number(l.billed_amount || 0), 0) : null)
  const allowed = adj?.total_allowed ?? linkedDispute?.allowedAmount ?? null
  const paid = pay?.payment_amount ?? linkedDispute?.paidAmount ?? null
  const disputedAmt = linkedDispute?.amount ?? (billed !== null && paid !== null ? Math.max(0, Number(billed) - Number(paid)) : null)
  const paymentDiff = billed !== null && paid !== null ? Math.max(0, Number(billed) - Number(paid)) : null

  const intakeDone = ['VALIDATED', 'ADJUDICATED', 'PAYMENT_PROCESSED', 'REMITTANCE_GENERATED', 'CLOSED_AGREED', 'DISPUTED'].includes(status)
  const amountDone = ['ADJUDICATED', 'PAYMENT_PROCESSED', 'REMITTANCE_GENERATED', 'CLOSED_AGREED', 'DISPUTED'].includes(status)
  const disputeDone = status === 'CLOSED_AGREED' || Boolean(linkedDispute)
  const aiDone = wfStatus === 'COMPLETED' || status === 'CLOSED_AGREED'
  const decisionDone = status === 'CLOSED_AGREED' || Boolean(linkedDispute?.handedOverToCrm)

  const stages = [
    { id: 1, label: 'Claim Intake', state: intakeDone ? 'done' : 'active' },
    { id: 2, label: 'AI Analysis', state: aiDone ? 'done' : linkedDispute ? (isBlocked ? 'blocked' : 'active') : (intakeDone ? 'active' : 'pending') },
    { id: 3, label: 'Amount Review', state: amountDone ? 'done' : (intakeDone ? 'active' : 'pending') },
    { id: 4, label: 'Provider Dispute', state: disputeDone ? 'done' : (status === 'REMITTANCE_GENERATED' ? 'active' : 'pending') },
    { id: 5, label: 'Decision', state: decisionDone ? 'done' : (isBlocked ? 'blocked' : (wfStatus === 'COMPLETED' ? 'active' : 'pending')) },
  ]

  let outcomeLabel = 'Claim Processing in Progress'
  if (status === 'CLOSED_AGREED') outcomeLabel = 'Claim Closed – Provider Agreed'
  else if (linkedDispute?.handedOverToCrm) outcomeLabel = 'Handed Over to CRM'
  else if (isBlocked) outcomeLabel = 'Blocked – Missing Evidence or Eligibility'
  else if (wfStatus === 'COMPLETED') outcomeLabel = 'Ready for CRM Handover'
  else if (linkedDispute && (wfStatus === 'RUNNING' || wfStatus === 'PENDING')) outcomeLabel = 'Pre-IDR Assessment in Progress'
  else if (linkedDispute) outcomeLabel = 'Pre-IDR Assessment Pending'

  return (
    <>
      <div className="lc-panel-head" style={{ marginBottom: '0.75rem' }}>
        <div className="lc-actions">
          <button type="button" className="lc-button secondary" onClick={onBackDashboard}>← Back to Dashboard</button>
          <button type="button" className="lc-button secondary" onClick={onBackClaims}>← Back to Claims</button>
        </div>
        <StatusBadge value={status} />
      </div>

      <ol className="wf-stepper" aria-label="Claim workflow progress">
        {stages.map((st) => (
          <li key={st.id} className={`wf-step ${st.state === 'done' ? 'done' : st.state === 'active' || st.state === 'blocked' ? 'active' : ''}`}>
            <span className="wf-step-circle" style={st.state === 'blocked' ? { borderColor: '#DC2626', color: '#DC2626', background: '#FEF2F2' } : undefined}>
              {st.state === 'done' ? '✓' : st.state === 'blocked' ? '!' : st.id}
            </span>
            <span className="wf-step-label">{st.label}</span>
          </li>
        ))}
      </ol>

      <div className="wf-three-grid">
        <article className="wf-card">
          <h3>1. Claim Intake</h3>
          <div className="wf-kv-list">
            <div className="wf-kv-row"><span>Claim ID</span><strong>{claim.claim_number || claimDetail.claim_number}</strong></div>
            <div className="wf-kv-row"><span>Provider</span><strong>{claim.provider_name || '—'}</strong></div>
            <div className="wf-kv-row"><span>Member ID</span><strong>{claim.member_id || '—'}</strong></div>
            <div className="wf-kv-row"><span>Service Date</span><strong>{claim.service_date || '—'}</strong></div>
            <div className="wf-kv-row"><span>Billed Amount</span><strong>{money(billed)}</strong></div>
            <div className="wf-kv-row"><span>Claim Status</span><StatusBadge value={status} /></div>
            <div className="wf-kv-row"><span>Procedure Codes</span><strong>{(claim.lines || []).map((l) => l.procedure_code).join(', ') || '—'}</strong></div>
          </div>
        </article>

        <article className="wf-card">
          <h3>3. Amount Review</h3>
          <div className="wf-amount-tiles">
            <div className="wf-amount-tile billed"><span>Billed Amount</span><strong>{money(billed)}</strong></div>
            <div className="wf-amount-tile allowed"><span>Allowed Amount</span><strong>{money(allowed)}</strong></div>
            <div className="wf-amount-tile paid"><span>Paid Amount</span><strong>{money(paid)}</strong></div>
          </div>
          <div className="wf-kv-list" style={{ marginTop: '0.5rem' }}>
            <div className="wf-kv-row highlight"><span>Payment Difference</span><strong>{money(paymentDiff)}</strong></div>
            <div className="wf-kv-row"><span>Disputed Amount</span><strong>{linkedDispute ? money(disputedAmt) : (status === 'CLOSED_AGREED' ? '$0.00' : money(disputedAmt))}</strong></div>
          </div>
          {status === 'VALIDATED' && hasPermission('claim:adjudicate') ? (
            <form className="lc-form-grid compact" onSubmit={onAdjudicate} style={{ gridTemplateColumns: '1fr 1fr', margin: '0.5rem 0 0' }}>
              <label>Allowed amount<input required type="number" min="0" step="0.01" value={adjudication.allowed_amount} onChange={(e) => setAdjudication({ ...adjudication, allowed_amount: e.target.value })} /></label>
              <label>Member responsibility<input required type="number" min="0" step="0.01" value={adjudication.member_responsibility} onChange={(e) => setAdjudication({ ...adjudication, member_responsibility: e.target.value })} /></label>
              <button className="lc-button primary" style={{ gridColumn: '1 / -1' }} disabled={busy}>Adjudicate &amp; Calculate</button>
            </form>
          ) : null}
          {status === 'ADJUDICATED' && hasPermission('claim:payment_simulate') ? (
            <button type="button" className="lc-button primary" style={{ marginTop: 'auto' }} onClick={onProcessPayment} disabled={busy}>
              Process Payment &amp; Remittance
            </button>
          ) : null}
        </article>

        <article className="wf-card">
          <h3>4. Provider Dispute</h3>
          {status === 'REMITTANCE_GENERATED' && !linkedDispute ? (
            <>
              <div className="wf-radio-stack">
                <button type="button" className={`wf-radio-card ${decisionChoice === 'agree' ? 'selected' : ''}`} onClick={() => { setDecisionChoice('agree'); setConfirmAgree(false) }}>
                  <input type="radio" readOnly checked={decisionChoice === 'agree'} aria-label="Provider Agrees with Payment" />
                  <div><strong>Provider Agrees with Payment</strong><small>Close claim – No dispute or CRM handover.</small></div>
                </button>
                <button type="button" className={`wf-radio-card ${decisionChoice === 'dispute' ? 'selected' : ''}`} onClick={() => { setDecisionChoice('dispute'); setConfirmAgree(false) }}>
                  <input type="radio" readOnly checked={decisionChoice === 'dispute'} aria-label="Provider Disputes the Payment" />
                  <div><strong>Provider Disputes the Payment</strong><small>Initiate Pre-IDR dispute &amp; assessment.</small></div>
                </button>
              </div>
              {decisionChoice === 'agree' && hasPermission('claim:dispute_initiate') ? (
                <div style={{ marginTop: '0.5rem', display: 'grid', gap: '0.45rem' }}>
                  <label className="lc-check" style={{ fontSize: '12.5px', fontWeight: 500 }}>
                    <input type="checkbox" checked={confirmAgree} onChange={(e) => setConfirmAgree(e.target.checked)} />
                    I confirm the provider agreed with the payment.
                  </label>
                  <button
                    type="button"
                    className="lc-button login-turquoise-btn"
                    disabled={busy || !confirmAgree}
                    onClick={() => onProviderAgree(claimDetail.claim_id)}
                  >
                    Confirm &amp; Close Claim (Agreed)
                  </button>
                </div>
              ) : null}
              {decisionChoice === 'dispute' && hasPermission('claim:dispute_initiate') ? (
                <form className="lc-form-grid compact" onSubmit={onInitiateDispute} style={{ gridTemplateColumns: '1fr 1fr', margin: '0.5rem 0 0' }}>
                  <label style={{ gridColumn: '1 / -1' }} className="lc-check">
                    <input type="checkbox" required checked={disputeForm.provider_formally_initiates} onChange={(e) => setDisputeForm({ ...disputeForm, provider_formally_initiates: e.target.checked })} />
                    Provider formally initiates dispute
                  </label>
                  <label style={{ gridColumn: '1 / -1' }}>Reason<textarea required minLength="3" value={disputeForm.reason} onChange={(e) => setDisputeForm({ ...disputeForm, reason: e.target.value })} /></label>
                  <label>Disputed amount<input required type="number" min="0.01" step="0.01" value={disputeForm.amount_in_dispute} onChange={(e) => setDisputeForm({ ...disputeForm, amount_in_dispute: e.target.value })} /></label>
                  <label>Deadline<input required type="date" value={disputeForm.deadline} onChange={(e) => setDisputeForm({ ...disputeForm, deadline: e.target.value })} /></label>
                  <label>Received date<input required type="date" value={disputeForm.received_date} onChange={(e) => setDisputeForm({ ...disputeForm, received_date: e.target.value })} /></label>
                  <label>Reviewer<input required value={disputeForm.assigned_reviewer} onChange={(e) => setDisputeForm({ ...disputeForm, assigned_reviewer: e.target.value })} /></label>
                  <button className="lc-button primary" style={{ gridColumn: '1 / -1' }} disabled={busy}>Initiate Dispute &amp; Continue</button>
                </form>
              ) : null}
            </>
          ) : linkedDispute ? (
            <div className="wf-kv-list">
              <div className="wf-kv-row"><span>Dispute ID</span><strong>{linkedDispute.id}</strong></div>
              <div className="wf-kv-row"><span>Assessment</span><StatusBadge value={wfStatus || 'PENDING'} /></div>
              {wfStatus !== 'COMPLETED' && hasPermission('workflow:execute') ? (
                <form className="lc-form-grid compact" onSubmit={onRunAssessment} style={{ gridTemplateColumns: '1fr', margin: '0.4rem 0 0' }}>
                  <label>Supporting EOB / ERA<input required type="file" onChange={(e) => setDocumentFile(e.target.files?.[0] ?? null)} /></label>
                  <button className="lc-button primary" disabled={busy || !documentFile}>Run Pre-IDR Assessment</button>
                </form>
              ) : null}
            </div>
          ) : (
            <p className="lc-muted" style={{ margin: 0 }}>
              {status === 'CLOSED_AGREED' ? 'Claim closed by provider agreement. No dispute initiated.' : 'Complete adjudication and payment remittance to record provider decision.'}
            </p>
          )}
        </article>
      </div>

      <div className="lc-two-col">
        <article className="wf-card">
          <h3>2. AI Analysis Summary</h3>
          <div className="wf-kv-list">
            <div className="wf-kv-row"><span>Document Analysis</span><strong>{wfData?.document_result?.status || linkedDispute?.agentStatus?.['PY-02'] || 'Pending'}</strong></div>
            <div className="wf-kv-row"><span>Claim Reconciliation</span><strong>{wfData?.reconciliation_result?.status || linkedDispute?.agentStatus?.['PY-03'] || 'Pending'}</strong></div>
            <div className="wf-kv-row"><span>Data Validation</span><strong>{wfData?.validation_result?.status || linkedDispute?.agentStatus?.['PY-04'] || 'Pending'}</strong></div>
            <div className="wf-kv-row"><span>Financial Exposure</span><strong>{wfData?.financial_exposure_result?.exposure_amount ? money(wfData.financial_exposure_result.exposure_amount) : (linkedDispute?.agentStatus?.['PY-12'] || 'Pending')}</strong></div>
            <div className="wf-kv-row"><span>Similar Dispute Findings</span><strong>{wfData?.similar_dispute_result?.matches?.length !== undefined ? `${wfData.similar_dispute_result.matches.length} comparable cases` : (linkedDispute?.agentStatus?.['PY-14'] || 'Pending')}</strong></div>
            <div className="wf-kv-row"><span>Dispute Triage</span><strong>{wfData?.dispute_triage_result?.priority || wfData?.dispute_triage_result?.triage_tier || linkedDispute?.agentStatus?.['PY-13'] || 'Pending'}</strong></div>
          </div>
          {linkedDispute ? (
            <details style={{ marginTop: '0.75rem' }}>
              <summary style={{ cursor: 'pointer', fontWeight: 600 }}>Technical Agent Details</summary>
              <div className="lc-checklist" style={{ marginTop: '0.5rem' }}>
                {OFFICIAL_PY_AGENTS.map((ag) => (
                  <div className="lc-check-item" key={ag.id}>
                    <span>{ag.name}</span>
                    <StatusBadge value={workflowResult?.agent_status?.[ag.id] || linkedDispute.agentStatus?.[ag.id] || 'PENDING'} />
                  </div>
                ))}
              </div>
            </details>
          ) : null}
        </article>

        <article className="wf-card">
          <h3>5. Decision &amp; Handover</h3>
          <div className="wf-kv-list">
            <div className="wf-kv-row highlight"><span>Outcome</span><strong>{outcomeLabel}</strong></div>
            {linkedDispute ? (
              <>
                <div className="wf-kv-row"><span>Eligibility</span><strong>{eligibilityStatus || 'Pending'}</strong></div>
                <div className="wf-kv-row"><span>Evidence Readiness</span><strong>{evidenceStatus || 'Pending'}</strong></div>
                <div className="wf-kv-row"><span>CRM Handover</span><StatusBadge value={linkedDispute.handedOverToCrm ? 'HANDED_OVER' : 'NOT_SENT'} /></div>
              </>
            ) : null}
          </div>
          {linkedDispute && wfStatus === 'COMPLETED' && !isBlocked && hasPermission('workflow:execute') ? (
            <div style={{ marginTop: 'auto', display: 'grid', gap: '0.45rem', paddingTop: '0.6rem' }}>
              <label className="lc-check" style={{ fontSize: '12.5px', fontWeight: 500 }}>
                <input type="checkbox" checked={confirmHandover} onChange={(e) => setConfirmHandover(e.target.checked)} />
                I confirm this Pre-IDR assessment is ready for Payer CRM handover.
              </label>
              <button
                type="button"
                className="lc-button login-turquoise-btn"
                disabled={busy || !confirmHandover}
                onClick={() => onHandOverToCrm(linkedDispute.id)}
              >
                {linkedDispute.handedOverToCrm ? 'Confirm & Re-sync CRM Handover →' : 'Confirm & Hand Over to CRM →'}
              </button>
            </div>
          ) : null}
        </article>
      </div>
    </>
  )
}
