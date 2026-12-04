import { useState } from 'react'
import { formatDeadlineSummary, formatShortTimestamp } from '../utils/workflowGuidance'

function StatusBadge({ value }) {
  const tone = ['FAILED', 'REJECTED', 'EXPIRED', 'INVALID', 'OVERDUE', 'BLOCKED', 'NOT_READY', 'INCOMPLETE', 'NOT_ELIGIBLE'].includes(value)
    ? 'danger'
    : ['COMPLETED', 'VALIDATED', 'READY', 'ELIGIBLE', 'COMPLIANT', 'HANDED_OVER'].includes(value)
      ? 'success'
      : ['PARTIAL', 'PARTIAL_ASSESSMENT', 'PENDING_REVIEW', 'IN_PROGRESS', 'RUNNING'].includes(value)
        ? 'info'
        : 'neutral'
  return <span className={`lc-status ${tone}`}>{value || 'PENDING'}</span>
}

function money(val) {
  if (val === null || val === undefined || val === '') return 'Pending'
  const num = Number(val)
  return Number.isFinite(num) ? `$${num.toFixed(2)}` : 'Pending'
}

export default function DisputeWorkflowDetail({
  dispute,
  workflowResult,
  workflowHistory,
  busy,
  hasPermission,
  onBackDashboard,
  onBackDisputes,
  onHandOverToCrm,
}) {
  const [confirmHandover, setConfirmHandover] = useState(false)
  const data = workflowResult?.data || {}
  const qpa = data.qpa_validation_result || {}
  const pay = data.payment_validation_result || {}
  const elig = data.eligibility_pathway_result || {}
  const deadline = data.deadline_compliance_result || {}
  const evidence = data.evidence_readiness_result || {}
  const wfStatus = workflowResult?.workflow_status || dispute.workflowStatus || 'PENDING'
  const missingDocs = evidence.missing_documents || evidence.missing_evidence || []
  const blocked = wfStatus !== 'COMPLETED'
    || ['NOT_READY', 'INCOMPLETE', 'MISSING_EVIDENCE'].includes(evidence.readiness_status)
    || elig.status === 'NOT_ELIGIBLE'
  const due = formatDeadlineSummary(dispute.deadline)

  return (
    <>
      <div className="lc-panel-head" style={{ marginBottom: '0.75rem' }}>
        <div className="lc-actions">
          <button type="button" className="lc-button secondary" onClick={onBackDashboard}>← Back to Dashboard</button>
          <button type="button" className="lc-button secondary" onClick={onBackDisputes}>← Back to Disputes</button>
        </div>
        <div className="lc-actions">
          <StatusBadge value={wfStatus} />
          <StatusBadge value={dispute.handedOverToCrm ? 'HANDED_OVER' : 'NOT_SENT'} />
        </div>
      </div>

      <div className="wf-three-grid">
        <article className="wf-card">
          <h3>Identifiers &amp; Parties</h3>
          <div className="wf-kv-list">
            <div className="wf-kv-row"><span>Dispute ID</span><strong>{dispute.id}</strong></div>
            <div className="wf-kv-row"><span>Claim ID</span><strong>{dispute.claimId}</strong></div>
            <div className="wf-kv-row"><span>Workflow ID</span><strong>{dispute.workflowId || 'Not Started'}</strong></div>
            <div className="wf-kv-row"><span>Provider</span><strong>{dispute.provider}</strong></div>
            <div className="wf-kv-row"><span>Member ID</span><strong>{dispute.member || '—'}</strong></div>
            <div className="wf-kv-row"><span>Target Deadline</span><strong>{due.text}</strong></div>
          </div>
        </article>

        <article className="wf-card">
          <h3>Financial Summary</h3>
          <div className="wf-amount-tiles">
            <div className="wf-amount-tile billed"><span>Billed</span><strong>{money(dispute.billedAmount)}</strong></div>
            <div className="wf-amount-tile allowed"><span>Allowed</span><strong>{money(dispute.allowedAmount)}</strong></div>
            <div className="wf-amount-tile paid"><span>Paid</span><strong>{money(dispute.paidAmount)}</strong></div>
          </div>
          <div className="wf-kv-list" style={{ marginTop: '0.5rem' }}>
            <div className="wf-kv-row highlight"><span>Disputed Amount</span><strong>{money(dispute.amount)}</strong></div>
            <div className="wf-kv-row"><span>QPA Validation</span><strong>{qpa.status || dispute.agentStatus?.['PY-05'] || 'Pending'}</strong></div>
            <div className="wf-kv-row"><span>Payment Validation</span><strong>{pay.status || dispute.agentStatus?.['PY-06'] || 'Pending'}</strong></div>
          </div>
        </article>

        <article className="wf-card">
          <h3>Readiness &amp; Handover</h3>
          <div className="wf-kv-list">
            <div className="wf-kv-row"><span>Eligibility &amp; Pathway</span><strong>{elig.status || 'Pending'}{elig.pathway ? ` (${elig.pathway})` : ''}</strong></div>
            <div className="wf-kv-row"><span>Deadline Compliance</span><strong>{deadline.status || dispute.agentStatus?.['PY-08'] || 'Pending'}</strong></div>
            <div className="wf-kv-row"><span>Evidence Readiness</span><strong>{evidence.readiness_status || dispute.agentStatus?.['PY-09'] || 'Pending'}</strong></div>
            <div className="wf-kv-row"><span>Missing Evidence</span><strong>{missingDocs.length ? missingDocs.join(', ') : 'None'}</strong></div>
            <div className="wf-kv-row"><span>CRM Handover</span><StatusBadge value={dispute.handedOverToCrm ? 'HANDED_OVER' : 'NOT_SENT'} /></div>
          </div>

          {!blocked && hasPermission('workflow:execute') ? (
            <div style={{ marginTop: 'auto', display: 'grid', gap: '0.45rem', paddingTop: '0.6rem' }}>
              <label className="lc-check" style={{ fontSize: '12.5px', fontWeight: 500 }}>
                <input type="checkbox" checked={confirmHandover} onChange={(e) => setConfirmHandover(e.target.checked)} />
                I confirm this assessment package is ready for Payer CRM handover.
              </label>
              <button
                type="button"
                className="lc-button login-turquoise-btn"
                disabled={busy || !confirmHandover}
                onClick={() => onHandOverToCrm(dispute.id)}
              >
                {dispute.handedOverToCrm ? 'Confirm & Re-sync CRM Handover →' : 'Confirm & Hand Over to CRM →'}
              </button>
            </div>
          ) : (
            <p className="lc-muted" style={{ marginTop: 'auto', marginBottom: 0 }}>
              {missingDocs.length ? `Handover blocked: missing ${missingDocs.join(', ')}.` : 'Complete Pre-IDR readiness checks before CRM handover.'}
            </p>
          )}
        </article>
      </div>

      <article className="lc-panel">
        <div className="lc-two-col">
          <div>
            <h2>Workflow Audit History</h2>
            <div className="wf-kv-list">
              {workflowHistory.slice(0, 6).map((ev, idx) => (
                <div className="wf-kv-row" key={ev.id || idx}>
                  <span>{ev.event_type || (ev.agent_id ? 'Assessment Update' : 'Workflow Event')}</span>
                  <strong>{formatShortTimestamp(ev.created_at || ev.timestamp)}</strong>
                </div>
              ))}
              {!workflowHistory.length ? <p className="lc-muted" style={{ margin: 0 }}>No workflow audit events recorded yet.</p> : null}
            </div>
          </div>

          <div>
            <details>
              <summary style={{ cursor: 'pointer', fontWeight: 700, fontSize: '15px' }}>Review Summary</summary>
              <div className="lc-checklist" style={{ marginTop: '0.65rem' }}>
                {[
                  ['Eligibility', elig.status],
                  ['Deadline Compliance', deadline.status],
                  ['Evidence Readiness', evidence.readiness_status],
                  ['Financial Review', pay.status || qpa.status],
                ].map(([label, status]) => (
                  <div className="lc-check-item" key={label}>
                    <span>{label}</span>
                    <StatusBadge value={status || 'PENDING'} />
                  </div>
                ))}
              </div>
            </details>
          </div>
        </div>
      </article>
    </>
  )
}
