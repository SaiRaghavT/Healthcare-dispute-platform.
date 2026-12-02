import { useEffect, useMemo, useState } from 'react'
import '../styles/preidrCompact.css'
import ClaimWorkflowDetail from '../components/ClaimWorkflowDetail'
import DisputeWorkflowDetail from '../components/DisputeWorkflowDetail'
import SplitLoginScreen from '../components/SplitLoginScreen'
import {
  adjudicateClaim,
  getClaim,
  getClaimDashboard,
  getClaimPayments,
  getClaimRemittances,
  getClaims,
  getCrmDisputes,
  getCurrentActorContext,
  getWorkflowHistory,
  getWorkflowResult,
  initiateClaimDispute,
  recordProviderAgreement,
  runPreIdrWorkflow,
  setCrmSessionActive,
  simulateClaimPayment,
  submitClaim,
  syncCrmCaseHandoff,
} from '../services/crmApi'
import { getOidcManager, handleOidcRedirect } from '../services/oidcClient'
import { OFFICIAL_PY_AGENTS, formatDeadlineSummary, formatShortTimestamp } from '../utils/workflowGuidance'

const PREIDR_NAV = [
  { id: 'Dashboard', label: 'Dashboard' },
  { id: 'ClaimIntake', label: 'Claim Intake' },
  { id: 'Analysis', label: 'Analysis' },
  { id: 'Validation', label: 'Validation' },
  { id: 'DisputePreparation', label: 'Dispute Preparation' },
  { id: 'Handover', label: 'Handover to CRM' },
  { id: 'Reports', label: 'Reports' },
]

const PREIDR_STEPS = [
  { id: 1, label: 'Claim Intake' },
  { id: 2, label: 'AI Analysis' },
  { id: 3, label: 'Amount Review' },
  { id: 4, label: 'Provider Dispute' },
  { id: 5, label: 'Decision' },
]

function Status({ value }) {
  const tone = ['FAILED', 'REJECTED', 'EXPIRED', 'INVALID', 'OVERDUE'].includes(value) ? 'danger'
    : ['COMPLETED', 'VALIDATED', 'ADJUDICATED', 'REMITTANCE_GENERATED', 'APPROVED', 'ASSESSMENT_COMPLETE', 'HANDED_OVER'].includes(value) ? 'success'
      : ['PARTIAL', 'PARTIAL_ASSESSMENT', 'PENDING_REVIEW', 'URGENT', 'HIGH', 'IN_PROGRESS'].includes(value) ? 'info' : 'neutral'
  return <span className={`lc-status ${tone}`}>{value || 'PENDING'}</span>
}

function Modal({ open, title, subtitle, onClose, headerActions, children }) {
  if (!open) return null
  return (
    <div className="lc-drawer-backdrop" onClick={onClose}>
      <aside className="lc-drawer" role="dialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()}>
        <div className="lc-drawer-head">
          <div>
            <h2>{title}</h2>
            {subtitle ? <p className="lc-muted" style={{ margin: '0.2rem 0 0' }}>{subtitle}</p> : null}
          </div>
          <div className="lc-actions">
            {headerActions}
            <button type="button" className="lc-button secondary" onClick={onClose} aria-label={`Close ${title}`}>Close</button>
          </div>
        </div>
        <div className="lc-drawer-body">{children}</div>
      </aside>
    </div>
  )
}

export default function PreIdrEngineApp({ initialToken = '', onConsumeInitialToken, onNavigateApp, standalone = false } = {}) {
  const [token, setToken] = useState('')
  const [oidcReady, setOidcReady] = useState(false)
  const [autoConnecting, setAutoConnecting] = useState(true)
  const [activePage, setActivePage] = useState('Dashboard')
  const [actorProfile, setActorProfile] = useState(null)
  const [claims, setClaims] = useState([])
  const [payments, setPayments] = useState([])
  const [disputes, setDisputes] = useState([])
  const [dashboard, setDashboard] = useState(null)
  const [selectedClaim, setSelectedClaim] = useState(null)
  const [selectedDispute, setSelectedDispute] = useState(null)
  const [workflowResult, setWorkflowResult] = useState(null)
  const [workflowHistory, setWorkflowHistory] = useState([])
  const [focusedDisputeId, setFocusedDisputeId] = useState('')
  const [assessmentTab, setAssessmentTab] = useState('all')
  const [focusedClaimId, setFocusedClaimId] = useState('')
  const [detailMode, setDetailMode] = useState('none')
  const [claimFilter, setClaimFilter] = useState('ALL')
  const [disputeFilter, setDisputeFilter] = useState('ALL')
  const [providerDecision, setProviderDecision] = useState('dispute')
  const [showSubmitModal, setShowSubmitModal] = useState(false)
  const [query, setQuery] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [intake, setIntake] = useState({ claim_number: '', provider_name: '', provider_npi: '', member_id: '', service_date: '', claim_type: 'PROFESSIONAL', procedure_code: '', diagnosis_code: '', billed_amount: '' })
  const [adjudication, setAdjudication] = useState({ allowed_amount: '', member_responsibility: '', covered: true, denial_code: '', reviewer_note: '' })
  const [disputeForm, setDisputeForm] = useState(() => ({ provider_formally_initiates: false, reason: '', amount_in_dispute: '', received_date: new Date().toISOString().slice(0, 10), deadline: '', assigned_reviewer: '' }))
  const [documentFile, setDocumentFile] = useState(null)

  const hasPermission = (perm) => Boolean(actorProfile?.permissions?.includes(perm))

  const clearSession = () => {
    setCrmSessionActive(false, 'preidr')
    setToken(''); setActorProfile(null)
    setClaims([]); setPayments([]); setDisputes([]); setDashboard(null)
    setSelectedClaim(null); setSelectedDispute(null); setWorkflowResult(null); setWorkflowHistory([])
    setDetailMode('none'); setClaimFilter('ALL'); setDisputeFilter('ALL')
    setShowSubmitModal(false); setActivePage('Dashboard'); setBusy(false); setNotice('')
  }

  const refreshAll = async (accessToken) => {
    setCrmSessionActive(true, 'preidr')
    const [me, claimPage, paymentPage, , disputePage, summary] = await Promise.all([
      getCurrentActorContext(accessToken),
      getClaims(accessToken),
      getClaimPayments(accessToken),
      getClaimRemittances(accessToken),
      getCrmDisputes(accessToken),
      getClaimDashboard(accessToken),
    ])
    if (!me?.permissions?.includes('app:preidr')) {
      throw new Error('Access denied (403): your role is not authorized for Pre-IDR Engine.')
    }
    setActorProfile(me)
    setClaims(claimPage.claims || [])
    setPayments(paymentPage.payments || [])
    setDisputes(disputePage.disputes || [])
    setDashboard(summary)
  }

  useEffect(() => {
    let active = true
    const onUnauthorized = () => { if (active) { clearSession(); setError('Your Pre-IDR Engine session has expired. Sign in again.') } }
    window.addEventListener('preidr:unauthorized', onUnauthorized)
    getOidcManager('preidr').then(async (manager) => {
      if (!active) return
      setOidcReady(Boolean(manager))
      if (manager) {
        const callbackPending = new URLSearchParams(window.location.search).has('state')
        try {
          if (callbackPending) {
            const user = await handleOidcRedirect(manager, 'preidr')
            if (user?.access_token) { await refreshAll(user.access_token); setToken(user.access_token) }
            window.history.replaceState({}, document.title, window.location.pathname)
          }
        } catch (err) {
          if (active) setError(err instanceof Error ? err.message : 'Sign-in failed.')
        }
      }
      if (active) setAutoConnecting(false)
    }).catch(() => { if (active) setAutoConnecting(false) })
    return () => { active = false; window.removeEventListener('preidr:unauthorized', onUnauthorized) }
  }, [])

  useEffect(() => {
    if (!initialToken || token) return
    let active = true
    refreshAll(initialToken)
      .then(() => {
        if (!active) return
        setToken(initialToken)
        onConsumeInitialToken?.()
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Sign-in failed.')
      })
      .finally(() => {
        if (active) setAutoConnecting(false)
      })
    return () => { active = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialToken])

  const handleCredentialSuccess = async ({ app, token: newToken }) => {
    setError('')
    if (app === 'crm' && onNavigateApp) {
      onNavigateApp('crm', newToken)
      return
    }
    await refreshAll(newToken)
    setToken(newToken)
    setNotice('Signed in to Pre-IDR Engine.')
  }

  const disconnect = () => {
    getOidcManager('preidr').then((m) => m?.removeUser()).catch(() => {})
    clearSession(); setError('')
  }

  const openClaim = async (claimId) => {
    setBusy(true); setError('')
    try {
      const detail = await getClaim(token, claimId)
      setSelectedClaim(detail); setSelectedDispute(null)
      setFocusedClaimId(claimId); setDetailMode('claim')
      const linked = disputes.find((d) => d.id === detail.dispute_id || d.claimId === detail.claim?.claim_number)
      if (linked?.workflowId) {
        const [wf, hist] = await Promise.all([
          getWorkflowResult(token, linked.workflowId).catch(() => null),
          getWorkflowHistory(token, linked.workflowId).catch(() => ({ events: [] })),
        ])
        setWorkflowResult(wf)
        setWorkflowHistory(hist?.events || hist?.history || [])
      } else {
        setWorkflowResult(null); setWorkflowHistory([])
      }
    } catch (err) { setError(err instanceof Error ? err.message : 'Failed to load claim') }
    finally { setBusy(false) }
  }

  const handleProviderAgree = async (claimId) => {
    setBusy(true); setError(''); setNotice('')
    try {
      await recordProviderAgreement(token, claimId, 'Provider agreed with payment.')
      await refreshAll(token)
      await openClaim(claimId)
      setNotice('Claim closed after provider agreement without CRM handover.')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unable to close claim.')
    } finally {
      setBusy(false)
    }
  }

  const loadDisputeBundle = async (dispute) => {
    if (!dispute?.workflowId || !token) return
    setFocusedDisputeId(dispute.id)
    setBusy(true)
    try {
      const [wf, hist] = await Promise.all([
        getWorkflowResult(token, dispute.workflowId).catch(() => null),
        getWorkflowHistory(token, dispute.workflowId).catch(() => ({ events: [] })),
      ])
      setWorkflowResult(wf)
      setWorkflowHistory(hist?.events || hist?.history || [])
    } finally { setBusy(false) }
  }

  const openDispute = async (dispute) => {
    setSelectedDispute(dispute); setSelectedClaim(null); setWorkflowResult(null); setWorkflowHistory([])
    setFocusedDisputeId(dispute.id); setDetailMode('dispute')
    await loadDisputeBundle(dispute)
  }

  const submitNewClaim = async (e) => {
    e.preventDefault()
    setBusy(true); setError(''); setNotice('')
    try {
      const res = await submitClaim(token, {
        claim_number: intake.claim_number, provider_name: intake.provider_name, provider_npi: intake.provider_npi,
        member_id: intake.member_id, service_date: intake.service_date, claim_type: intake.claim_type,
        lines: [{ line_id: '1', procedure_code: intake.procedure_code, units: '1', billed_amount: intake.billed_amount, diagnosis_codes: intake.diagnosis_code ? [intake.diagnosis_code] : [] }],
      })
      await refreshAll(token)
      setShowSubmitModal(false)
      setNotice(`Claim ${intake.claim_number} submitted and validated.`)
      setIntake({ claim_number: '', provider_name: '', provider_npi: '', member_id: '', service_date: '', claim_type: 'PROFESSIONAL', procedure_code: '', diagnosis_code: '', billed_amount: '' })
      await openClaim(res.claim_id)
    } catch (err) { setError(err instanceof Error ? err.message : 'Submission failed') }
    finally { setBusy(false) }
  }

  const runAdjudication = async (e) => {
    e.preventDefault()
    if (!selectedClaim) return
    setBusy(true); setError('')
    try {
      await adjudicateClaim(token, selectedClaim.claim_id, {
        decisions: [{ line_id: selectedClaim.claim.lines[0].line_id, covered: adjudication.covered, allowed_amount: adjudication.allowed_amount, member_responsibility: adjudication.member_responsibility, denial_code: adjudication.denial_code || null }],
        reviewer_note: adjudication.reviewer_note || null,
      })
      await refreshAll(token); await openClaim(selectedClaim.claim_id)
      setNotice('Claim adjudication and payment calculation saved.')
    } catch (err) { setError(err instanceof Error ? err.message : 'Adjudication failed') }
    finally { setBusy(false) }
  }

  const processPayment = async () => {
    if (!selectedClaim) return
    setBusy(true); setError('')
    try {
      await simulateClaimPayment(token, selectedClaim.claim_id)
      await refreshAll(token); await openClaim(selectedClaim.claim_id)
      setNotice('Payment calculation and remittance advice recorded. No funds were transferred.')
    } catch (err) { setError(err instanceof Error ? err.message : 'Payment processing failed') }
    finally { setBusy(false) }
  }

  const initiateDispute = async (e) => {
    e.preventDefault()
    if (!selectedClaim) return
    setBusy(true); setError('')
    try {
      await initiateClaimDispute(token, selectedClaim.claim_id, disputeForm)
      await refreshAll(token); await openClaim(selectedClaim.claim_id)
      setNotice('Provider dispute initiation registered. Upload EOB/ERA to run Pre-IDR assessment.')
    } catch (err) { setError(err instanceof Error ? err.message : 'Dispute initiation failed') }
    finally { setBusy(false) }
  }

  const runAssessment = async (e) => {
    e.preventDefault()
    if (!selectedClaim || !documentFile) return
    setBusy(true); setError('')
    try {
      const linked = disputes.find((d) => d.id === selectedClaim.dispute_id)
      const res = await runPreIdrWorkflow(token, linked || { id: selectedClaim.dispute_id, claimId: selectedClaim.claim.claim_number, provider: selectedClaim.claim.provider_name }, selectedClaim.claim_id, documentFile)
      await refreshAll(token); await openClaim(selectedClaim.claim_id)
      setNotice(`Pre-IDR assessment ${res.workflow_id} finished with status ${res.status}. Ready for Handover to CRM.`)
    } catch (err) { setError(err instanceof Error ? err.message : 'Pre-IDR assessment failed') }
    finally { setBusy(false) }
  }

  const handOverToCrm = async (disputeId) => {
    if (!token || !disputeId) return
    setBusy(true); setError(''); setNotice('')
    try {
      await syncCrmCaseHandoff(token, disputeId)
      await refreshAll(token)
      setNotice(`Dispute ${disputeId} and complete Pre-IDR assessment package handed over to Payer CRM.`)
    } catch (err) { setError(err instanceof Error ? err.message : 'Handover to CRM failed') }
    finally { setBusy(false) }
  }

  const handedOverIds = useMemo(() => new Set(disputes.filter((d) => Boolean(d.handedOverToCrm)).map((d) => d.id)), [disputes])
  const completedPreIdrCount = disputes.filter((d) => d.workflowStatus === 'COMPLETED').length
  const readyForHandoverCount = disputes.filter((d) => d.workflowStatus === 'COMPLETED' && !handedOverIds.has(d.id)).length
  const previewDispute = useMemo(
    () => disputes.find((d) => d.id === focusedDisputeId) || disputes.find((d) => Boolean(d.workflowId)) || disputes[0] || null,
    [disputes, focusedDisputeId],
  )

  useEffect(() => {
    if (!token || !['Analysis', 'Validation', 'Handover'].includes(activePage) || !previewDispute?.workflowId) return
    if (workflowResult?.workflow_id === previewDispute.workflowId) return
    let active = true
    Promise.all([
      getWorkflowResult(token, previewDispute.workflowId).catch(() => null),
      getWorkflowHistory(token, previewDispute.workflowId).catch(() => ({ events: [] })),
    ]).then(([wf, hist]) => {
      if (!active) return
      if (wf) setWorkflowResult(wf)
      setWorkflowHistory(hist?.events || hist?.history || [])
    })
    return () => { active = false }
  }, [activePage, previewDispute?.workflowId, token, workflowResult?.workflow_id])

  if (!token) {
    return (
      <SplitLoginScreen
        defaultApp="preidr"
        oidcReady={oidcReady}
        autoConnecting={autoConnecting}
        externalError={error}
        onClearExternalError={() => setError('')}
        onCredentialSuccess={handleCredentialSuccess}
        standaloneApp={standalone ? 'preidr' : null}
      />
    )
  }

  return (
    <div className="lc-shell preidr-compact">
      <aside className="lc-sidebar">
        <div className="lc-brand"><span className="lc-mark">P</span><div><strong>Pre-IDR Engine</strong><small>Dispute Preparation</small></div></div>
        <nav aria-label="Pre-IDR navigation">
          {PREIDR_NAV.map((item) => (
            <button key={item.id} type="button" className={activePage === item.id && detailMode === 'none' ? 'active' : ''} onClick={() => { setActivePage(item.id); setDetailMode('none'); setClaimFilter('ALL'); setDisputeFilter('ALL'); setError(''); setNotice('') }}>
              {item.label}
            </button>
          ))}
        </nav>
        <div className="lc-sidebar-foot">Pre-IDR Engine Payer</div>
      </aside>

      <main className="lc-main">
        <header className="lc-topbar">
          <div>
            <nav aria-label="Breadcrumb" className="lc-breadcrumb">
              PRE-IDR ENGINE <span>/</span>{' '}
              <strong>
                {detailMode === 'claim'
                  ? `Claim ${selectedClaim?.claim?.claim_number || ''}`
                  : detailMode === 'dispute'
                    ? `Dispute ${selectedDispute?.id || ''}`
                    : (PREIDR_NAV.find((n) => n.id === activePage)?.label || activePage)}
              </strong>
            </nav>
            <h1>
              {detailMode === 'claim'
                ? `Claim Workflow · ${selectedClaim?.claim?.claim_number || ''}`
                : detailMode === 'dispute'
                  ? `Dispute Workflow · ${selectedDispute?.id || ''}`
                  : activePage === 'ClaimIntake' || activePage === 'DisputePreparation'
                    ? 'Claim Intake & Dispute Preparation'
                    : (PREIDR_NAV.find((n) => n.id === activePage)?.label || activePage)}
            </h1>
          </div>
          <div className="lc-top-actions">
            {hasPermission('claim:submit') ? <button type="button" className="lc-button primary" onClick={() => { setActivePage('ClaimIntake'); setShowSubmitModal(true) }}>Submit Claim</button> : null}
            <button type="button" className="lc-button secondary" onClick={() => refreshAll(token)} disabled={busy}>Refresh</button>
            <button type="button" className="lc-button secondary" onClick={disconnect}>Sign out</button>
          </div>
        </header>

        <section className="lc-content">
          {error ? <div className="lc-alert error" role="alert">{error}</div> : null}
          {notice ? <div className="lc-alert success" role="status">{notice}</div> : null}

          {detailMode === 'claim' && selectedClaim ? (
            <ClaimWorkflowDetail
              claimDetail={selectedClaim}
              linkedDispute={disputes.find((d) => d.id === selectedClaim.dispute_id || d.claimId === selectedClaim.claim?.claim_number) || null}
              workflowResult={workflowResult}
              busy={busy}
              hasPermission={hasPermission}
              adjudication={adjudication}
              setAdjudication={setAdjudication}
              disputeForm={disputeForm}
              setDisputeForm={setDisputeForm}
              documentFile={documentFile}
              setDocumentFile={setDocumentFile}
              onBackDashboard={() => { setDetailMode('none'); setActivePage('Dashboard') }}
              onBackClaims={() => { setDetailMode('none'); setActivePage('ClaimIntake') }}
              onAdjudicate={runAdjudication}
              onProcessPayment={processPayment}
              onProviderAgree={handleProviderAgree}
              onInitiateDispute={initiateDispute}
              onRunAssessment={runAssessment}
              onHandOverToCrm={handOverToCrm}
            />
          ) : null}

          {detailMode === 'dispute' && selectedDispute ? (
            <DisputeWorkflowDetail
              dispute={selectedDispute}
              workflowResult={workflowResult}
              workflowHistory={workflowHistory}
              busy={busy}
              hasPermission={hasPermission}
              onBackDashboard={() => { setDetailMode('none'); setActivePage('Dashboard') }}
              onBackDisputes={() => { setDetailMode('none'); setActivePage('DisputePreparation') }}
              onHandOverToCrm={handOverToCrm}
            />
          ) : null}

          {detailMode === 'none' && activePage === 'Dashboard' ? (
            <>
              <div className="lc-metrics preidr-metrics-6">
                {[
                  { label: 'Total Claims', value: dashboard?.claims ?? claims.length, onClick: () => { setClaimFilter('ALL'); setActivePage('ClaimIntake') } },
                  { label: 'Pending Claims', value: dashboard?.pending_claims ?? claims.filter((c) => !['CLOSED_AGREED', 'DISPUTED'].includes(c.status)).length, onClick: () => { setClaimFilter('PENDING'); setActivePage('ClaimIntake') } },
                  { label: 'Provider Disputes', value: dashboard?.disputes ?? disputes.length, onClick: () => { setDisputeFilter('ALL'); setActivePage('DisputePreparation') } },
                  { label: 'Under Pre-IDR Assessment', value: dashboard?.under_assessment ?? disputes.filter((d) => ['PENDING', 'RUNNING'].includes(d.workflowStatus)).length, onClick: () => { setDisputeFilter('IN_PROGRESS'); setActivePage('Analysis') } },
                  { label: 'Ready for Handover', value: dashboard?.ready_for_handover ?? readyForHandoverCount, onClick: () => { setDisputeFilter('READY'); setActivePage('Handover') } },
                  { label: 'Handed Over to CRM', value: dashboard?.handed_over_to_crm ?? handedOverIds.size, onClick: () => { setDisputeFilter('HANDED_OVER'); setActivePage('Handover') } },
                ].map((m) => (
                  <button key={m.label} type="button" className="lc-metric clickable" onClick={m.onClick}>
                    <span>{m.label}</span><strong>{busy && dashboard === null ? '…' : m.value}</strong><small>Open →</small>
                  </button>
                ))}
              </div>

              <article className="lc-panel">
                <div className="lc-panel-head">
                  <h2>Recent Claims</h2>
                  <button type="button" className="lc-button secondary" onClick={() => { setClaimFilter('ALL'); setActivePage('ClaimIntake') }}>View All</button>
                </div>
                {claims.length ? (
                  <div className="lc-table-wrap">
                    <table className="data-table">
                      <thead><tr><th>Claim ID</th><th>Provider</th><th>Member ID</th><th>Service Date</th><th>Billed Amount</th><th>Paid Amount</th><th>Claim Status</th><th>Action</th></tr></thead>
                      <tbody>
                        {claims.slice(0, 6).map((c) => {
                          const pay = payments.find((p) => p.claim_id === c.id)
                          const paidDisplay = c.paid_amount ?? pay?.amount ?? null
                          return (
                            <tr key={c.id} onClick={() => openClaim(c.id)}>
                              <td><strong>{c.claim_number}</strong></td>
                              <td>{c.provider_name}</td>
                              <td>{c.member_id}</td>
                              <td>{c.service_date}</td>
                              <td>${c.total_billed}</td>
                              <td>{paidDisplay !== null ? `$${paidDisplay}` : '—'}</td>
                              <td><Status value={c.status} /></td>
                              <td><button type="button" className="lc-button secondary" onClick={(e) => { e.stopPropagation(); openClaim(c.id) }}>View</button></td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="lc-muted" style={{ margin: 0 }}>{busy ? 'Loading claims…' : 'No claims submitted yet. Click Submit Claim to begin.'}</p>
                )}
              </article>

              <article className="lc-panel">
                <div className="lc-panel-head">
                  <h2>Recent Disputes</h2>
                  <button
                    type="button"
                    className="lc-button secondary"
                    onClick={() => {
                      setDisputeFilter('ALL')
                      setActivePage('DisputePreparation')
                    }}
                  >
                    View All
                  </button>
                </div>
                {disputes.length ? (
                  <div className="lc-table-wrap">
                    <table className="data-table">
                      <thead><tr><th>Dispute ID</th><th>Claim ID</th><th>Provider</th><th>Disputed Amount</th><th>Assessment Status</th><th>CRM Handover Status</th><th>Action</th></tr></thead>
                      <tbody>
                        {disputes.slice(0, 6).map((d) => {
                          const handed = handedOverIds.has(d.id)
                          return (
                            <tr key={d.id} onClick={() => openDispute(d)}>
                              <td><strong>{d.id}</strong></td>
                              <td>{d.claimId}</td>
                              <td>{d.provider}</td>
                              <td>${Number(d.amount || 0).toFixed(2)}</td>
                              <td><Status value={d.workflowStatus || 'PENDING'} /></td>
                              <td><Status value={handed ? 'HANDED_OVER' : 'NOT_SENT'} /></td>
                              <td><button type="button" className="lc-button secondary" onClick={(e) => { e.stopPropagation(); openDispute(d) }}>View</button></td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="lc-muted" style={{ margin: 0 }}>{busy ? 'Loading disputes…' : 'No provider disputes initiated yet.'}</p>
                )}
              </article>
            </>
          ) : null}

          {detailMode === 'none' && (activePage === 'ClaimIntake' || activePage === 'DisputePreparation') ? (() => {
            const activeClaim = claims.find((c) => c.id === focusedClaimId) || claims[0] || null
            const activePay = activeClaim ? payments.find((p) => p.claim_id === activeClaim.id) : null
            const activeDisp = activeClaim ? disputes.find((d) => d.claimId === activeClaim.claim_number || d.id === activeClaim.dispute_id) : disputes[0] || null
            const billedNum = Number(activeClaim?.total_billed || 0)
            const allowedNum = Number(activePay?.allowed_amount ?? activePay?.amount ?? 0)
            const paidNum = Number(activePay?.amount ?? 0)
            const diffNum = activeDisp?.amount ? Number(activeDisp.amount) : Math.max(0, billedNum - paidNum)
            const currentStep = activeDisp?.workflowStatus === 'COMPLETED' ? 5 : activeDisp ? 4 : activePay ? 3 : activeClaim ? 2 : 1
            return (
              <>
                <ol className="wf-stepper" aria-label="Pre-IDR workflow steps">
                  {PREIDR_STEPS.map((step) => (
                    <li key={step.id} className={`wf-step ${step.id < currentStep ? 'done' : step.id === currentStep ? 'active' : ''}`}>
                      <span className="wf-step-circle">{step.id < currentStep ? '✓' : step.id}</span>
                      <span className="wf-step-label">{step.label}</span>
                    </li>
                  ))}
                </ol>

                {activeClaim ? (
                  <div className="wf-three-grid">
                    <article className="wf-card">
                      <h3>Claim Details</h3>
                      <div className="wf-kv-list">
                        <div className="wf-kv-row"><span>Claim ID</span><strong>{activeClaim.claim_number}</strong></div>
                        <div className="wf-kv-row"><span>Provider</span><strong>{activeClaim.provider_name}</strong></div>
                        <div className="wf-kv-row"><span>Member ID</span><strong>{activeClaim.member_id}</strong></div>
                        <div className="wf-kv-row"><span>Service Date</span><strong>{activeClaim.service_date}</strong></div>
                        <div className="wf-kv-row"><span>Billed Amount</span><strong>${billedNum.toFixed(2)}</strong></div>
                      </div>
                      <button type="button" className="lc-button secondary" style={{ marginTop: 'auto' }} onClick={() => openClaim(activeClaim.id)}>
                        Open Claim Actions
                      </button>
                    </article>

                    <article className="wf-card">
                      <h3>Amount Analysis</h3>
                      <div className="wf-amount-tiles">
                        <div className="wf-amount-tile billed"><span>Billed Amount</span><strong>${billedNum.toFixed(2)}</strong></div>
                        <div className="wf-amount-tile allowed"><span>Allowed Amount</span><strong>{activePay ? `$${allowedNum.toFixed(2)}` : 'Pending'}</strong></div>
                        <div className="wf-amount-tile paid"><span>Paid Amount</span><strong>{activePay ? `$${paidNum.toFixed(2)}` : 'Pending'}</strong></div>
                      </div>
                      <div className="wf-amount-diff">
                        <span>Payment Difference (Disputed Amount)</span>
                        <strong>${diffNum.toFixed(2)}</strong>
                      </div>
                    </article>

                    <article className="wf-card">
                      <h3>Provider Dispute</h3>
                      <div className="wf-radio-stack">
                        <button type="button" className={`wf-radio-card ${providerDecision === 'agree' ? 'selected' : ''}`} onClick={() => setProviderDecision('agree')}>
                          <input type="radio" readOnly checked={providerDecision === 'agree'} aria-label="Provider Agrees with Payment" />
                          <div><strong>Provider Agrees with Payment</strong><small>Close the claim – No dispute.</small></div>
                        </button>
                        <button type="button" className={`wf-radio-card ${providerDecision === 'dispute' ? 'selected' : ''}`} onClick={() => setProviderDecision('dispute')}>
                          <input type="radio" readOnly checked={providerDecision === 'dispute'} aria-label="Provider Disputes the Payment" />
                          <div><strong>Provider Disputes the Payment</strong><small>Proceed to negotiation in CRM.</small></div>
                        </button>
                      </div>
                      <div style={{ display: 'flex', gap: '.6rem', marginTop: 'auto' }}>
                        <button type="button" className="lc-button secondary" onClick={() => setNotice(`Decision preference saved for ${activeClaim.claim_number}.`)}>Save</button>
                        {providerDecision === 'agree' && activeClaim.status === 'REMITTANCE_GENERATED' && !activeClaim.dispute_id && hasPermission('claim:dispute_initiate') ? (
                          <button
                            type="button"
                            className="lc-button login-turquoise-btn"
                            style={{ flex: 1 }}
                            disabled={busy}
                            onClick={async () => {
                              setBusy(true); setError('')
                              try {
                                await recordProviderAgreement(token, activeClaim.id, 'Provider agreed with payment.')
                                await refreshAll(token)
                                setNotice(`Claim ${activeClaim.claim_number} closed after provider agreement.`)
                              } catch (err) {
                                setError(err instanceof Error ? err.message : 'Unable to close claim.')
                              } finally {
                                setBusy(false)
                              }
                            }}
                          >
                            Close Claim (Agreed) →
                          </button>
                        ) : activeDisp && activeDisp.workflowStatus === 'COMPLETED' && hasPermission('workflow:execute') ? (
                          <button type="button" className="lc-button login-turquoise-btn" style={{ flex: 1 }} disabled={busy} onClick={() => handOverToCrm(activeDisp.id)}>
                            {handedOverIds.has(activeDisp.id) ? 'Re-sync Negotiation (CRM) →' : 'Send to Negotiation (CRM) →'}
                          </button>
                        ) : (
                          <button type="button" className="lc-button login-turquoise-btn" style={{ flex: 1 }} onClick={() => openClaim(activeClaim.id)}>
                            Prepare &amp; Assess →
                          </button>
                        )}
                      </div>
                    </article>
                  </div>
                ) : null}

                {activePage === 'DisputePreparation' ? (
                  <article className="lc-panel">
                    <div className="lc-panel-head">
                      <h2>Provider Disputes Queue</h2>
                      <div className="lc-filters">
                        {[
                          ['ALL', 'All'],
                          ['PENDING', 'Pending'],
                          ['IN_PROGRESS', 'In Progress'],
                          ['READY', 'Ready for Handover'],
                          ['HANDED_OVER', 'Handed Over'],
                        ].map(([id, label]) => (
                          <button
                            key={id}
                            type="button"
                            className={`lc-subtab ${disputeFilter === id ? 'active' : ''}`}
                            onClick={() => setDisputeFilter(id)}
                          >
                            {label}
                          </button>
                        ))}
                      </div>
                    </div>
                    {disputes.length ? (
                      <div className="lc-table-wrap">
                        <table className="data-table">
                          <thead><tr><th>Dispute ID</th><th>Claim ID</th><th>Provider</th><th>Disputed Amount</th><th>Assessment Status</th><th>CRM Handover Status</th><th>Action</th></tr></thead>
                          <tbody>
                            {disputes
                              .filter((d) => {
                                const handed = handedOverIds.has(d.id)
                                const st = d.workflowStatus || 'PENDING'
                                if (disputeFilter === 'PENDING') return st === 'PENDING'
                                if (disputeFilter === 'IN_PROGRESS') return st === 'RUNNING' || st === 'PARTIAL'
                                if (disputeFilter === 'READY') return st === 'COMPLETED' && !handed
                                if (disputeFilter === 'HANDED_OVER') return handed
                                return true
                              })
                              .map((d) => {
                                const handed = handedOverIds.has(d.id)
                                return (
                                  <tr key={d.id} onClick={() => openDispute(d)}>
                                    <td><strong>{d.id}</strong></td>
                                    <td>{d.claimId}</td>
                                    <td>{d.provider}</td>
                                    <td>${Number(d.amount || 0).toFixed(2)}</td>
                                    <td><Status value={d.workflowStatus || 'PENDING'} /></td>
                                    <td><Status value={handed ? 'HANDED_OVER' : 'NOT_SENT'} /></td>
                                    <td><button type="button" className="lc-button secondary" onClick={(e) => { e.stopPropagation(); openDispute(d) }}>View</button></td>
                                  </tr>
                                )
                              })}
                          </tbody>
                        </table>
                      </div>
                    ) : (
                      <p className="lc-muted" style={{ margin: 0 }}>No provider disputes initiated yet.</p>
                    )}
                  </article>
                ) : null}

                <article className="lc-panel">
                  <div className="lc-panel-head">
                    <h2>Claims &amp; Dispute Preparation Queue {claimFilter === 'PENDING' ? '· Pending Only' : ''}</h2>
                    <div className="lc-actions">
                      {claimFilter !== 'ALL' ? <button type="button" className="lc-button secondary" onClick={() => setClaimFilter('ALL')}>Show All</button> : null}
                      <input placeholder="Search Claim ID or Provider" value={query} onChange={(e) => setQuery(e.target.value)} style={{ maxWidth: '280px' }} />
                    </div>
                  </div>
                  <table className="data-table">
                    <thead><tr><th>Claim ID</th><th>Provider</th><th>Service Date</th><th>Billed</th><th>Paid</th><th>Variance</th><th>Status</th><th>Action</th></tr></thead>
                    <tbody>
                      {claims
                        .filter((c) => claimFilter !== 'PENDING' || !['CLOSED_AGREED', 'DISPUTED'].includes(c.status))
                        .filter((c) => `${c.claim_number} ${c.provider_name}`.toLowerCase().includes(query.toLowerCase()))
                        .map((c) => {
                        const pay = payments.find((p) => p.claim_id === c.id)
                        const variance = pay ? Math.max(0, Number(c.total_billed) - Number(pay.amount)).toFixed(2) : null
                        return (
                          <tr key={c.id} onClick={() => { setFocusedClaimId(c.id); openClaim(c.id) }}>
                            <td><strong>{c.claim_number}</strong></td><td>{c.provider_name}</td><td>{c.service_date}</td>
                            <td>${c.total_billed}</td><td>{pay ? `$${pay.amount}` : '—'}</td><td>{variance !== null ? `$${variance}` : '—'}</td>
                            <td><Status value={c.status} /></td>
                            <td><button type="button" className="lc-button secondary" onClick={(e) => { e.stopPropagation(); setFocusedClaimId(c.id); openClaim(c.id) }}>View</button></td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </article>
              </>
            )
          })() : null}

          {detailMode === 'none' && activePage === 'Analysis' ? (
            <>
              <article className="lc-panel">
                <h2>AI Analysis, QPA &amp; Payment Intelligence</h2>
                <div className="lc-subtabs">
                  {[['all', 'All Assessments'], ['financial', 'QPA, Payment & Exposure'], ['evidence', 'Document & Similarity Analysis']].map(([id, label]) => (
                    <button key={id} type="button" className={`lc-subtab ${assessmentTab === id ? 'active' : ''}`} onClick={() => setAssessmentTab(id)}>{label}</button>
                  ))}
                </div>
                <table className="data-table">
                  <thead><tr><th>Dispute ID</th><th>Claim ID</th><th>Provider</th><th>Completion</th><th>Status</th><th>Action</th></tr></thead>
                  <tbody>
                    {disputes.map((d) => {
                      const ag = d.agentStatus || {}
                      const count = OFFICIAL_PY_AGENTS.filter((a) => ag[a.id] === 'COMPLETED').length
                      return (
                        <tr key={d.id} className={previewDispute?.id === d.id ? 'selected' : ''} onClick={() => openDispute(d)}>
                          <td><strong>{d.id}</strong></td><td>{d.claimId}</td><td>{d.provider}</td>
                          <td>{count} / {OFFICIAL_PY_AGENTS.length} dimensions</td>
                          <td><Status value={d.workflowStatus || 'PENDING'} /></td>
                          <td><button type="button" className="lc-button secondary" onClick={(e) => { e.stopPropagation(); openDispute(d) }}>View Results</button></td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </article>

              {previewDispute ? (
                <div className="wf-three-grid" style={{ marginTop: '1rem' }}>
                  <article className="wf-card">
                    <h3>Document &amp; Reconciliation</h3>
                    <div className="wf-kv-list">
                      <div className="wf-kv-row"><span>Dispute Intake (PY-01)</span><Status value={previewDispute.agentStatus?.['PY-01'] || 'PENDING'} /></div>
                      <div className="wf-kv-row"><span>Document Intelligence (PY-02)</span><Status value={previewDispute.agentStatus?.['PY-02'] || 'PENDING'} /></div>
                      <div className="wf-kv-row"><span>Claim Reconciliation (PY-03)</span><Status value={previewDispute.agentStatus?.['PY-03'] || 'PENDING'} /></div>
                      <div className="wf-kv-row"><span>Data Validation (PY-04)</span><Status value={previewDispute.agentStatus?.['PY-04'] || 'PENDING'} /></div>
                    </div>
                  </article>
                  <article className="wf-card">
                    <h3>QPA &amp; Payment Validation</h3>
                    <div className="wf-kv-list">
                      <div className="wf-kv-row"><span>QPA Validation (PY-05)</span><strong>{workflowResult?.data?.qpa_validation_result?.status || previewDispute.agentStatus?.['PY-05'] || 'PENDING'}</strong></div>
                      <div className="wf-kv-row"><span>Payment Validation (PY-06)</span><strong>{workflowResult?.data?.payment_validation_result?.status || previewDispute.agentStatus?.['PY-06'] || 'PENDING'}</strong></div>
                      <div className="wf-kv-row"><span>Financial Exposure (PY-12)</span><strong>{workflowResult?.data?.financial_exposure_result?.exposure_level || previewDispute.agentStatus?.['PY-12'] || 'PENDING'}</strong></div>
                      <div className="wf-kv-row"><span>Batching (PY-11)</span><Status value={previewDispute.agentStatus?.['PY-11'] || 'PENDING'} /></div>
                    </div>
                  </article>
                  <article className="wf-card">
                    <h3>Triage, Strategy &amp; Readiness</h3>
                    <div className="wf-kv-list">
                      <div className="wf-kv-row"><span>Dispute Triage (PY-13)</span><strong>{workflowResult?.data?.dispute_triage_result?.priority || previewDispute.agentStatus?.['PY-13'] || 'PENDING'}</strong></div>
                      <div className="wf-kv-row"><span>Similar Disputes (PY-14)</span><Status value={previewDispute.agentStatus?.['PY-14'] || 'PENDING'} /></div>
                      <div className="wf-kv-row"><span>Negotiation Strategy (PY-15)</span><strong>{workflowResult?.data?.negotiation_strategy_result?.strategy || previewDispute.agentStatus?.['PY-15'] || 'PENDING'}</strong></div>
                      <div className="wf-kv-row"><span>IDR Readiness (PY-16)</span><Status value={previewDispute.agentStatus?.['PY-16'] || 'PENDING'} /></div>
                    </div>
                  </article>
                </div>
              ) : null}
            </>
          ) : null}

          {detailMode === 'none' && activePage === 'Validation' ? (
            <>
              <article className="lc-panel">
                <h2>Eligibility, Compliance &amp; Evidence Validation</h2>
                <table className="data-table">
                  <thead><tr><th>Dispute ID</th><th>Claim ID</th><th>Provider</th><th>Deadline</th><th>Eligibility &amp; Compliance</th><th>Evidence Readiness</th><th>Action</th></tr></thead>
                  <tbody>
                    {disputes.map((d) => {
                      const ag = d.agentStatus || {}
                      const due = formatDeadlineSummary(d.deadline)
                      return (
                        <tr key={d.id} className={previewDispute?.id === d.id ? 'selected' : ''} onClick={() => openDispute(d)}>
                          <td><strong>{d.id}</strong></td><td>{d.claimId}</td><td>{d.provider}</td><td>{due.text}</td>
                          <td><Status value={ag['PY-07'] || 'PENDING'} /></td>
                          <td><Status value={ag['PY-09'] || 'PENDING'} /></td>
                          <td><button type="button" className="lc-button secondary" onClick={(e) => { e.stopPropagation(); openDispute(d) }}>Inspect</button></td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </article>

              {previewDispute ? (
                <div className="wf-three-grid" style={{ marginTop: '1rem' }}>
                  <article className="wf-card">
                    <h3>Eligibility &amp; Pathway (PY-07)</h3>
                    <div className="wf-kv-list">
                      <div className="wf-kv-row"><span>Status</span><strong>{workflowResult?.data?.eligibility_pathway_result?.status || previewDispute.agentStatus?.['PY-07'] || 'PENDING'}</strong></div>
                      <div className="wf-kv-row"><span>Pathway</span><strong>{workflowResult?.data?.eligibility_pathway_result?.pathway || '—'}</strong></div>
                    </div>
                  </article>
                  <article className="wf-card">
                    <h3>Deadlines &amp; Communication</h3>
                    <div className="wf-kv-list">
                      <div className="wf-kv-row"><span>Deadline Compliance (PY-08)</span><strong>{workflowResult?.data?.deadline_compliance_result?.status || previewDispute.agentStatus?.['PY-08'] || 'PENDING'}</strong></div>
                      <div className="wf-kv-row"><span>Communication Quality (PY-10)</span><Status value={previewDispute.agentStatus?.['PY-10'] || 'PENDING'} /></div>
                      <div className="wf-kv-row"><span>Target Deadline</span><strong>{previewDispute.deadline || '—'}</strong></div>
                    </div>
                  </article>
                  <article className="wf-card">
                    <h3>Evidence Readiness (PY-09)</h3>
                    <div className="wf-kv-list">
                      <div className="wf-kv-row"><span>Readiness</span><strong>{workflowResult?.data?.evidence_readiness_result?.readiness_status || previewDispute.agentStatus?.['PY-09'] || 'PENDING'}</strong></div>
                      <div className="wf-kv-row"><span>Missing Evidence</span><strong>{(workflowResult?.data?.evidence_readiness_result?.missing_evidence || []).join(', ') || 'None'}</strong></div>
                    </div>
                  </article>
                </div>
              ) : null}
            </>
          ) : null}

          {detailMode === 'none' && activePage === 'Handover' ? (
            <>
              <article className="lc-panel">
                <div className="lc-panel-head">
                  <h2>Assessment Summary &amp; Handover to Payer CRM {disputeFilter !== 'ALL' ? `· ${disputeFilter}` : ''}</h2>
                  {disputeFilter !== 'ALL' ? <button type="button" className="lc-button secondary" onClick={() => setDisputeFilter('ALL')}>Show All</button> : null}
                </div>
                <p className="lc-muted">When Pre-IDR assessment is completed, review the full assessment package below and click <strong>Hand Over to CRM</strong> to transfer it to Payer CRM.</p>
                <table className="data-table">
                  <thead><tr><th>Dispute ID</th><th>Claim ID</th><th>Provider</th><th>Deadline</th><th>Assessment</th><th>CRM Handover</th><th>Action</th></tr></thead>
                  <tbody>
                    {disputes
                      .filter((d) => {
                        const handed = handedOverIds.has(d.id)
                        if (disputeFilter === 'READY') return d.workflowStatus === 'COMPLETED' && !handed
                        if (disputeFilter === 'HANDED_OVER') return handed
                        if (disputeFilter === 'IN_PROGRESS') return ['PENDING', 'RUNNING'].includes(d.workflowStatus)
                        return true
                      })
                      .map((d) => {
                      const handed = handedOverIds.has(d.id)
                      const due = formatDeadlineSummary(d.deadline)
                      return (
                        <tr key={d.id} className={previewDispute?.id === d.id ? 'selected' : ''} onClick={() => loadDisputeBundle(d)}>
                          <td><strong>{d.id}</strong></td><td>{d.claimId}</td><td>{d.provider}</td><td>{due.text}</td>
                          <td><Status value={d.workflowStatus || 'PENDING'} /></td>
                          <td><Status value={handed ? 'HANDED_OVER' : 'NOT_SENT'} /></td>
                          <td>
                            {d.workflowStatus === 'COMPLETED' && hasPermission('workflow:execute') ? (
                              <button type="button" className="lc-button primary" disabled={busy} onClick={(e) => { e.stopPropagation(); handOverToCrm(d.id) }}>
                                {handed ? 'Synchronize Handover' : 'Hand Over to CRM'}
                              </button>
                            ) : <span className="lc-muted">Complete assessment first</span>}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </article>

              {previewDispute ? (
                <div className="wf-three-grid" style={{ marginTop: '1rem' }}>
                  <article className="wf-card">
                    <h3>Identifiers &amp; Financials</h3>
                    <div className="wf-kv-list">
                      <div className="wf-kv-row"><span>Dispute ID</span><strong>{previewDispute.id}</strong></div>
                      <div className="wf-kv-row"><span>Claim ID</span><strong>{previewDispute.claimId}</strong></div>
                      <div className="wf-kv-row"><span>Workflow ID</span><strong>{previewDispute.workflowId || '—'}</strong></div>
                      <div className="wf-kv-row"><span>Provider</span><strong>{previewDispute.provider}</strong></div>
                      <div className="wf-kv-row"><span>Member ID</span><strong>{previewDispute.member || '—'}</strong></div>
                      <div className="wf-kv-row"><span>Billed / Allowed / Paid</span><strong>${previewDispute.billedAmount || '0.00'} / ${previewDispute.allowedAmount || '0.00'} / ${previewDispute.paidAmount || '0.00'}</strong></div>
                      <div className="wf-kv-row highlight"><span>Disputed Amount</span><strong>${previewDispute.amount || '0.00'}</strong></div>
                    </div>
                  </article>

                  <article className="wf-card">
                    <h3>Validation &amp; Evidence Package</h3>
                    <div className="wf-kv-list">
                      <div className="wf-kv-row"><span>QPA Validation</span><strong>{workflowResult?.data?.qpa_validation_result?.status || previewDispute.agentStatus?.['PY-05'] || '—'}</strong></div>
                      <div className="wf-kv-row"><span>Payment Validation</span><strong>{workflowResult?.data?.payment_validation_result?.status || previewDispute.agentStatus?.['PY-06'] || '—'}</strong></div>
                      <div className="wf-kv-row"><span>Eligibility Pathway</span><strong>{workflowResult?.data?.eligibility_pathway_result?.status || previewDispute.agentStatus?.['PY-07'] || '—'}</strong></div>
                      <div className="wf-kv-row"><span>Deadline Compliance</span><strong>{workflowResult?.data?.deadline_compliance_result?.status || previewDispute.agentStatus?.['PY-08'] || '—'}</strong></div>
                      <div className="wf-kv-row"><span>Evidence Readiness</span><strong>{workflowResult?.data?.evidence_readiness_result?.readiness_status || previewDispute.agentStatus?.['PY-09'] || '—'}</strong></div>
                      <div className="wf-kv-row"><span>Documents</span><strong>{(workflowResult?.data?.evidence_readiness_result?.available_evidence || []).map((ev) => ev.filename || ev.document_type).join(', ') || 'Uploaded EOB'}</strong></div>
                    </div>
                  </article>

                  <article className="wf-card">
                    <h3>Audit History &amp; Confirmation</h3>
                    <div className="wf-kv-list">
                      {workflowHistory.slice(0, 4).map((ev, idx) => (
                        <div className="wf-kv-row" key={ev.id || idx}>
                          <span>{ev.event_type || ev.agent_id || 'Event'}</span>
                          <strong>{formatShortTimestamp(ev.created_at || ev.timestamp)}</strong>
                        </div>
                      ))}
                      {!workflowHistory.length ? <p className="lc-muted" style={{ margin: 0 }}>Select a completed Pre-IDR dispute to review audit events.</p> : null}
                    </div>
                    {previewDispute.workflowStatus === 'COMPLETED' && hasPermission('workflow:execute') ? (
                      <button type="button" className="lc-button login-turquoise-btn" style={{ marginTop: 'auto' }} disabled={busy} onClick={() => handOverToCrm(previewDispute.id)}>
                        {handedOverIds.has(previewDispute.id) ? 'Confirm & Re-sync Handover →' : 'Confirm & Hand Over to CRM →'}
                      </button>
                    ) : null}
                  </article>
                </div>
              ) : null}
            </>
          ) : null}

          {detailMode === 'none' && activePage === 'Reports' ? (
            <article className="lc-panel">
              <h2>Pre-IDR Engine Reports</h2>
              <div className="lc-metrics preidr-metrics-4" style={{ marginBottom: '0.9rem' }}>
                <div className="lc-metric"><span>Claims Validated</span><strong>{claims.length}</strong></div>
                <div className="lc-metric"><span>Payments Processed</span><strong>{payments.length}</strong></div>
                <div className="lc-metric"><span>Pre-IDR Completed</span><strong>{completedPreIdrCount}</strong></div>
                <div className="lc-metric"><span>Handed Over to CRM</span><strong>{handedOverIds.size}</strong></div>
              </div>
              <table className="data-table">
                <thead><tr><th>Dispute ID</th><th>Claim ID</th><th>Provider</th><th>Amount</th><th>Assessment</th><th>Handover</th></tr></thead>
                <tbody>
                  {disputes.map((d) => (
                    <tr key={d.id}>
                      <td><strong>{d.id}</strong></td><td>{d.claimId}</td><td>{d.provider}</td>
                      <td>${Number(d.amount || 0).toFixed(2)}</td>
                      <td><Status value={d.workflowStatus || 'PENDING'} /></td>
                      <td><Status value={handedOverIds.has(d.id) ? 'HANDED_OVER' : 'NOT_SENT'} /></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </article>
          ) : null}
        </section>
      </main>

      <Modal open={showSubmitModal} title="Submit New Claim" subtitle="Provider claim intake validation." onClose={() => setShowSubmitModal(false)}>
        <form className="lc-form-grid" onSubmit={submitNewClaim}>
          <label>Claim number<input required maxLength="64" value={intake.claim_number} onChange={(e) => setIntake({ ...intake, claim_number: e.target.value })} /></label>
          <label>Provider<input required value={intake.provider_name} onChange={(e) => setIntake({ ...intake, provider_name: e.target.value })} /></label>
          <label>Provider NPI<input required pattern="\d{10}" maxLength="10" value={intake.provider_npi} onChange={(e) => setIntake({ ...intake, provider_npi: e.target.value })} /></label>
          <label>Member ID<input required value={intake.member_id} onChange={(e) => setIntake({ ...intake, member_id: e.target.value })} /></label>
          <label>Service date<input required type="date" value={intake.service_date} onChange={(e) => setIntake({ ...intake, service_date: e.target.value })} /></label>
          <label>Claim type<select value={intake.claim_type} onChange={(e) => setIntake({ ...intake, claim_type: e.target.value })}><option>PROFESSIONAL</option><option>INSTITUTIONAL</option><option>OTHER</option></select></label>
          <label>Procedure code<input required value={intake.procedure_code} onChange={(e) => setIntake({ ...intake, procedure_code: e.target.value })} /></label>
          <label>Diagnosis code<input value={intake.diagnosis_code} onChange={(e) => setIntake({ ...intake, diagnosis_code: e.target.value })} /></label>
          <label>Billed amount<input required type="number" min="0" step="0.01" value={intake.billed_amount} onChange={(e) => setIntake({ ...intake, billed_amount: e.target.value })} /></label>
          <button className="lc-button primary" disabled={busy}>Submit and validate</button>
        </form>
      </Modal>
    </div>
  )
}
