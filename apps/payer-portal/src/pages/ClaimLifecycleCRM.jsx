import { useEffect, useMemo, useState } from 'react'
import NegotiationWorkspace from '../components/NegotiationWorkspace'
import SplitLoginScreen from '../components/SplitLoginScreen'
import {
  adjudicateClaim,
  authorizeCaseIdr,
  closeCrmCase,
  failCaseNegotiation,
  fulfillCaseSettlement,
  processCrmCasePayment,
  getClaim,
  getClaimDashboard,
  getClaimPayments,
  getClaimRemittances,
  getClaims,
  getCrmCaseDetail,
  getCrmCases,
  getCrmDisputes,
  getCrmNotifications,
  getCurrentActorContext,
  acknowledgeCrmNotification,
  evaluateCrmDeadlines,
  getLlmConfigurationStatus,
  getWorkflowResult,
  getWorkflowReview,
  initiateClaimDispute,
  openCaseNegotiation,
  recordCaseIdrOutcome,
  recordCaseSettlement,
  recordNegotiationCommunication,
  recordNegotiationOffer,
  selectCaseIdrEntity,
  setCrmSessionActive,
  runPreIdrWorkflow,
  simulateClaimPayment,
  submitCaseIdr,
  submitCaseIdrEob,
  submitWorkflowReview,
  submitClaim,
  syncCrmCaseHandoff,
} from '../services/crmApi'
import { getOidcManager, handleOidcRedirect } from '../services/oidcClient'
import {
  NAV_ITEMS,
  PAGE_META,
  buildEndToEndStages,
  buildRecentActivities,
  buildUnifiedLifecycle,
  buildWorkQueueItems,
  deriveClaimGuidance,
  formatShortTimestamp,
} from '../utils/workflowGuidance'

const CLAIM_WORKSPACE_TABS = [
  { id: 'overview', label: 'Overview' },
  { id: 'intake', label: 'Intake' },
  { id: 'processing', label: 'Payer Processing' },
  { id: 'documents', label: 'Documents' },
  { id: 'history', label: 'History' },
]

const PRE_IDR_DIMENSIONS = [
  { id: 'PY-07', label: 'Eligibility Review' },
  { id: 'PY-08', label: 'Deadline Compliance' },
  { id: 'PY-09', label: 'Evidence Readiness' },
  { id: 'PY-10', label: 'Communication Review' },
  { id: 'PY-11', label: 'Case Grouping' },
  { id: 'PY-12', label: 'Financial Exposure' },
  { id: 'PY-13', label: 'Dispute Priority' },
  { id: 'PY-14', label: 'Comparable Disputes' },
]

function daysUntil(value) {
  if (!value) return null
  const deadline = new Date(value)
  if (Number.isNaN(deadline.getTime())) return null
  return Math.ceil((deadline.getTime() - Date.now()) / 86400000)
}

function deadlineSummary(value, label) {
  const remaining = daysUntil(value)
  if (remaining === null) return `${label} not set`
  const due = formatShortTimestamp(value)
  return remaining >= 0
    ? `Due ${due} · ${remaining} days remaining`
    : `Due ${due} · ${Math.abs(remaining)} days overdue`
}

function errorMessage(error) {
  return error instanceof Error ? error.message : 'The request could not be completed.'
}

function UnifiedLifecycleStepper({ steps, ariaLabel = 'Unified claim to resolution lifecycle' }) {
  return (
    <div className="lc-tracker" aria-label={ariaLabel}>
      {steps.map((step, index) => (
        <div key={step.key} className={`lc-step ${step.state}`}>
          <span>{step.state === 'done' ? '✓' : step.state === 'skipped' ? '—' : step.state === 'blocked' ? '!' : index + 1}</span>
          <small>{step.label}</small>
        </div>
      ))}
    </div>
  )
}

function EndToEndWorkflowBar({ claimObj, disputeObj, caseObj, workflowResult, review, onSelectStage }) {
  const stages = buildEndToEndStages(claimObj, disputeObj, caseObj, workflowResult, review)
  const currentStage = stages.find((s) => s.state === 'in_progress') || stages.find((s) => s.state === 'pending') || stages[stages.length - 1]
  const completedCount = stages.filter((s) => s.state === 'completed' || s.state === 'skipped').length
  const pct = Math.round((completedCount / stages.length) * 100)
  return (
    <section className="lc-subcard" aria-label="End-to-end dispute workflow">
      <div className="lc-panel-head" style={{ marginBottom: '0.4rem' }}>
        <div>
          <strong>End-to-End Dispute Workflow</strong>
          <p className="lc-muted" style={{ margin: 0 }}>
            Current Stage: <strong>{currentStage?.label}</strong> · Responsible: {currentStage?.responsible}
          </p>
        </div>
        {currentStage?.dueDate ? <Status value={`Due ${currentStage.dueDate}`} /> : null}
      </div>
      <div className="lc-tracker" style={{ margin: '0.4rem 0 0.75rem' }}>
        {stages.map((st, idx) => {
          const cssState = st.state === 'completed' ? 'done' : st.state === 'in_progress' ? 'current' : st.state
          return (
            <button
              key={st.key}
              type="button"
              className={`lc-step ${cssState}`}
              style={{ background: 'transparent', border: 0, cursor: onSelectStage ? 'pointer' : 'default', padding: '0.2rem' }}
              title={`${st.label} (${st.state}) · ${st.responsible} · ${st.result}`}
              onClick={() => onSelectStage?.(st.targetPage)}
            >
              <span>{st.state === 'completed' ? '✓' : st.state === 'skipped' ? '—' : idx + 1}</span>
              <small><strong>{st.label}</strong></small>
              <small style={{ fontSize: '0.72rem', color: 'var(--muted)' }}>{st.result}</small>
            </button>
          )
        })}
      </div>
      <div className="lc-three-col">
        <div className="lc-next-cell">
          <small>Key Information</small>
          <p><strong>{disputeObj?.provider || claimObj?.provider_name || '—'}</strong><br />Claim: {disputeObj?.claimId || claimObj?.claim_number || '—'} · Amount: {caseObj?.amount || disputeObj?.amount ? `$${caseObj?.amount ?? disputeObj?.amount}` : '—'}</p>
        </div>
        <div className="lc-next-cell">
          <small>Workflow Progress</small>
          <p style={{ marginBottom: '0.35rem' }}><strong>{completedCount} of {stages.length} stages completed ({pct}%)</strong></p>
          <div className="lc-progress-bar"><div className="lc-progress-fill" style={{ width: `${pct}%` }} /></div>
        </div>
        <div className="lc-next-cell">
          <small>Next Action</small>
          <p>{currentStage?.nextAction || 'Monitor case'}{currentStage?.dueDate ? ` · Due ${currentStage.dueDate}` : ''}</p>
        </div>
      </div>
    </section>
  )
}

function Status({ value }) {
  const tone = ['FAILED', 'REJECTED', 'EXPIRED', 'INVALID', 'REVOKED', 'OVERDUE'].includes(value) ? 'danger'
    : ['COMPLETED', 'VALIDATED', 'ADJUDICATED', 'REMITTANCE_GENERATED', 'CONFIGURED', 'APPROVED', 'PRODUCTION', 'CLOSED'].includes(value) ? 'success'
      : ['SIMULATED', 'PENDING_REVIEW', 'PENDING_APPROVAL', 'SYNTHETIC_DEMO', 'DRAFT', 'NOT_YET_EFFECTIVE', 'URGENT', 'HIGH'].includes(value) ? 'info' : 'neutral'
  return <span className={`lc-status ${tone}`}>{value || 'UNKNOWN'}</span>
}

function DataTable({ headers, rows, empty = 'No records found.', pageSize = 10 }) {
  const [page, setPage] = useState(1)
  const totalPages = Math.max(1, Math.ceil(rows.length / pageSize))
  const safePage = Math.min(page, totalPages)
  const start = (safePage - 1) * pageSize
  const pageRows = rows.slice(start, start + pageSize)

  return rows.length ? (
    <>
      <div className="lc-table-wrap"><table className="data-table"><thead><tr>{headers.map((header) => <th key={header}>{header}</th>)}</tr></thead><tbody>{pageRows}</tbody></table></div>
      {rows.length > pageSize ? (
        <div className="lc-pagination">
          <span className="lc-muted">Showing {start + 1}–{Math.min(start + pageSize, rows.length)} of {rows.length} (Page {safePage} of {totalPages})</span>
          <div className="lc-actions">
            <button type="button" className="lc-button secondary" disabled={safePage <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>Previous</button>
            <button type="button" className="lc-button secondary" disabled={safePage >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))}>Next</button>
          </div>
        </div>
      ) : null}
    </>
  ) : <p className="empty-message">{empty}</p>
}

function LoadingSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading CRM workspace" style={{ display: 'grid', gap: '1rem' }}>
      <div className="lc-skeleton-grid">
        {Array.from({ length: 6 }).map((_, idx) => <div key={idx} className="lc-skeleton metric" />)}
      </div>
      <div className="lc-skeleton panel" />
    </div>
  )
}

function Drawer({ open, title, subtitle, onClose, headerActions, children }) {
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
            <button type="button" className="lc-button secondary" onClick={onClose} aria-label={`Close ${title}`}>
              Close
            </button>
          </div>
        </div>
        <div className="lc-drawer-body">{children}</div>
      </aside>
    </div>
  )
}

function Modal({ open, title, subtitle, onClose, children }) {
  if (!open) return null
  return (
    <div className="lc-modal-backdrop" onClick={onClose}>
      <div className="lc-modal" role="dialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()}>
        <div className="lc-modal-head">
          <div>
            <h2>{title}</h2>
            {subtitle ? <p className="lc-muted" style={{ margin: '0.2rem 0 0' }}>{subtitle}</p> : null}
          </div>
          <button type="button" className="lc-button secondary" onClick={onClose} aria-label={`Close ${title}`}>
            Close
          </button>
        </div>
        <div className="lc-modal-body">{children}</div>
      </div>
    </div>
  )
}

export default function ClaimLifecycleCRM({ initialToken = '', onConsumeInitialToken, onNavigateApp, standalone = false } = {}) {
  const [token, setToken] = useState('')
  const [oidcReady, setOidcReady] = useState(false)
  const [autoConnecting, setAutoConnecting] = useState(true)
  const [loadingInitial, setLoadingInitial] = useState(false)
  const [activePage, setActivePage] = useState('Dashboard')
  const [actorProfile, setActorProfile] = useState(null)
  const [claims, setClaims] = useState([])
  const [payments, setPayments] = useState([])
  const [remittances, setRemittances] = useState([])
  const [disputes, setDisputes] = useState([])
  const [cases, setCases] = useState([])
  const [notifications, setNotifications] = useState([])
  const [caseDetail, setCaseDetail] = useState(null)
  const [dashboard, setDashboard] = useState(null)
  const [llmStatus, setLlmStatus] = useState(null)
  const [selectedId, setSelectedId] = useState('')
  const [selectedClaim, setSelectedClaim] = useState(null)
  const [selectedDispute, setSelectedDispute] = useState(null)
  const [workflowResult, setWorkflowResult] = useState(null)
  const [review, setReview] = useState(null)
  const [claimWorkspaceTab, setClaimWorkspaceTab] = useState('overview')
  const [claimsView, setClaimsView] = useState('PROCESSING')
  const [analysisFilter, setAnalysisFilter] = useState('ALL')
  const [workQueueFilter, setWorkQueueFilter] = useState('ALL')
  const [disputeFilter, setDisputeFilter] = useState('ALL')
  const [preIdrFilter, setPreIdrFilter] = useState('ALL')
  const [crmFilter, setCrmFilter] = useState('MY_QUEUE')
  const [negotiationFilter, setNegotiationFilter] = useState('ALL')
  const [idrFilter, setIdrFilter] = useState('ALL')
  const [disputeDetailTab, setDisputeDetailTab] = useState('overview')
  const [preIdrTab, setPreIdrTab] = useState('results')
  const [negotiationTab, setNegotiationTab] = useState('offers')
  const [idrTab, setIdrTab] = useState('overview')
  const [requestedOfferAction, setRequestedOfferAction] = useState('PAYER_COUNTEROFFER')
  const [showProfileMenu, setShowProfileMenu] = useState(false)
  const [showSubmitClaimModal, setShowSubmitClaimModal] = useState(false)
  const [screenQueries, setScreenQueries] = useState({})
  const [statusFilter, setStatusFilter] = useState('ALL')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [intake, setIntake] = useState({ claim_number: '', provider_name: '', provider_npi: '', member_id: '', service_date: '', claim_type: 'PROFESSIONAL', procedure_code: '', diagnosis_code: '', billed_amount: '' })
  const [adjudication, setAdjudication] = useState({ allowed_amount: '', member_responsibility: '', covered: true, denial_code: '', reviewer_note: '' })
  const [disputeForm, setDisputeForm] = useState(() => ({ provider_formally_initiates: false, reason: '', amount_in_dispute: '', received_date: new Date().toISOString().slice(0, 10), deadline: '', assigned_reviewer: '' }))
  const [documentFile, setDocumentFile] = useState(null)
  const [reviewReason, setReviewReason] = useState('Reviewed claim and workflow evidence.')

  const query = screenQueries[activePage] || ''
  const setQuery = (value) => setScreenQueries((prev) => ({ ...prev, [activePage]: value }))
  // Unknown profile state must never grant access to UI actions.
  const hasPermission = (perm) => Boolean(actorProfile?.permissions?.includes(perm))
  const clearWorkspace = () => {
    setCrmSessionActive(false)
    setToken(''); setActorProfile(null)
    setClaims([]); setPayments([]); setRemittances([]); setDisputes([]); setCases([]); setCaseDetail(null)
    setDashboard(null); setLlmStatus(null)
    setSelectedId(''); setSelectedClaim(null); setSelectedDispute(null); setWorkflowResult(null); setReview(null)
    setShowSubmitClaimModal(false); setActivePage('Dashboard'); setBusy(false); setNotice('')
  }

  const workQueue = useMemo(
    () => buildWorkQueueItems({ claims, payments, remittances, disputes, cases }),
    [claims, payments, remittances, disputes, cases],
  )
  const filteredWorkQueue = useMemo(() => {
    const q = (screenQueries.Dashboard || '').toLowerCase()
    return workQueue.filter((item) => {
      const matchesQuery = `${item.claimId} ${item.disputeId || ''} ${item.provider} ${item.currentStatus} ${item.pendingAction}`.toLowerCase().includes(q)
      if (!matchesQuery) return false
      if (workQueueFilter === 'ATTENTION') return !['COMPLETED', 'CLOSED'].includes(item.priority)
      if (workQueueFilter === 'URGENT') return ['OVERDUE', 'URGENT'].includes(item.priority)
      if (workQueueFilter === 'CLAIMS') return !item.disputeId
      if (workQueueFilter === 'DISPUTES') return Boolean(item.disputeId) && item.priority !== 'CLOSED'
      if (workQueueFilter === 'CLOSED') return ['COMPLETED', 'CLOSED'].includes(item.priority)
      return true
    })
  }, [workQueue, workQueueFilter, screenQueries.Dashboard])
  const recentActivities = useMemo(
    () => buildRecentActivities({ claims, payments, remittances, disputes, cases }),
    [claims, payments, remittances, disputes, cases],
  )

  const filteredClaims = useMemo(() => {
    const q = (screenQueries.Claims || '').toLowerCase()
    return claims.filter((claim) => {
      const matchesQuery = `${claim.claim_number} ${claim.provider_name} ${claim.member_id}`.toLowerCase().includes(q)
      if (!matchesQuery) return false
      if (statusFilter === 'PENDING') return claim.status !== 'REMITTANCE_GENERATED'
      return statusFilter === 'ALL' || claim.status === statusFilter
    })
  }, [claims, screenQueries.Claims, statusFilter])

  const refreshAll = async (accessToken) => {
    setCrmSessionActive(true)
    setLoadingInitial(true)
    try {
      const me = await getCurrentActorContext(accessToken)
      setActorProfile(me)
      if (!me?.permissions?.includes('app:crm')) {
        throw new Error('Access denied (403): your role is not authorized for Payer CRM.')
      }
      const [claimPage, paymentPage, remitPage, disputePage, casePage, summary, llm, notifPage] = await Promise.all([
        getClaims(accessToken), getClaimPayments(accessToken), getClaimRemittances(accessToken),
        getCrmDisputes(accessToken), getCrmCases(accessToken), getClaimDashboard(accessToken), getLlmConfigurationStatus(accessToken),
        getCrmNotifications(accessToken).catch(() => ({ notifications: [] })),
      ])
      setNotifications(notifPage?.notifications || [])
      const requestedPage = sessionStorage.getItem('payercrm.intendedPage')
      if (requestedPage && PAGE_META[requestedPage]) {
        const requiredPerm = ['Claims', 'Reports'].includes(requestedPage) ? 'claim:read' : 'workflow:read'
        if (me?.permissions?.includes(requiredPerm)) setActivePage(requestedPage)
        sessionStorage.removeItem('payercrm.intendedPage')
        if (new URLSearchParams(window.location.search).has('page') && !new URLSearchParams(window.location.search).has('state')) {
          window.history.replaceState({}, document.title, window.location.pathname)
        }
      }
      setClaims(claimPage.claims)
      setPayments(paymentPage.payments)
      setRemittances(remitPage.remittances)
      setDisputes(disputePage.disputes)
      setCases(casePage.cases || [])
      setDashboard(summary)
      setLlmStatus(llm)
      setSelectedId((current) => claimPage.claims.some((item) => item.id === current) ? current : (claimPage.claims[0]?.id ?? ''))
    } catch (loadError) {
      setCrmSessionActive(false)
      throw loadError
    } finally {
      setLoadingInitial(false)
    }
  }

  useEffect(() => {
    let active = true
    let lastAccessToken = ''
    let authGeneration = 0
    const expiredTokens = new Set()
    const urlPage = new URLSearchParams(window.location.search).get('page')
    if (urlPage && PAGE_META[urlPage]) {
      sessionStorage.setItem('payercrm.intendedPage', urlPage)
    }
    const managerRef = { current: null }
    const expireSession = () => {
      if (!active) return
      authGeneration += 1
      if (lastAccessToken) expiredTokens.add(lastAccessToken)
      lastAccessToken = ''
      clearWorkspace()
      if (managerRef.current) {
        managerRef.current.stopSilentRenew()
        managerRef.current.removeUser().catch(() => {})
      }
      setError('Your sign-in session has expired. Sign in again to continue.')
    }
    window.addEventListener('payercrm:unauthorized', expireSession)
    const acceptUser = async (user) => {
      if (!active || !user?.access_token || user.access_token === lastAccessToken || expiredTokens.has(user.access_token)) return
      lastAccessToken = user.access_token
      const attemptGeneration = ++authGeneration
      setError('')
      try {
        await refreshAll(user.access_token)
        if (!active || attemptGeneration !== authGeneration) {
          setCrmSessionActive(false)
          return
        }
        setToken(user.access_token)
      } catch (requestError) {
        if (active && attemptGeneration === authGeneration) {
          clearWorkspace()
          getOidcManager().then((manager) => manager?.removeUser()).catch(() => {})
          setError(errorMessage(requestError))
        }
      }
    }
    getOidcManager().then(async (oidcManager) => {
      if (!active) return
      managerRef.current = oidcManager
      setOidcReady(Boolean(oidcManager))
      if (oidcManager) {
        oidcManager.events.addUserLoaded(acceptUser)
        oidcManager.events.addAccessTokenExpired(expireSession)
        oidcManager.events.addSilentRenewError(expireSession)
        const callbackPending = new URLSearchParams(window.location.search).has('state')
        try {
          if (callbackPending) {
            await handleOidcRedirect(oidcManager).then(acceptUser)
            window.history.replaceState({}, document.title, window.location.pathname)
          } else {
            await oidcManager.getUser().then(acceptUser)
          }
        } catch (oidcError) {
          if (active) {
            const authError = new URLSearchParams(window.location.search).get('error')
            clearWorkspace()
            await oidcManager.removeUser().catch(() => {})
            setError(authError
              ? 'Sign-in failed. Check your credentials or contact your organization administrator.'
              : errorMessage(oidcError))
            if (callbackPending) window.history.replaceState({}, document.title, window.location.pathname)
          }
        } finally {
          if (active) setAutoConnecting(false)
        }
        return
      }

      if (active) setAutoConnecting(false)
    }).catch((configError) => {
      if (active) {
        setError(errorMessage(configError))
        setAutoConnecting(false)
      }
    })
    return () => {
      active = false
      window.removeEventListener('payercrm:unauthorized', expireSession)
      if (managerRef.current) {
        managerRef.current.events.removeAccessTokenExpired(expireSession)
        managerRef.current.events.removeSilentRenewError(expireSession)
      }
      if (managerRef.current) managerRef.current.events.removeUserLoaded(acceptUser)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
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
      .catch((requestError) => {
        if (active) setError(errorMessage(requestError))
      })
      .finally(() => {
        if (active) setAutoConnecting(false)
      })
    return () => { active = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialToken])

  const handleCredentialSuccess = async ({ app, token: newToken }) => {
    if (app === 'preidr' && onNavigateApp) {
      onNavigateApp('preidr', newToken)
      return
    }
    await refreshAll(newToken)
    setToken(newToken)
    setNotice('Signed in to your payer workspace.')
  }

  const disconnect = () => {
    sessionStorage.removeItem('payercrm.intendedPage')
    getOidcManager().then((manager) => {
      manager?.stopSilentRenew()
      return manager?.removeUser()
    }).catch(() => {})
    clearWorkspace(); setError('')
  }

  const refresh = async () => {
    if (!token) return
    setBusy(true); setError('')
    try { await refreshAll(token); setNotice('CRM data refreshed from PostgreSQL.') }
    catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const selectClaim = async (claimId, { resetTab = true } = {}) => {
    const isDifferentClaim = claimId !== selectedClaim?.claim_id
    setSelectedId(claimId); setSelectedDispute(null); setWorkflowResult(null); setReview(null)
    if (resetTab && isDifferentClaim) setClaimWorkspaceTab('overview')
    if (!token) return
    setBusy(true)
    try {
      const claimData = await getClaim(token, claimId)
      setSelectedClaim(claimData)
      if (claimData?.dispute_id) {
        const linkedDisp = disputes.find((item) => item.id === claimData.dispute_id)
        const wfId = linkedDisp?.workflowId
        const isHandedOver = Boolean(linkedDisp?.handedOverToCrm || cases.some((c) => c.disputeId === claimData.dispute_id))
        const [detailRes, wfRes, revRes] = await Promise.all([
          isHandedOver ? getCrmCaseDetail(token, claimData.dispute_id).catch(() => null) : Promise.resolve(null),
          wfId ? getWorkflowResult(token, wfId).catch(() => null) : Promise.resolve(null),
          wfId ? getWorkflowReview(token, wfId).catch(() => null) : Promise.resolve(null),
        ])
        if (detailRes) setCaseDetail(detailRes)
        if (wfRes) setWorkflowResult(wfRes)
        if (revRes) setReview(revRes)
      }
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const selectDispute = async (dispute) => {
    setSelectedDispute(dispute); setSelectedClaim(null); setWorkflowResult(null); setReview(null)
    if (!token) return
    setBusy(true)
    try {
      const isHandedOver = Boolean(dispute.handedOverToCrm || cases.some((c) => c.disputeId === dispute.id))
      const [detailRes, wfRes, reviewRes] = await Promise.all([
        isHandedOver ? getCrmCaseDetail(token, dispute.id).catch(() => null) : Promise.resolve(null),
        dispute.workflowId ? getWorkflowResult(token, dispute.workflowId).catch(() => null) : Promise.resolve(null),
        dispute.workflowId ? getWorkflowReview(token, dispute.workflowId).catch(() => null) : Promise.resolve(null),
      ])
      if (detailRes) setCaseDetail(detailRes)
      if (wfRes) setWorkflowResult(wfRes)
      if (reviewRes) setReview(reviewRes)
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const selectCase = async (disputeId, switchToTab = false) => {
    if (!token || !disputeId) return
    setBusy(true); setError('')
    try {
      const detail = await getCrmCaseDetail(token, disputeId)
      setCaseDetail(detail)
      const linkedDisp = disputes.find((item) => item.id === disputeId)
      if (linkedDisp) {
        setSelectedDispute(linkedDisp)
        if (linkedDisp.workflowId) {
          const [wfRes, revRes] = await Promise.all([
            getWorkflowResult(token, linkedDisp.workflowId).catch(() => null),
            getWorkflowReview(token, linkedDisp.workflowId).catch(() => null),
          ])
          if (wfRes) setWorkflowResult(wfRes)
          if (revRes) setReview(revRes)
        }
      }
      if (switchToTab) setActivePage('Disputes')
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const openWorkQueueItem = async (item) => {
    setError(''); setNotice('')
    if (['Disputes', 'Pre-IDR', 'CRM', 'Negotiation', 'IDR'].includes(item.targetPage) && item.disputeId) {
      setActivePage(item.targetPage)
      if (item.disputeObj) await selectDispute(item.disputeObj)
      else await selectCase(item.disputeId, false)
      return
    }
    if (item.claimRecordId) {
      setStatusFilter('ALL')
      setActivePage('Claims')
      await selectClaim(item.claimRecordId)
    } else if (item.disputeObj) {
      setActivePage('Disputes')
      await selectDispute(item.disputeObj)
    }
  }

  const submitNewClaim = async (event) => {
    event.preventDefault()
    setBusy(true); setError(''); setNotice('')
    try {
      const result = await submitClaim(token, {
        claim_number: intake.claim_number, provider_name: intake.provider_name, provider_npi: intake.provider_npi,
        member_id: intake.member_id, service_date: intake.service_date, claim_type: intake.claim_type,
        lines: [{ line_id: '1', procedure_code: intake.procedure_code, units: '1', billed_amount: intake.billed_amount,
          diagnosis_codes: intake.diagnosis_code ? [intake.diagnosis_code] : [] }],
      })
      await refreshAll(token); setSelectedId(result.claim_id); setActivePage('Claims'); setShowSubmitClaimModal(false)
      setNotice(`Claim ${intake.claim_number} submitted and validated.`)
      setIntake({ claim_number: '', provider_name: '', provider_npi: '', member_id: '', service_date: '', claim_type: 'PROFESSIONAL', procedure_code: '', diagnosis_code: '', billed_amount: '' })
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const runAdjudication = async (event) => {
    event.preventDefault()
    if (!selectedClaim) return
    setBusy(true); setError('')
    try {
      await adjudicateClaim(token, selectedClaim.claim_id, {
        decisions: [{ line_id: selectedClaim.claim.lines[0].line_id, covered: adjudication.covered,
          allowed_amount: adjudication.allowed_amount, member_responsibility: adjudication.member_responsibility,
          denial_code: adjudication.denial_code || null }],
        reviewer_note: adjudication.reviewer_note || null,
      })
      await refreshAll(token); await selectClaim(selectedClaim.claim_id, { resetTab: false })
      setNotice('Claim adjudication and payer payment calculation saved.')
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const simulatePayment = async () => {
    if (!selectedClaim) return
    setBusy(true); setError('')
    try {
      await simulateClaimPayment(token, selectedClaim.claim_id)
      await refreshAll(token); await selectClaim(selectedClaim.claim_id, { resetTab: false })
      setNotice('Payment calculation and remittance advice recorded. No funds were transferred.')
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const initiateDispute = async (event) => {
    event.preventDefault()
    if (!selectedClaim) return
    setBusy(true); setError('')
    try {
      await initiateClaimDispute(token, selectedClaim.claim_id, disputeForm)
      await refreshAll(token); await selectClaim(selectedClaim.claim_id, { resetTab: false })
      setNotice('Provider dispute initiation registered. The claim remains in its own lifecycle.')
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const startPreIdr = async (event) => {
    event.preventDefault()
    if (!selectedClaim?.dispute_id || !documentFile) return setError('Choose a supporting document to start Pre-IDR processing.')
    setBusy(true); setError('')
    try {
      const intakePayload = selectedClaim.claim
      const linkedDispute = disputes.find((item) => item.id === selectedClaim.dispute_id)
      const billedTotal = selectedClaim.claim_intake_result?.total_billed
        ?? selectedClaim.claim.lines.reduce((total, line) => total + Number(line.billed_amount), 0).toFixed(2)
      const allowedTotal = selectedClaim.adjudication_result?.total_allowed ?? '0.00'
      const paidTotal = selectedClaim.payment_result?.payment_amount ?? '0.00'
      const receivedDate = disputeForm.received_date || linkedDispute?.receivedDate || new Date().toISOString().slice(0, 10)
      const deadline = disputeForm.deadline || linkedDispute?.deadline || new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 10)
      const assignedReviewer = disputeForm.assigned_reviewer || linkedDispute?.assignedUser || actorProfile?.subject || 'Assigned Reviewer'
      const amountInDispute = disputeForm.amount_in_dispute || linkedDispute?.amount || Math.max(0.01, Number(billedTotal) - Number(paidTotal)).toFixed(2)
      const reasonText = disputeForm.reason || linkedDispute?.reason || 'Provider dispute submitted for Pre-IDR review.'

      const response = await runPreIdrWorkflow(token, {
        claimId: intakePayload.claim_number, provider: intakePayload.provider_name, member: intakePayload.member_id,
        serviceDate: intakePayload.service_date, receivedDate,
        deadline, assignedUser: assignedReviewer,
        amount: amountInDispute,
        billedAmount: billedTotal,
        allowedAmount: allowedTotal,
        paidAmount: paidTotal,
        adjustments: Math.max(0, Number(billedTotal) - Number(allowedTotal)).toFixed(2),
        memberResponsibility: selectedClaim.adjudication_result?.member_responsibility ?? '0.00',
        reason: reasonText, claimType: intakePayload.claim_type,
      }, selectedClaim.claim_id, documentFile)
      await refreshAll(token)
      await selectClaim(selectedClaim.claim_id, { resetTab: false })
      setNotice(`Pre-IDR workflow ${response.workflow_id} finished with status ${response.workflow_status}.`)
      setDocumentFile(null)
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const reviewAction = async (action) => {
    if (!selectedDispute?.workflowId) return
    setBusy(true); setError('')
    try {
      const result = await submitWorkflowReview(token, selectedDispute.workflowId, action, reviewReason)
      setReview(result)
      await refreshAll(token)
      if (caseDetail?.case?.disputeId === selectedDispute.id) {
        setCaseDetail(await getCrmCaseDetail(token, selectedDispute.id))
      }
      setNotice(`Reviewer action ${action} recorded.`)
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const runWorkspaceMutation = async (fn, successMessage) => {
    setBusy(true); setError('')
    try {
      const updated = await fn()
      setCaseDetail(updated)
      await refreshAll(token)
      if (successMessage) setNotice(successMessage)
      return true
    } catch (requestError) {
      setError(errorMessage(requestError))
      return false
    } finally { setBusy(false) }
  }

  const submitNegotiationOffer = (id, payload) => {
    const successMessage = payload.action_type === 'PAYER_COUNTEROFFER'
      ? 'Counteroffer saved in CRM for provider review (POC; no external delivery).'
      : payload.action_type === 'ACCEPT'
        ? 'Provider offer accepted.'
        : payload.action_type === 'REJECT'
          ? 'Provider offer denied; negotiation remains open.'
          : 'Negotiation offer action recorded.'
    return runWorkspaceMutation(
      () => recordNegotiationOffer(token, id, payload),
      successMessage,
    )
  }

  const handleWorkspaceReview = async (workflowId, action, reason) => {
    setBusy(true); setError('')
    try {
      const result = await submitWorkflowReview(token, workflowId, action, reason)
      setReview(result)
      if (caseDetail?.case?.disputeId) {
        setCaseDetail(await getCrmCaseDetail(token, caseDetail.case.disputeId))
      }
      await refreshAll(token)
      setNotice(`Reviewer action ${action} recorded.`)
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const switchPage = (item) => {
    setActivePage(item)
    setError('')
    setNotice('')
  }

  const pageMeta = PAGE_META[activePage] || { group: 'Workspace', description: '' }
  const attentionCount = workQueue.filter((item) => !['COMPLETED', 'CLOSED'].includes(item.priority)).length
  const openDisputesCount = disputes.filter((d) => !cases.some((c) => c.disputeId === d.id && c.handoffStatus === 'CLOSED')).length
  const upcomingDeadlinesCount = workQueue.filter((item) => item.dueSummary.days !== null && !['COMPLETED', 'CLOSED'].includes(item.priority)).length

  // Unified Claim Workspace contextual bindings
  const selectedLinkedDispute = selectedClaim?.dispute_id
    ? (disputes.find((item) => item.id === selectedClaim.dispute_id) || null)
    : null
  const selectedLinkedCase = selectedLinkedDispute
    ? (cases.find((item) => item.disputeId === selectedLinkedDispute.id) || (caseDetail?.case?.disputeId === selectedLinkedDispute.id ? caseDetail.case : null))
    : null
  const selectedLinkedPayment = selectedClaim
    ? (payments.find((p) => p.claim_id === selectedClaim.claim_id) || null)
    : null
  const selectedLinkedRemittance = selectedClaim
    ? (remittances.find((r) => r.claim_id === selectedClaim.claim_id) || null)
    : null
  const selectedClaimGuidance = selectedClaim
    ? deriveClaimGuidance(
      selectedClaim,
      selectedLinkedDispute,
      selectedLinkedCase,
      review?.workflow_id === selectedLinkedDispute?.workflowId ? review : null,
    )
    : null
  const selectedUnifiedSteps = selectedClaim
    ? buildUnifiedLifecycle(selectedClaim, selectedLinkedDispute, selectedLinkedCase)
    : []

  const selectedDisputeCase = selectedDispute
    ? (cases.find((item) => item.disputeId === selectedDispute.id) || null)
    : null
  const selectedDisputeGuidance = selectedDispute
    ? deriveClaimGuidance(null, selectedDispute, selectedDisputeCase, review)
    : null

  const inPreIdrCount = disputes.filter((d) => {
    const c = cases.find((item) => item.disputeId === d.id)
    return Boolean(d.workflowId) && (!c || ['ASSESSMENT_COMPLETE', 'PARTIAL_ASSESSMENT', 'REGISTERED'].includes(c.handoffStatus))
  }).length
  const inNegotiationCount = cases.filter((c) => ['OPEN', 'COUNTEROFFER_PENDING'].includes(c.negotiationStatus)).length
  const inIdrCount = cases.filter((c) => ['ASSESSMENT_PENDING', 'AUTHORIZED', 'SUBMITTED', 'DETERMINATION_RECORDED'].includes(c.idrStatus)).length
  const completedResolutionsCount = cases.filter((c) => c.handoffStatus === 'CLOSED' || c.negotiationStatus === 'CLOSED').length

  const visibleNavItems = actorProfile
    ? NAV_ITEMS.filter((item) => {
      const requiredPermission = ['Payments', 'Reports'].includes(item.id) ? 'claim:read' : 'workflow:read'
      return hasPermission(requiredPermission)
    })
    : []
  const notificationCount = notifications.filter((n) => n.status === 'UNREAD').length + cases.filter((c) => ['COUNTEROFFER_PENDING', 'FAILED'].includes(c.negotiationStatus)).length

  if (!token) {
    return (
      <SplitLoginScreen
        defaultApp="crm"
        oidcReady={oidcReady}
        autoConnecting={autoConnecting}
        externalError={error}
        onCredentialSuccess={handleCredentialSuccess}
        standaloneApp={standalone ? 'crm' : null}
      />
    )
  }

  return (
    <div className="lc-shell">
      <aside className="lc-sidebar">
        <div className="lc-brand"><span className="lc-mark">H</span><div><strong>Payer CRM</strong><small>Negotiation, IDR &amp; Payment</small></div></div>
        <nav aria-label="CRM navigation">
          {visibleNavItems.map((item) => (
            <button
              key={item.id}
              type="button"
              className={activePage === item.id ? 'active' : ''}
              aria-current={activePage === item.id ? 'page' : undefined}
              onClick={() => switchPage(item.id)}
            >
              <span>{item.label}</span>
              {item.id === 'Notifications' && notificationCount > 0 ? <span className="lc-nav-badge">{notificationCount}</span> : null}
            </button>
          ))}
        </nav>
        {actorProfile ? (
          <div className="lc-sidebar-foot">
            <div style={{ display: 'grid', gap: '0.15rem' }}>
              <strong>{actorProfile.subject}</strong>
              {actorProfile.email ? <span>{actorProfile.email}</span> : null}
              <span style={{ opacity: 0.85 }}>{actorProfile.role}</span>
            </div>
            <div style={{ marginTop: '0.6rem', display: 'flex', gap: '0.45rem', flexWrap: 'wrap' }}>
              <button type="button" className="lc-button secondary" style={{ padding: '0.35rem 0.65rem', minHeight: '2rem', fontSize: '0.8rem' }} onClick={() => setShowProfileMenu((prev) => !prev)}>
                Profile
              </button>
              <button type="button" className="lc-button secondary" style={{ padding: '0.35rem 0.65rem', minHeight: '2rem', fontSize: '0.8rem' }} onClick={disconnect}>
                Sign out
              </button>
            </div>
            {showProfileMenu ? (
              <div style={{ marginTop: '0.5rem', padding: '0.5rem', borderRadius: '0.45rem', background: 'rgba(255,255,255,0.08)', fontSize: '0.78rem' }}>
                <div>Persona: <strong>Payer Dispute Specialist</strong></div>
                <div>Org: <code>{actorProfile.organization_id}</code></div>
              </div>
            ) : null}
          </div>
        ) : null}
      </aside>

      <main className="lc-main">
        <header className="lc-topbar">
          <div>
            <nav aria-label="Breadcrumb" className="lc-breadcrumb">
              PAYER CRM <span>/</span> Payer Dispute Specialist <span>/</span> <strong>{NAV_ITEMS.find((n) => n.id === activePage)?.label || activePage}</strong>
            </nav>
            <h1>{activePage === 'Negotiation' ? 'Dispute Negotiation & IDR' : (NAV_ITEMS.find((n) => n.id === activePage)?.label || activePage)}</h1>
            {pageMeta.description ? <p className="lc-page-desc">{pageMeta.description}</p> : null}
          </div>
          <div className="lc-top-actions">
            {token ? (
              <>
                {actorProfile ? <span className="lc-actor-context" title={`Organization ${actorProfile.organization_id || 'unavailable'}`}>
                  <strong>{actorProfile.subject}</strong><small>Payer Dispute Specialist · {actorProfile.role}</small>
                </span> : null}
                <Status value={llmStatus?.status || 'unknown'} />
                <button type="button" className="lc-button secondary" onClick={refresh} disabled={busy}>Refresh</button>
                <button type="button" className="lc-button secondary" onClick={disconnect}>Sign out</button>
              </>
            ) : null}
          </div>
        </header>

        <section className="lc-content">
          {error ? <div className="lc-alert error" role="alert">{error}</div> : null}
          {notice ? <div className="lc-alert success" role="status">{notice}</div> : null}

          {token && loadingInitial && !claims.length && !disputes.length ? <LoadingSkeleton /> : null}

          {token && activePage === 'Dashboard' ? <>
            <article className="lc-welcome-banner">
              <div>
                <p className="lc-welcome-kicker">COMMAND CENTER</p>
                <h2>Welcome back, {actorProfile?.subject || 'Authorized User'}</h2>
                <p className="lc-muted" style={{ margin: 0 }}>
                  Signed in as <strong>{actorProfile?.role || 'MEMBER'}</strong> · Organization <code>{actorProfile?.organization_id || '—'}</code> · {attentionCount} item{attentionCount === 1 ? '' : 's'} requiring attention · {upcomingDeadlinesCount} upcoming deadline{upcomingDeadlinesCount === 1 ? '' : 's'}
                </p>
              </div>
              <div className="lc-actions">
                <button type="button" className="lc-button secondary" onClick={() => setWorkQueueFilter('ATTENTION')}>
                  Focus Attention Queue
                </button>
                {hasPermission('claim:submit') ? (
                  <button type="button" className="lc-button primary" onClick={() => { setStatusFilter('ALL'); switchPage('Claims'); setShowSubmitClaimModal(true) }}>
                    Submit New Claim
                  </button>
                ) : null}
              </div>
            </article>
            {(() => {
              const urgentAlerts = workQueue.filter((item) => ['OVERDUE', 'URGENT'].includes(item.priority))
              if (!urgentAlerts.length) return null
              const topAlert = urgentAlerts[0]
              return (
                <div className="lc-alert-strip" role="region" aria-label="Urgent deadline alerts">
                  <div>
                    <strong>{urgentAlerts.length} urgent deadline{urgentAlerts.length === 1 ? '' : 's'} &amp; SLA alert{urgentAlerts.length === 1 ? '' : 's'}</strong>
                    <span style={{ marginLeft: '0.6rem', fontSize: '0.92rem' }}>
                      Next due: <strong>{topAlert.claimId}</strong> — {topAlert.pendingAction} ({topAlert.dueSummary.text})
                    </span>
                  </div>
                  <button type="button" className="lc-button secondary" onClick={() => openWorkQueueItem(topAlert)}>
                    {topAlert.actionLabel}
                  </button>
                </div>
              )
            })()}
            <div className="lc-flow-banner" aria-label="Dispute and IDR management flow">
              {[
                { label: 'Claim', color: '#059669', icon: '✓', onClick: () => { setStatusFilter('ALL'); setClaimsView('PROCESSING'); switchPage('Claims') } },
                { label: 'Dispute', color: '#0B4F6C', icon: '!', onClick: () => { setDisputeFilter('ALL'); switchPage('Disputes') } },
                { label: 'Pre-IDR', color: '#D97706', icon: '◆', onClick: () => { setPreIdrFilter('ALL'); switchPage('Pre-IDR') } },
                { label: 'Negotiation', color: '#0D7377', icon: '⇄', onClick: () => { setNegotiationFilter('ALL'); switchPage('Negotiation') } },
                { label: 'IDR', color: '#4F46E5', icon: '⚖', onClick: () => { setIdrFilter('ALL'); switchPage('IDR') } },
              ].map((node, idx, arr) => (
                <div key={node.label} style={{ display: 'flex', alignItems: 'center', gap: '0.6rem' }}>
                  <button type="button" className="lc-flow-node" onClick={node.onClick}>
                    <span className="lc-flow-dot" style={{ background: node.color }}>{node.icon}</span>
                    <span>{node.label}</span>
                  </button>
                  {idx < arr.length - 1 ? <span className="lc-flow-arrow">→</span> : null}
                </div>
              ))}
            </div>

            <div className="lc-metrics" style={{ gridTemplateColumns: 'repeat(5, minmax(0, 1fr))' }}>
              {[
                { label: 'Total Claims', value: dashboard?.claims ?? claims.length, hint: 'Open Claims', onClick: () => { setStatusFilter('ALL'); setClaimsView('PROCESSING'); switchPage('Claims') } },
                { label: 'Active Disputes', value: openDisputesCount, hint: 'Open Disputes', onClick: () => { setDisputeFilter('ALL'); switchPage('Disputes') } },
                { label: 'In Pre-IDR', value: inPreIdrCount, hint: 'Open Pre-IDR', onClick: () => { setPreIdrFilter('IN_PROGRESS'); switchPage('Pre-IDR') } },
                { label: 'In Negotiation', value: inNegotiationCount, hint: 'Open Negotiation', onClick: () => { setNegotiationFilter('IN_NEGOTIATION'); switchPage('Negotiation') } },
                { label: 'In IDR', value: inIdrCount, hint: 'Open IDR', onClick: () => { setIdrFilter('ALL'); switchPage('IDR') } },
              ].map((m) => (
                <button type="button" className="lc-metric clickable" key={m.label} onClick={m.onClick}>
                  <span>{m.label}</span>
                  <strong>{m.value ?? '—'}</strong>
                  <small>{m.hint} →</small>
                </button>
              ))}
            </div>

            <article className="lc-panel">
              <div className="lc-panel-head">
                <div>
                  <h2>Pending Actions</h2>
                  <p className="lc-muted" style={{ margin: 0 }}>Payer Dispute Specialist daily action queue — sorted with overdue deadlines first.</p>
                </div>
                <input
                  placeholder="Search queue by claim ID, provider, or action"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  style={{ maxWidth: '300px' }}
                />
              </div>
              <div className="lc-filter-pills" role="group" aria-label="Work queue filters">
                {[
                  ['ALL', `All (${workQueue.length})`],
                  ['ATTENTION', `Requires attention (${attentionCount})`],
                  ['URGENT', `Overdue & urgent (${workQueue.filter((i) => ['OVERDUE', 'URGENT'].includes(i.priority)).length})`],
                  ['CLAIMS', 'Claims pending'],
                  ['DISPUTES', 'Disputes & IDR'],
                  ['CLOSED', 'Completed / Closed'],
                ].map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    className={`lc-pill-btn ${workQueueFilter === key ? 'active' : ''}`}
                    onClick={() => setWorkQueueFilter(key)}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <DataTable
                headers={['Claim ID', 'Provider', 'Current status', 'Priority', 'Pending action', 'Due date', 'Last updated', 'Action']}
                empty="No items match the current queue filter. Submit a claim in Claims or adjust filters."
                rows={filteredWorkQueue
                  .filter((item) => workQueueFilter !== 'ALL' || !['Negotiation', 'IDR'].includes(item.targetPage))
                  .map((item) => (
                  <tr key={item.key} onClick={() => openWorkQueueItem(item)}>
                    <td><strong>{item.claimId}</strong>{item.disputeId ? <><br /><small className="lc-muted">{item.disputeId}</small></> : null}</td>
                    <td>{item.provider}</td>
                    <td><Status value={item.currentStatus} /></td>
                    <td><Status value={item.priority} /></td>
                    <td>{item.pendingAction}<br /><small className="lc-muted">{item.ownerRole}</small></td>
                    <td><Status value={item.dueSummary.tone === 'danger' ? 'OVERDUE' : item.dueSummary.tone === 'info' ? 'URGENT' : 'NEUTRAL'} /> <small className="lc-muted">{item.dueSummary.text}</small></td>
                    <td>{formatShortTimestamp(item.lastUpdated)}</td>
                    <td>
                      <button
                        type="button"
                        className="lc-button secondary"
                        disabled={busy}
                        onClick={(e) => { e.stopPropagation(); openWorkQueueItem(item) }}
                      >
                        {item.actionLabel}
                      </button>
                    </td>
                  </tr>
                ))}
              />
            </article>

            <div className="lc-two-col">
              <article className="lc-panel">
                <h2>Upcoming Deadlines</h2>
                <DataTable
                  headers={['Dispute / Claim', 'Provider', 'Deadline', 'Action']}
                  empty="No upcoming statutory deadlines."
                  rows={workQueue
                    .filter((item) => item.dueSummary.days !== null && !['COMPLETED', 'CLOSED'].includes(item.priority))
                    .slice(0, 6)
                    .map((item) => (
                      <tr key={`dl-${item.key}`} onClick={() => openWorkQueueItem(item)}>
                        <td><strong>{item.disputeId || item.claimId}</strong></td>
                        <td>{item.provider}</td>
                        <td><Status value={item.dueSummary.tone === 'danger' ? 'OVERDUE' : 'DUE_SOON'} /> <small className="lc-muted">{item.dueSummary.text}</small></td>
                        <td>{item.actionLabel}</td>
                      </tr>
                    ))}
                />
              </article>
              <article className="lc-panel">
                <h2>Recent Workflow Activity</h2>
                {recentActivities.length ? (
                  <ul className="lc-activity-list">
                    {recentActivities.map((act) => (
                      <li key={act.id}>
                        <button
                          type="button"
                          className="lc-activity-item"
                          onClick={async () => {
                            if (act.disputeId && ['Negotiation', 'IDR', 'Pre-IDR', 'CRM', 'Disputes'].includes(act.targetPage)) {
                              setActivePage(act.targetPage === 'Negotiation' || act.targetPage === 'IDR' || act.targetPage === 'Pre-IDR' || act.targetPage === 'CRM' ? act.targetPage : 'Disputes')
                              const d = disputes.find((item) => item.id === act.disputeId)
                              if (d) await selectDispute(d)
                              else await selectCase(act.disputeId, false)
                            } else if (act.claimRecordId) {
                              setStatusFilter('ALL'); setActivePage('Claims'); await selectClaim(act.claimRecordId)
                            } else if (act.disputeId) {
                              const d = disputes.find((item) => item.id === act.disputeId)
                              if (d) { setActivePage('Disputes'); await selectDispute(d) }
                            }
                          }}
                        >
                          <div>
                            <strong>{act.title}</strong>
                            <small>{act.detail}</small>
                          </div>
                          <small>{formatShortTimestamp(act.timestamp)}</small>
                        </button>
                      </li>
                    ))}
                  </ul>
                ) : <p className="empty-message">No lifecycle events recorded yet.</p>}
              </article>
            </div>
          </> : null}

          {token && activePage === 'Claims' ? <>
            <article className="lc-panel">
              <div className="lc-panel-head">
                <div>
                  <h2>{claimsView === 'PROCESSING' ? 'Claims · Provider Submission & Payer Processing' : 'Claim Analysis & Underpayment'}</h2>
                  <p className="lc-muted" style={{ margin: 0 }}>
                    Claims remain separate from Disputes. A claim becomes a dispute only after formal provider initiation.
                  </p>
                </div>
                <div className="lc-filters">
                  <input placeholder="Search Claim ID or Provider" value={query} onChange={(e) => setQuery(e.target.value)} />
                  {hasPermission('claim:submit') ? (
                    <button type="button" className="lc-button primary" onClick={() => setShowSubmitClaimModal(true)}>
                      Submit Claim
                    </button>
                  ) : null}
                </div>
              </div>

              <div className="lc-subtabs" role="tablist" aria-label="Claims workspace views">
                <button type="button" role="tab" aria-selected={claimsView === 'PROCESSING'} className={`lc-subtab ${claimsView === 'PROCESSING' ? 'active' : ''}`} onClick={() => setClaimsView('PROCESSING')}>
                  Provider Submission &amp; Processing ({claims.length})
                </button>
                <button type="button" role="tab" aria-selected={claimsView === 'ANALYSIS'} className={`lc-subtab ${claimsView === 'ANALYSIS' ? 'active' : ''}`} onClick={() => setClaimsView('ANALYSIS')}>
                  Claim Analysis &amp; Underpayment ({claims.length})
                </button>
              </div>

              {claimsView === 'PROCESSING' ? (
                <>
                  <div className="lc-filter-pills" role="group" aria-label="Claims processing filters">
                    {[
                      ['ALL', 'All Claims'],
                      ['VALIDATED', 'Intake Validated'],
                      ['REJECTED', 'Rejected'],
                      ['SUBMITTED', 'Pending'],
                      ['ADJUDICATED', 'In Process'],
                      ['REMITTANCE_GENERATED', 'Processed'],
                    ].map(([key, label]) => (
                      <button key={key} type="button" className={`lc-pill-btn ${statusFilter === key ? 'active' : ''}`} onClick={() => setStatusFilter(key)}>
                        {label}
                      </button>
                    ))}
                  </div>
                  <DataTable
                    headers={['Claim ID', 'Provider', 'Service Date', 'Claim Amount', 'Intake Status', 'Processing Status', 'Action']}
                    rows={filteredClaims.map((claim) => (
                      <tr key={claim.id} className={selectedId === claim.id ? 'selected' : ''} onClick={() => selectClaim(claim.id)}>
                        <td><strong>{claim.claim_number}</strong></td>
                        <td>{claim.provider_name}</td>
                        <td>{claim.service_date}</td>
                        <td>${claim.total_billed}</td>
                        <td><Status value={claim.agent_status?.['CL-01'] || 'PENDING'} /></td>
                        <td><Status value={claim.status} /></td>
                        <td>
                          <button type="button" className="lc-button secondary" onClick={(e) => { e.stopPropagation(); selectClaim(claim.id) }}>
                            View
                          </button>
                        </td>
                      </tr>
                    ))}
                  />
                </>
              ) : (
                <>
                  <div className="lc-filter-pills" role="group" aria-label="Claim analysis filters">
                    {[
                      ['ALL', 'All Claims'],
                      ['UNDERPAYMENT', 'Underpayment'],
                      ['NO_VARIANCE', 'No Variance'],
                      ['ADDITIONAL_INFO', 'Additional Information'],
                    ].map(([key, label]) => (
                      <button key={key} type="button" className={`lc-pill-btn ${analysisFilter === key ? 'active' : ''}`} onClick={() => setAnalysisFilter(key)}>
                        {label}
                      </button>
                    ))}
                  </div>
                  <DataTable
                    headers={['Claim ID', 'Provider', 'Claim Amount', 'Payment Variance', 'Analysis Result', 'Action']}
                    rows={claims
                      .map((claim) => {
                        const linkedPay = payments.find((p) => p.claim_id === claim.id)
                        const billed = Number(claim.total_billed)
                        const paid = linkedPay ? Number(linkedPay.amount) : null
                        const varianceNum = paid !== null && Number.isFinite(billed) ? Number((billed - paid).toFixed(2)) : null
                        const analysisKey = paid === null ? 'ADDITIONAL_INFO' : (varianceNum > 0 ? 'UNDERPAYMENT' : 'NO_VARIANCE')
                        const analysisLabel = paid === null ? 'Additional Information' : (varianceNum > 0 ? 'Underpayment' : 'No Variance')
                        return { claim, paid, varianceNum, analysisKey, analysisLabel }
                      })
                      .filter(({ claim, analysisKey }) => {
                        const matchesQuery = `${claim.claim_number} ${claim.provider_name} ${claim.member_id}`.toLowerCase().includes(query.toLowerCase())
                        if (!matchesQuery) return false
                        return analysisFilter === 'ALL' || analysisKey === analysisFilter
                      })
                      .map(({ claim, varianceNum, analysisLabel, analysisKey }) => (
                        <tr key={`ana-${claim.id}`} onClick={() => selectClaim(claim.id)}>
                          <td><strong>{claim.claim_number}</strong></td>
                          <td>{claim.provider_name}</td>
                          <td>${claim.total_billed}</td>
                          <td>{varianceNum !== null ? `$${varianceNum.toFixed(2)}` : 'Pending payment'}</td>
                          <td><Status value={analysisKey === 'UNDERPAYMENT' ? 'HIGH' : analysisKey === 'NO_VARIANCE' ? 'COMPLETED' : 'PENDING_REVIEW'} /> <small className="lc-muted">{analysisLabel}</small></td>
                          <td>
                            <button type="button" className="lc-button secondary" onClick={(e) => { e.stopPropagation(); selectClaim(claim.id) }}>
                              View
                            </button>
                          </td>
                        </tr>
                      ))}
                  />
                </>
              )}
            </article>

            <Modal
              open={showSubmitClaimModal && hasPermission('claim:submit')}
              title="Submit New Claim"
              subtitle="Submit a healthcare claim for intake validation."
              onClose={() => setShowSubmitClaimModal(false)}
            >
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

            <Drawer
              open={Boolean(selectedClaim)}
              title={selectedClaim ? `Claim detail · ${selectedClaim.claim.claim_number}` : 'Claim Workspace'}
              subtitle={selectedClaim ? `Provider ${selectedClaim.claim.provider_name} · Member ${selectedClaim.claim.member_id} · Billed $${selectedClaim.claim_intake_result?.total_billed ?? selectedClaim.claim.lines.reduce((total, line) => total + Number(line.billed_amount), 0).toFixed(2)}` : ''}
              onClose={() => setSelectedClaim(null)}
              headerActions={selectedClaim ? (
                <>
                  <Status value={selectedClaim.claim_status} />
                  {selectedClaim.dispute_id ? <Status value="DISPUTE_LINKED" /> : null}
                </>
              ) : null}
            >
              {selectedClaim ? (
                <article className="lc-panel">

                <UnifiedLifecycleStepper steps={selectedUnifiedSteps} />
                <p className="lc-muted" style={{ marginTop: 0 }}>
                  A claim never becomes a dispute automatically; Provider Dispute begins only when formally initiated after remittance.
                </p>

                {selectedClaimGuidance ? (
                  <div className="lc-next-action">
                    <div className="lc-next-action-head">
                      <div>
                        <p className="lc-eyebrow">NEXT BEST ACTION</p>
                        <h3>{selectedClaimGuidance.requiredAction}</h3>
                      </div>
                      <div className="lc-actions">
                        <Status value={selectedClaimGuidance.priority} />
                        {selectedClaim.dispute_id && (selectedClaimGuidance.ctaTargetPage === 'Disputes' || selectedClaimGuidance.ctaTargetPage === 'Negotiation') ? (
                          <button type="button" className="lc-button primary" disabled={busy} onClick={() => selectCase(selectedClaim.dispute_id, true)}>
                            {selectedClaimGuidance.ctaLabel}
                          </button>
                        ) : null}
                      </div>
                    </div>
                    <div className="lc-next-grid">
                      <div className="lc-next-cell"><small>What is happening</small><p>{selectedClaimGuidance.whatIsHappening}</p></div>
                      <div className="lc-next-cell"><small>Why it is pending</small><p>{selectedClaimGuidance.whyPending}</p></div>
                      <div className="lc-next-cell"><small>Who acts next</small><p>{selectedClaimGuidance.ownerRole}</p></div>
                      <div className="lc-next-cell"><small>What happens next</small><p>{selectedClaimGuidance.whatHappensNext}</p></div>
                    </div>
                  </div>
                ) : null}

                <div className="lc-subtabs" role="tablist" aria-label="Unified claim workspace sections">
                  {CLAIM_WORKSPACE_TABS.map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      role="tab"
                      aria-selected={claimWorkspaceTab === t.id}
                      className={`lc-subtab ${claimWorkspaceTab === t.id ? 'active' : ''}`}
                      onClick={() => setClaimWorkspaceTab(t.id)}
                    >
                      {t.label}
                    </button>
                  ))}
                </div>

                {claimWorkspaceTab === 'overview' ? (
                  <>
                    <div className="lc-kv-grid">
                      <div className="lc-kv"><span>Claim Validation</span><strong><Status value={selectedClaim.agent_status?.['CL-01']} /></strong></div>
                      <div className="lc-kv"><span>Claim Adjudication</span><strong><Status value={selectedClaim.agent_status?.['CL-02']} /></strong></div>
                      <div className="lc-kv"><span>Payment Processing</span><strong><Status value={selectedClaim.agent_status?.['CL-03']} /></strong></div>
                      <div className="lc-kv"><span>Service Date</span><strong>{selectedClaim.claim.service_date}</strong></div>
                      <div className="lc-kv"><span>Claim Type</span><strong>{selectedClaim.claim.claim_type}</strong></div>
                      <div className="lc-kv"><span>Linked Dispute</span><strong>{selectedClaim.dispute_id || 'None'}</strong></div>
                    </div>
                    

                    {selectedClaim.claim_status === 'VALIDATED' && hasPermission('claim:adjudicate') ? (
                      <form className="lc-form-grid compact" onSubmit={runAdjudication}>
                        <h3>Claim Adjudication</h3>
                        <label>Allowed amount<input required type="number" min="0" step="0.01" value={adjudication.allowed_amount} onChange={(e) => setAdjudication({ ...adjudication, allowed_amount: e.target.value })} /></label>
                        <label>Member responsibility<input required type="number" min="0" step="0.01" value={adjudication.member_responsibility} onChange={(e) => setAdjudication({ ...adjudication, member_responsibility: e.target.value })} /></label>
                        <label>Coverage<select value={String(adjudication.covered)} onChange={(e) => setAdjudication({ ...adjudication, covered: e.target.value === 'true' })}><option value="true">Covered</option><option value="false">Not covered</option></select></label>
                        {!adjudication.covered ? <label>Denial code<input required value={adjudication.denial_code} onChange={(e) => setAdjudication({ ...adjudication, denial_code: e.target.value })} /></label> : null}
                        <label>Reviewer note<input value={adjudication.reviewer_note} onChange={(e) => setAdjudication({ ...adjudication, reviewer_note: e.target.value })} /></label>
                        <button className="lc-button primary" disabled={busy}>Adjudicate and calculate</button>
                      </form>
                    ) : null}

                    {selectedClaim.adjudication_result ? <p>Allowed ${selectedClaim.adjudication_result.total_allowed} · Member ${selectedClaim.adjudication_result.member_responsibility} · Simulated payer amount ${selectedClaim.adjudication_result.payer_amount}</p> : null}

                    {selectedClaim.claim_status === 'ADJUDICATED' && hasPermission('claim:payment_simulate') ? (
                      <button type="button" className="lc-button primary" onClick={simulatePayment} disabled={busy}>Process simulated payment &amp; generate remittance</button>
                    ) : null}

                    {selectedClaim.claim_status === 'REMITTANCE_GENERATED' && !selectedClaim.dispute_id && hasPermission('claim:dispute_initiate') ? (
                      <form className="lc-form-grid compact" onSubmit={initiateDispute}>
                        <h3>Provider dispute initiation</h3>
                        <label className="lc-check"><input type="checkbox" required checked={disputeForm.provider_formally_initiates} onChange={(e) => setDisputeForm({ ...disputeForm, provider_formally_initiates: e.target.checked })} /> Provider formally initiates this dispute</label>
                        <label>Reason<textarea required minLength="3" value={disputeForm.reason} onChange={(e) => setDisputeForm({ ...disputeForm, reason: e.target.value })} /></label>
                        <label>Amount in dispute<input required type="number" min="0.01" step="0.01" value={disputeForm.amount_in_dispute} onChange={(e) => setDisputeForm({ ...disputeForm, amount_in_dispute: e.target.value })} /></label>
                        <label>Received date<input required type="date" value={disputeForm.received_date} onChange={(e) => setDisputeForm({ ...disputeForm, received_date: e.target.value })} /></label>
                        <label>Negotiation deadline<input required type="date" value={disputeForm.deadline} onChange={(e) => setDisputeForm({ ...disputeForm, deadline: e.target.value })} /></label>
                        <label>Assigned reviewer<input required value={disputeForm.assigned_reviewer} onChange={(e) => setDisputeForm({ ...disputeForm, assigned_reviewer: e.target.value })} /></label>
                        <button className="lc-button primary" disabled={busy}>Formally initiate dispute</button>
                      </form>
                    ) : null}

                    {selectedClaim.dispute_id && hasPermission('workflow:execute') ? (
                      <form className="lc-form-grid compact" onSubmit={startPreIdr}>
                        <h3>Dispute registered · {selectedClaim.dispute_id}</h3>
                        <p>Upload supporting evidence to run the Pre-IDR assessment.</p>
                        <label>Supporting document<input required type="file" onChange={(e) => setDocumentFile(e.target.files?.[0] ?? null)} /></label>
                        <button className="lc-button primary" disabled={busy || !documentFile}>Run Pre-IDR Assessment</button>
                      </form>
                    ) : null}
                  </>
                ) : null}

                {claimWorkspaceTab === 'intake' ? (
                  <div className="lc-subcard">
                    <h3>Claim Intake &amp; Validation</h3>
                    <div className="lc-kv-grid">
                      <div className="lc-kv"><span>Validation Status</span><strong><Status value={selectedClaim.agent_status?.['CL-01']} /></strong></div>
                      <div className="lc-kv"><span>Claim Number</span><strong>{selectedClaim.claim.claim_number}</strong></div>
                      <div className="lc-kv"><span>Provider NPI</span><strong>{selectedClaim.claim.provider_npi}</strong></div>
                      <div className="lc-kv"><span>Member ID</span><strong>{selectedClaim.claim.member_id}</strong></div>
                      <div className="lc-kv"><span>Service Date</span><strong>{selectedClaim.claim.service_date}</strong></div>
                      <div className="lc-kv"><span>Total Billed</span><strong>${selectedClaim.claim_intake_result?.total_billed ?? selectedClaim.claim.lines.reduce((t, l) => t + Number(l.billed_amount), 0).toFixed(2)}</strong></div>
                    </div>
                    {selectedClaim.claim_intake_result ? (
                      <details><summary>Intake Result Details</summary><pre className="lc-json">{JSON.stringify(selectedClaim.claim_intake_result, null, 2)}</pre></details>
                    ) : null}
                  </div>
                ) : null}

                {claimWorkspaceTab === 'processing' ? (
                  <div className="lc-two-col">
                    <div className="lc-subcard">
                      <h3>Claim Adjudication &amp; Line Decisions</h3>
                      {selectedClaim.adjudication_result ? (
                        <>
                          <div className="lc-kv-grid">
                            <div className="lc-kv"><span>Total Allowed</span><strong>${selectedClaim.adjudication_result.total_allowed}</strong></div>
                            <div className="lc-kv"><span>Member Resp.</span><strong>${selectedClaim.adjudication_result.member_responsibility}</strong></div>
                            <div className="lc-kv"><span>Payer Amount</span><strong>${selectedClaim.adjudication_result.payer_amount}</strong></div>
                          </div>
                          <pre className="lc-json">{JSON.stringify(selectedClaim.adjudication_result, null, 2)}</pre>
                        </>
                      ) : <p className="empty-message">Adjudication has not been completed yet for this claim.</p>}
                    </div>
                    <div className="lc-subcard">
                      <h3>Payment Processing &amp; Remittance</h3>
                      {selectedLinkedPayment || selectedClaim.payment_result ? (
                        <>
                          <div className="lc-kv-grid">
                            <div className="lc-kv"><span>Payment Ref</span><strong>{selectedLinkedPayment?.reference || selectedClaim.payment_result?.payment_reference}</strong></div>
                            <div className="lc-kv"><span>Amount (Simulated)</span><strong>${selectedLinkedPayment?.amount || selectedClaim.payment_result?.payment_amount}</strong></div>
                            <div className="lc-kv"><span>Remittance Format</span><strong>SIMULATED_835_SUMMARY</strong></div>
                          </div>
                          {selectedLinkedRemittance?.remittance || selectedClaim.payment_result?.remittance ? (
                            <pre className="lc-json">{JSON.stringify(selectedLinkedRemittance?.remittance || selectedClaim.payment_result?.remittance, null, 2)}</pre>
                          ) : null}
                        </>
                      ) : <p className="empty-message">Payment and remittance details will appear after payment processing completes.</p>}
                    </div>
                  </div>
                ) : null}

                {claimWorkspaceTab === 'documents' ? (
                  <div className="lc-subcard">
                    <h3>Documents &amp; Pre-IDR Evidence</h3>
                    {selectedClaim.dispute_id ? (
                      <>
                        {workflowResult ? (
                          <>
                            <div className="lc-kv-grid">
                              <div className="lc-kv"><span>Workflow ID</span><strong>{selectedLinkedDispute?.workflowId || '—'}</strong></div>
                              <div className="lc-kv"><span>Workflow Status</span><strong><Status value={selectedLinkedDispute?.workflowStatus} /></strong></div>
                              <div className="lc-kv"><span>Business Status</span><strong><Status value={workflowResult.business_status || 'COMPLETED'} /></strong></div>
                              <div className="lc-kv"><span>Human Review</span><strong><Status value={review?.status || 'PENDING_REVIEW'} /></strong></div>
                            </div>
                            <pre className="lc-json">{JSON.stringify(workflowResult, null, 2)}</pre>
                          </>
                        ) : <p className="empty-message">Dispute registered. Upload an EOB/ERA on Overview to run the Pre-IDR assessment.</p>}
                      </>
                    ) : <p className="empty-message">No Pre-IDR documents exist until a provider formally initiates a dispute.</p>}
                  </div>
                ) : null}

                {claimWorkspaceTab === 'history' ? (
                  <div className="lc-subcard">
                    <h3>Claim &amp; Dispute History</h3>
                    <ul className="lc-timeline">
                      {(selectedClaim.audit_events || []).map((ev, idx) => (
                        <li key={`cl-${idx}`}>
                          <div className="lc-timeline-head">
                            <strong>{ev.agent_id === 'CL-01' ? 'Claim Validation' : ev.agent_id === 'CL-02' ? 'Claim Adjudication' : ev.agent_id === 'CL-03' ? 'Payment Processing' : 'Review Update'}: {ev.from_status || 'INIT'} → {ev.to_status}</strong>
                            <span className="lc-muted">{formatShortTimestamp(ev.created_at)} · {ev.actor}</span>
                          </div>
                        </li>
                      ))}
                      {(caseDetail?.case?.disputeId === selectedClaim.dispute_id ? (caseDetail?.dispute?.auditHistory || []) : []).map((ev, idx) => (
                        <li key={`disp-${idx}`}>
                          <div className="lc-timeline-head">
                            <strong>Dispute: {ev.action}</strong>
                            <span className="lc-muted">{formatShortTimestamp(ev.timestamp || ev.date)} · {ev.user}</span>
                          </div>
                        </li>
                      ))}
                      {(caseDetail?.case?.disputeId === selectedClaim.dispute_id ? (caseDetail?.negotiationEvents || []) : []).map((ev) => (
                        <li key={ev.id}>
                          <div className="lc-timeline-head">
                            <strong>CRM: {ev.event_type} ({ev.party})</strong>
                            <span className="lc-muted">{formatShortTimestamp(ev.created_at)} · {ev.actor_subject}</span>
                          </div>
                          {ev.message ? <p className="lc-muted">{ev.message}</p> : null}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}

                <details style={{ marginTop: '0.85rem' }}>
                  <summary>Lifecycle audit events</summary>
                  <pre className="lc-json">{JSON.stringify(selectedClaim.audit_events || [], null, 2)}</pre>
                </details>
                </article>
              ) : null}
            </Drawer>
          </> : null}

          {token && activePage === 'Disputes' ? (
            <>
              <article className="lc-panel">
                <div className="lc-panel-head">
                  <div>
                    <h2>Disputes · Intake &amp; Document Intelligence</h2>
                    <p className="lc-muted" style={{ margin: 0 }}>Only provider-initiated disputes enter this workflow (Dispute Intake and Document Review).</p>
                  </div>
                  <input placeholder="Search Dispute ID, Claim ID, or Provider" value={query} onChange={(e) => setQuery(e.target.value)} style={{ maxWidth: '280px' }} />
                </div>
                <div className="lc-filter-pills" role="group" aria-label="Dispute intake filters">
                  {[
                    ['ALL', 'All Disputes'],
                    ['NEW_INTAKE', 'New Intake'],
                    ['DOCUMENT_REVIEW', 'Document Review'],
                    ['REGISTERED', 'Registered'],
                  ].map(([key, label]) => (
                    <button key={key} type="button" className={`lc-pill-btn ${disputeFilter === key ? 'active' : ''}`} onClick={() => setDisputeFilter(key)}>
                      {label}
                    </button>
                  ))}
                </div>
                <DataTable
                  headers={['Dispute ID', 'Claim ID', 'Provider', 'Dispute Reason', 'Intake Status', 'Document Status', 'Action']}
                  rows={disputes
                    .filter((d) => {
                      const matchesQuery = `${d.id} ${d.claimId} ${d.provider} ${d.reason || ''}`.toLowerCase().includes(query.toLowerCase())
                      if (!matchesQuery) return false
                      const docDone = d.agentStatus?.['PY-02'] === 'COMPLETED'
                      if (disputeFilter === 'NEW_INTAKE') return !d.workflowId
                      if (disputeFilter === 'DOCUMENT_REVIEW') return Boolean(d.workflowId) && !docDone
                      if (disputeFilter === 'REGISTERED') return docDone || d.workflowStatus === 'COMPLETED'
                      return true
                    })
                    .map((dispute) => {
                      const intakeStatus = dispute.agentStatus?.['PY-01'] || 'COMPLETED'
                      const docStatus = dispute.agentStatus?.['PY-02'] || (dispute.workflowId ? 'IN_PROGRESS' : 'PENDING')
                      return (
                        <tr key={dispute.id} className={selectedDispute?.id === dispute.id ? 'selected' : ''} onClick={() => { setDisputeDetailTab('overview'); selectDispute(dispute) }}>
                          <td><strong>{dispute.id}</strong></td>
                          <td>{dispute.claimId}</td>
                          <td>{dispute.provider}</td>
                          <td>{dispute.reason || 'Provider-initiated dispute'}</td>
                          <td><Status value={intakeStatus} /></td>
                          <td><Status value={docStatus} /></td>
                          <td>
                            <button type="button" className="lc-button secondary" onClick={(e) => { e.stopPropagation(); setDisputeDetailTab('overview'); selectDispute(dispute) }}>
                              View
                            </button>
                          </td>
                        </tr>
                      )
                    })}
                />
              </article>

              <Drawer
                open={Boolean(selectedDispute)}
                title={selectedDispute ? `Dispute Detail · ${selectedDispute.id}` : 'Dispute Detail'}
                subtitle={selectedDispute ? `Claim: ${selectedDispute.claimId} · Provider: ${selectedDispute.provider}` : ''}
                onClose={() => setSelectedDispute(null)}
                headerActions={selectedDispute ? (
                  <>
                    <Status value={selectedDispute.workflowStatus || 'REGISTERED'} />
                    {selectedDispute.claimRecordId ? (
                      <button type="button" className="lc-button secondary" disabled={busy} onClick={async () => { setStatusFilter('ALL'); setActivePage('Claims'); await selectClaim(selectedDispute.claimRecordId) }}>
                        Open Claim
                      </button>
                    ) : null}
                  </>
                ) : null}
              >
                {selectedDispute ? (() => {
                  const disputeCase = cases.find((item) => item.disputeId === selectedDispute.id) || caseDetail?.case || null
                  const linkedClaimObj = claims.find((c) => c.id === selectedDispute.claimRecordId) || null
                  const py02 = workflowResult?.agent_results?.['PY-02'] || workflowResult?.document_intelligence || null
                  return (
                    <>
                      <EndToEndWorkflowBar
                        claimObj={linkedClaimObj}
                        disputeObj={selectedDispute}
                        caseObj={disputeCase}
                        workflowResult={workflowResult}
                        review={review}
                        onSelectStage={(target) => switchPage(target)}
                      />
                      <article className="lc-panel">
                        <div className="lc-subtabs" role="tablist" aria-label="Dispute detail sections">
                          {[
                            ['overview', 'Overview'],
                            ['intake', 'Intake'],
                            ['documents', 'Documents'],
                          ].map(([id, label]) => (
                            <button key={id} type="button" role="tab" aria-selected={disputeDetailTab === id} className={`lc-subtab ${disputeDetailTab === id ? 'active' : ''}`} onClick={() => setDisputeDetailTab(id)}>
                              {label}
                            </button>
                          ))}
                        </div>

                        {disputeDetailTab === 'overview' ? (
                          <>
                            <div className="lc-kv-grid">
                              <div className="lc-kv"><span>Dispute ID</span><strong>{selectedDispute.id}</strong></div>
                              <div className="lc-kv"><span>Linked Claim</span><strong>{selectedDispute.claimId}</strong></div>
                              <div className="lc-kv"><span>Registration Status</span><strong><Status value={selectedDispute.status || 'REGISTERED'} /></strong></div>
                              <div className="lc-kv"><span>Pre-IDR Workflow</span><strong><Status value={selectedDispute.workflowStatus || 'NOT_STARTED'} /></strong></div>
                              <div className="lc-kv"><span>Amount in Dispute</span><strong>{selectedDispute.amount ? `$${selectedDispute.amount}` : '—'}</strong></div>
                              <div className="lc-kv"><span>Deadline</span><strong>{selectedDispute.deadline || '—'}</strong></div>
                            </div>
                            {selectedDisputeGuidance ? (
                              <div className="lc-next-action">
                                <div className="lc-next-action-head">
                                  <div><p className="lc-eyebrow">NEXT ACTION</p><h3>{selectedDisputeGuidance.requiredAction}</h3></div>
                                  <Status value={selectedDisputeGuidance.priority} />
                                </div>
                                <p style={{ margin: 0, fontSize: '0.9rem' }}>{selectedDisputeGuidance.whatIsHappening} <strong>Responsible:</strong> Payer Dispute Specialist</p>
                              </div>
                            ) : null}
                            {review && hasPermission('workflow:review') ? (
                              <div style={{ marginTop: '0.75rem' }}>
                                <h3>Human review · {review.status}</h3>
                                <label>Reason<input value={reviewReason} onChange={(e) => setReviewReason(e.target.value)} /></label>
                                <div className="lc-actions">{review.allowed_actions.map((action) => <button className="lc-button secondary" key={action} disabled={busy} onClick={() => reviewAction(action)}>{action.replaceAll('_', ' ')}</button>)}</div>
                              </div>
                            ) : (review ? <p className="lc-muted">Human review status: <strong>{review.status}</strong></p> : null)}
                          </>
                        ) : null}

                        {disputeDetailTab === 'intake' ? (
                          <div className="lc-subcard">
                            <h3>Dispute Intake Registration</h3>
                            <div className="lc-kv-grid">
                              <div className="lc-kv"><span>Intake Status</span><strong><Status value={selectedDispute.agentStatus?.['PY-01'] || 'COMPLETED'} /></strong></div>
                              <div className="lc-kv"><span>Received Date</span><strong>{selectedDispute.receivedDate || '—'}</strong></div>
                              <div className="lc-kv"><span>Assigned Specialist</span><strong>{selectedDispute.assignedUser || 'Payer Dispute Specialist'}</strong></div>
                              <div className="lc-kv"><span>Reason</span><strong>{selectedDispute.reason || '—'}</strong></div>
                            </div>
                          </div>
                        ) : null}

                        {disputeDetailTab === 'documents' ? (
                          <div className="lc-subcard">
                            <h3>Document Review &amp; Missing Documents</h3>
                            {py02 ? (
                              <pre className="lc-json">{JSON.stringify(py02, null, 2)}</pre>
                            ) : workflowResult ? (
                              <pre className="lc-json">{JSON.stringify(workflowResult, null, 2)}</pre>
                            ) : (
                              <p className="lc-muted">No supporting EOB/ERA document processed yet. Open the linked Claim Workspace to upload supporting documentation and run Pre-IDR.</p>
                            )}
                          </div>
                        ) : null}
                      </article>
                    </>
                  )
                })() : null}
              </Drawer>
            </>
          ) : null}

          {token && activePage === 'Pre-IDR' ? (
            <>
              <article className="lc-panel">
                <div className="lc-panel-head">
                  <div>
                    <h2>Pre-IDR Preparation</h2>
                    <p className="lc-muted" style={{ margin: 0 }}>Eligibility, deadlines &amp; compliance, evidence readiness, communication quality, batching, financial exposure, triage, and similar disputes.</p>
                  </div>
                  <input placeholder="Search Dispute ID or Provider" value={query} onChange={(e) => setQuery(e.target.value)} style={{ maxWidth: '280px' }} />
                </div>
                <div className="lc-stage-pills" aria-label="Pre-IDR assessment dimensions">
                  {['Eligibility', 'Deadline', 'Evidence', 'Communication', 'Batching', 'Financial', 'Similar', 'Prioritize'].map((dim) => (
                    <div className="lc-stage-pill" key={dim}>
                      <span className="lc-check-badge done">✓</span>
                      <span>{dim}</span>
                    </div>
                  ))}
                </div>
                <div className="lc-filter-pills" role="group" aria-label="Pre-IDR filters">
                  {[
                    ['ALL', 'All'],
                    ['IN_PROGRESS', 'In Progress'],
                    ['COMPLETED', 'Completed'],
                    ['PENDING', 'Pending'],
                  ].map(([key, label]) => (
                    <button key={key} type="button" className={`lc-pill-btn ${preIdrFilter === key ? 'active' : ''}`} onClick={() => setPreIdrFilter(key)}>
                      {label}
                    </button>
                  ))}
                </div>
                <DataTable
                  headers={['Dispute ID', 'Provider', 'Completion', 'Readiness', 'Status', 'Action']}
                  rows={disputes
                    .filter((d) => {
                      const matchesQuery = `${d.id} ${d.claimId} ${d.provider}`.toLowerCase().includes(query.toLowerCase())
                      if (!matchesQuery) return false
                      if (preIdrFilter === 'COMPLETED') return d.workflowStatus === 'COMPLETED'
                      if (preIdrFilter === 'IN_PROGRESS') return Boolean(d.workflowId) && d.workflowStatus !== 'COMPLETED'
                      if (preIdrFilter === 'PENDING') return !d.workflowId
                      return true
                    })
                    .map((d) => {
                      const ag = d.agentStatus || {}
                      const dims = ['PY-07', 'PY-08', 'PY-09', 'PY-10', 'PY-11', 'PY-12', 'PY-13', 'PY-14']
                      const doneCount = dims.filter((id) => ag[id] === 'COMPLETED').length
                      const pct = Math.round((doneCount / dims.length) * 100)
                      return (
                        <tr key={d.id} className={selectedDispute?.id === d.id ? 'selected' : ''} onClick={() => { setPreIdrTab('results'); selectDispute(d) }}>
                          <td><strong>{d.id}</strong></td>
                          <td>{d.provider}</td>
                          <td>
                            <div className="lc-progress-wrap">
                              <div className="lc-progress-bar"><div className="lc-progress-fill" style={{ width: `${pct}%` }} /></div>
                              <span>{doneCount}/8</span>
                            </div>
                          </td>
                          <td>{doneCount > 0 ? `Ready (${pct}%)` : 'Pending'}</td>
                          <td><Status value={d.workflowStatus || 'PENDING'} /></td>
                          <td>
                            <button type="button" className="lc-button secondary" onClick={(e) => { e.stopPropagation(); setPreIdrTab('results'); selectDispute(d) }}>
                              View
                            </button>
                          </td>
                        </tr>
                      )
                    })}
                />
              </article>

              <Drawer
                open={Boolean(selectedDispute)}
                title={selectedDispute ? `Pre-IDR Workspace · ${selectedDispute.id}` : 'Pre-IDR Workspace'}
                subtitle={selectedDispute ? `Provider: ${selectedDispute.provider} · Workflow: ${selectedDispute.workflowStatus || 'PENDING'}` : ''}
                onClose={() => setSelectedDispute(null)}
              >
                {selectedDispute ? (() => {
                  const disputeCase = cases.find((item) => item.disputeId === selectedDispute.id) || caseDetail?.case || null
                  const linkedClaimObj = claims.find((c) => c.id === selectedDispute.claimRecordId) || null
                  return (
                    <>
                      <EndToEndWorkflowBar
                        claimObj={linkedClaimObj}
                        disputeObj={selectedDispute}
                        caseObj={disputeCase}
                        workflowResult={workflowResult}
                        review={review}
                        onSelectStage={(target) => switchPage(target)}
                      />
                      <article className="lc-panel">
                        <div className="lc-subtabs" role="tablist" aria-label="Pre-IDR detail tabs">
                          {[
                            ['results', 'Assessment Results'],
                            ['summary', 'Summary'],
                            ['evidence', 'Evidence'],
                            ['compliance', 'Compliance'],
                            ['documents', 'Documents'],
                          ].map(([id, label]) => (
                            <button key={id} type="button" role="tab" aria-selected={preIdrTab === id} className={`lc-subtab ${preIdrTab === id ? 'active' : ''}`} onClick={() => setPreIdrTab(id)}>
                              {label}
                            </button>
                          ))}
                        </div>

                        {preIdrTab === 'results' ? (
                          <div className="lc-agent-grid">
                            {PRE_IDR_DIMENSIONS.map((dimension) => {
                              const status = workflowResult?.agent_status?.[dimension.id] || selectedDispute.agentStatus?.[dimension.id] || 'PENDING'
                              const detail = workflowResult?.agent_results?.[dimension.id] || null
                              return (
                                <div className="lc-agent-card" key={dimension.id}>
                                  <div className="lc-agent-head"><strong>{dimension.label}</strong><Status value={status} /></div>
                                  {detail ? <details><summary>Assessment Details &amp; Results</summary><pre className="lc-json">{JSON.stringify(detail, null, 2)}</pre></details> : <small className="lc-muted">Run Pre-IDR workflow to view findings.</small>}
                                </div>
                              )
                            })}
                          </div>
                        ) : null}

                        {preIdrTab === 'summary' ? (
                          <div className="lc-subcard">
                            <h3>Pre-IDR Assessment Summary</h3>
                            {workflowResult ? <pre className="lc-json">{JSON.stringify(workflowResult, null, 2)}</pre> : <p className="lc-muted">No Pre-IDR workflow result persisted yet.</p>}
                          </div>
                        ) : null}

                        {preIdrTab === 'evidence' ? (
                          <div className="lc-subcard">
                            <h3>Evidence Review &amp; Batching Assessment</h3>
                            <pre className="lc-json">{JSON.stringify({ evidence_readiness: workflowResult?.agent_results?.['PY-09'] || 'Pending', batching: workflowResult?.agent_results?.['PY-11'] || 'Pending' }, null, 2)}</pre>
                          </div>
                        ) : null}

                        {preIdrTab === 'compliance' ? (
                          <div className="lc-subcard">
                            <h3>Eligibility Assessment &amp; Compliance Review</h3>
                            <pre className="lc-json">{JSON.stringify({ eligibility: workflowResult?.agent_results?.['PY-07'] || 'Pending', deadlines_compliance: workflowResult?.agent_results?.['PY-08'] || 'Pending' }, null, 2)}</pre>
                          </div>
                        ) : null}

                        {preIdrTab === 'documents' ? (
                          <div className="lc-subcard">
                            <h3>Document Review &amp; Communication Review</h3>
                            <pre className="lc-json">{JSON.stringify({ document_intelligence: workflowResult?.agent_results?.['PY-02'] || 'Pending', communication_quality: workflowResult?.agent_results?.['PY-10'] || 'Pending' }, null, 2)}</pre>
                          </div>
                        ) : null}
                      </article>
                    </>
                  )
                })() : null}
              </Drawer>
            </>
          ) : null}

          {token && activePage === 'CRM' ? (
            <>
              <article className="lc-panel">
                <div className="lc-panel-head">
                  <div>
                    <h2>CRM · Communication &amp; Task Management</h2>
                    <p className="lc-muted" style={{ margin: 0 }}>Track payer communications, provider responses, evidence follow-ups, and specialist tasks.</p>
                  </div>
                  <input placeholder="Search Dispute ID, Provider, or Activity" value={query} onChange={(e) => setQuery(e.target.value)} style={{ maxWidth: '280px' }} />
                </div>
                <div className="lc-filter-pills" role="group" aria-label="CRM queue filters">
                  {[
                    ['MY_QUEUE', 'My Queue'],
                    ['ALL_ACTIVITIES', 'All Activities'],
                    ['TASKS', 'Tasks'],
                  ].map(([key, label]) => (
                    <button key={key} type="button" className={`lc-pill-btn ${crmFilter === key ? 'active' : ''}`} onClick={() => setCrmFilter(key)}>
                      {label}
                    </button>
                  ))}
                </div>
                <DataTable
                  headers={['Dispute ID', 'Subject / Activity', 'Provider', 'Next Action', 'Due Date', 'Status']}
                  rows={workQueue
                    .filter((item) => {
                      if (!item.disputeId) return false
                      const matchesQuery = `${item.disputeId} ${item.provider} ${item.pendingAction}`.toLowerCase().includes(query.toLowerCase())
                      if (!matchesQuery) return false
                      if (crmFilter === 'TASKS') return !['COMPLETED', 'CLOSED'].includes(item.priority)
                      return true
                    })
                    .map((item) => (
                      <tr key={`crm-${item.key}`} onClick={() => selectCase(item.disputeId, false)}>
                        <td><strong>{item.disputeId}</strong></td>
                        <td>{item.pendingAction}</td>
                        <td>{item.provider}</td>
                        <td>{item.actionLabel}</td>
                        <td>{item.dueSummary.text}</td>
                        <td><Status value={item.currentStatus} /></td>
                      </tr>
                    ))}
                />
              </article>

              <Drawer
                open={Boolean(selectedDispute)}
                title={selectedDispute ? `CRM Communication & Tasks · ${selectedDispute.id}` : 'CRM Communication'}
                subtitle={selectedDispute ? `Assigned: ${selectedDispute.assignedUser || 'Payer Dispute Specialist'} · Due: ${selectedDispute.deadline || '—'}` : ''}
                onClose={() => setSelectedDispute(null)}
              >
                {selectedDispute ? (
                  <>
                    <EndToEndWorkflowBar
                      claimObj={claims.find((c) => c.id === selectedDispute.claimRecordId) || null}
                      disputeObj={selectedDispute}
                      caseObj={caseDetail?.case || cases.find((c) => c.disputeId === selectedDispute.id) || null}
                      workflowResult={workflowResult}
                      review={review}
                      onSelectStage={(target) => switchPage(target)}
                    />
                    <NegotiationWorkspace
                      caseDetail={caseDetail}
                      busy={busy}
                      initialOfferAction={requestedOfferAction}
                      onSyncHandoff={(id) => runWorkspaceMutation(() => syncCrmCaseHandoff(token, id), 'Pre-IDR handoff synchronized.')}
                      onOpenNegotiation={(id, reason) => runWorkspaceMutation(() => openCaseNegotiation(token, id, reason), 'Open negotiation initiated.')}
                      onSubmitOffer={submitNegotiationOffer}
                      onRecordCommunication={(id, payload) => runWorkspaceMutation(() => recordNegotiationCommunication(token, id, payload), 'Negotiation communication logged.')}
                      onFailNegotiation={(id, reason) => runWorkspaceMutation(() => failCaseNegotiation(token, id, reason), 'Negotiation marked failed; moved to IDR Management.')}
                      onRecordSettlement={(id, payload) => runWorkspaceMutation(() => recordCaseSettlement(token, id, payload), 'Settlement approved and recorded.')}
                      onFulfillSettlement={(id, payload) => runWorkspaceMutation(() => fulfillCaseSettlement(token, id, payload), 'Settlement fulfillment recorded.')}
                      onAuthorizeIdr={(id, payload) => runWorkspaceMutation(() => authorizeCaseIdr(token, id, payload), 'Human IDR authorization recorded.')}
                      onSubmitIdr={(id, payload) => runWorkspaceMutation(() => submitCaseIdr(token, id, payload), 'IDR submission recorded.')}
                      onRecordIdrOutcome={(id, payload) => runWorkspaceMutation(() => recordCaseIdrOutcome(token, id, payload), 'IDR determination outcome recorded.')}
                      onSelectIdrEntity={(id, payload) => runWorkspaceMutation(() => selectCaseIdrEntity(token, id, payload), 'IDR entity selection recorded.')}
                      onSubmitIdrEob={(id, payload) => runWorkspaceMutation(() => submitCaseIdrEob(token, id, payload), 'EOB submission recorded.')}
                      onProcessPayment={(id, payload) => runWorkspaceMutation(() => processCrmCasePayment(token, id, payload), 'Final payment and remittance recorded.')}
                      onCloseCase={(id, notes) => runWorkspaceMutation(() => closeCrmCase(token, id, notes), 'Dispute case closed.')}
                      onReviewAction={hasPermission('workflow:review') ? handleWorkspaceReview : null}
                    />
                  </>
                ) : null}
              </Drawer>
            </>
          ) : null}

          {token && activePage === 'Negotiation' ? (() => {
            const activeCaseSummary = caseDetail?.case || cases[0] || null
            const activeDisputeObj = activeCaseSummary ? disputes.find((d) => d.id === activeCaseSummary.disputeId) : null
            const activeClaimObj = activeCaseSummary ? claims.find((c) => c.id === activeCaseSummary.claimRecordId || c.claim_number === activeCaseSummary.claimId) : null
            const activePayObj = activeClaimObj ? payments.find((p) => p.claim_id === activeClaimObj.id) : null
            const sameCaseDetail = Boolean(caseDetail?.case?.disputeId && activeCaseSummary?.disputeId && caseDetail.case.disputeId === activeCaseSummary.disputeId)
            const caseEvents = sameCaseDetail ? (caseDetail.negotiationEvents || []) : []
            const activeOffers = caseEvents.filter((event) => ['OFFER', 'COUNTEROFFER'].includes(event.event_type))
            const activeComms = caseEvents.filter((event) => event.event_type === 'COMMUNICATION')
            const latestProviderOffer = [...activeOffers].reverse().find((event) => event.party === 'PROVIDER')
            const latestPayerOffer = [...activeOffers].reverse().find((event) => event.party === 'PAYER')
            const caseActions = sameCaseDetail ? (caseDetail.allowedActions || []) : []
            const crmStep = !activeCaseSummary ? 1
              : ['DETERMINATION_RECORDED', 'CLOSED'].includes(activeCaseSummary.idrStatus) || activeCaseSummary.paymentStatus === 'COMPLETED' ? 7
                : ['EOB_SUBMITTED', 'SUBMITTED'].includes(activeCaseSummary.idrStatus) ? 6
                  : ['IDR_SELECTION', 'AUTHORIZED'].includes(activeCaseSummary.idrStatus) ? 5
                    : ['READINESS_PENDING', 'READY_FOR_AUTHORIZATION', 'ASSESSMENT_PENDING'].includes(activeCaseSummary.idrStatus) || activeCaseSummary.negotiationStatus === 'FAILED' ? 4
                      : ['OPEN', 'COUNTEROFFER_PENDING'].includes(activeCaseSummary.negotiationStatus) ? 2
                        : activeCaseSummary.negotiationStatus === 'AGREEMENT_REACHED' ? 7
                          : 1
            const CRM_STEPS = [
              { id: 1, label: 'Case Review' },
              { id: 2, label: 'Negotiation' },
              { id: 3, label: '30-Day Tracking' },
              { id: 4, label: 'IDR Readiness' },
              { id: 5, label: 'IDR Selection (4 Days)' },
              { id: 6, label: 'EOB Submission' },
              { id: 7, label: 'Judgment & Payment' },
            ]
            const billedVal = activeClaimObj?.total_billed ?? activeCaseSummary?.billedAmount
            const allowedVal = activePayObj?.allowed_amount ?? activePayObj?.amount ?? activeCaseSummary?.allowedAmount
            const paidVal = activePayObj?.amount ?? activeCaseSummary?.paidAmount
            const disputedVal = activeCaseSummary?.amount ?? activeDisputeObj?.amount
            return (
            <>
              <ol className="wf-stepper" aria-label="Payer CRM negotiation and IDR workflow">
                {CRM_STEPS.map((step) => (
                  <li key={step.id} className={`wf-step ${step.id < crmStep ? 'done' : step.id === crmStep ? 'active' : ''}`}>
                    <span className="wf-step-circle">{step.id < crmStep ? '✓' : step.id}</span>
                    <span className="wf-step-label">{step.label}</span>
                  </li>
                ))}
              </ol>

              {activeCaseSummary ? (
                <>
                  <div className="wf-three-grid">
                    <article className="wf-card">
                      <h3>Dispute Overview</h3>
                      <div className="wf-kv-list">
                        <div className="wf-kv-row"><span>Dispute ID</span><strong>{activeCaseSummary.disputeId}</strong></div>
                        <div className="wf-kv-row"><span>Claim ID</span><strong>{activeCaseSummary.claimId}</strong></div>
                        <div className="wf-kv-row"><span>Provider</span><strong>{activeCaseSummary.provider}</strong></div>
                        <div className="wf-kv-row"><span>Billed Amount</span><strong>{billedVal !== undefined ? `$${Number(billedVal).toFixed(2)}` : '—'}</strong></div>
                        <div className="wf-kv-row"><span>Allowed Amount</span><strong>{allowedVal !== undefined ? `$${Number(allowedVal).toFixed(2)}` : '—'}</strong></div>
                        <div className="wf-kv-row"><span>Paid Amount</span><strong>{paidVal !== undefined ? `$${Number(paidVal).toFixed(2)}` : '—'}</strong></div>
                        <div className="wf-kv-row highlight"><span>Disputed Amount</span><strong>{disputedVal !== undefined ? `$${Number(disputedVal).toFixed(2)}` : '—'}</strong></div>
                        <div className="wf-kv-row"><span>Status</span><Status value={activeCaseSummary.negotiationStatus} /></div>
                      </div>
                    </article>

                    <article className="wf-card">
                      <h3>Negotiation – Exchange of Amounts (Bidding)</h3>
                      {activeOffers.length ? (
                        <table className="data-table">
                          <thead><tr><th>Round</th><th>Proposed By</th><th>Proposed Amount</th><th>Response</th><th>Date</th></tr></thead>
                          <tbody>
                            {activeOffers.map((offer, idx) => (
                              <tr key={offer.id || idx}>
                                <td>{idx + 1}</td>
                                <td>{offer.party || 'Payer'}</td>
                                <td><strong>${Number(offer.amount || 0).toFixed(2)}</strong></td>
                                <td><Status value={(offer.decision || offer.event_type || 'PENDING').replaceAll('_', ' ')} /></td>
                                <td>{formatShortTimestamp(offer.created_at)}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      ) : (
                        <p className="lc-muted" style={{ margin: 0 }}>
                          {activeCaseSummary.lastPayerOffer || activeCaseSummary.lastProviderOffer || latestPayerOffer || latestProviderOffer
                            ? `Last Payer Offer: $${latestPayerOffer?.amount || activeCaseSummary.lastPayerOffer || '—'} · Last Provider Counteroffer: $${latestProviderOffer?.amount || activeCaseSummary.lastProviderOffer || '—'}`
                            : 'Select a case or open the Negotiation Workspace below to record offers and counteroffers.'}
                        </p>
                      )}
                      <div style={{ display: 'flex', gap: '.65rem', marginTop: 'auto', flexWrap: 'wrap' }}>
                        {latestProviderOffer && caseActions.includes('ACCEPT_OFFER') ? (
                          <button type="button" className="lc-button login-turquoise-btn" onClick={() => { setRequestedOfferAction('ACCEPT'); setNegotiationTab('offers'); selectCase(activeCaseSummary.disputeId, false) }}>
                            Accept ${latestProviderOffer.amount}
                          </button>
                        ) : null}
                        {latestProviderOffer && caseActions.includes('REJECT_OFFER') ? (
                          <button type="button" className="lc-button secondary" onClick={() => { setRequestedOfferAction('REJECT'); setNegotiationTab('offers'); selectCase(activeCaseSummary.disputeId, false) }}>
                            Reject Offer
                          </button>
                        ) : null}
                        {caseActions.includes('SUBMIT_PAYER_OFFER') ? (
                          <button type="button" className="lc-button secondary" onClick={() => { setRequestedOfferAction(latestProviderOffer ? 'PAYER_COUNTEROFFER' : 'PAYER_OFFER'); setNegotiationTab('offers'); selectCase(activeCaseSummary.disputeId, false) }}>
                            {latestProviderOffer ? 'Make Counteroffer' : 'Make Offer'}
                          </button>
                        ) : null}
                      </div>
                    </article>

                    <article className="wf-card">
                      <h3>Timeline &amp; Next Steps</h3>
                      <ul className="wf-timeline">
                        <li className={`wf-timeline-item ${activeCaseSummary.negotiationStartedAt ? 'done' : ''}`}><span className="wf-timeline-dot">{activeCaseSummary.negotiationStartedAt ? '✓' : ''}</span><div><strong>Negotiation Started</strong><div className="lc-muted">{activeCaseSummary.negotiationStartedAt ? formatShortTimestamp(activeCaseSummary.negotiationStartedAt) : 'Awaiting case review'}</div></div></li>
                        <li className={`wf-timeline-item ${['OPEN', 'COUNTEROFFER_PENDING'].includes(activeCaseSummary.negotiationStatus) ? 'active' : activeCaseSummary.negotiationCompletedAt ? 'done' : ''}`}><span className="wf-timeline-dot">{activeCaseSummary.negotiationCompletedAt ? '✓' : ''}</span><div><strong>30-Day Tracking</strong><div className="lc-muted">{deadlineSummary(activeCaseSummary.negotiationDeadlineAt, 'Negotiation deadline')}</div></div></li>
                        <li className={`wf-timeline-item ${crmStep === 4 ? 'active' : crmStep > 4 ? 'done' : ''}`}><span className="wf-timeline-dot">{crmStep > 4 ? '✓' : ''}</span><div><strong>IDR Readiness</strong><div className="lc-muted">{activeCaseSummary.idrStatus || 'Starts if no agreement'}</div></div></li>
                        <li className={`wf-timeline-item ${crmStep === 5 ? 'active' : crmStep > 5 ? 'done' : ''}`}><span className="wf-timeline-dot">{activeCaseSummary.idrSelectedEntity ? '✓' : ''}</span><div><strong>IDR Selection · 4 Days</strong><div className="lc-muted">{activeCaseSummary.idrSelectedEntity || deadlineSummary(activeCaseSummary.idrSelectionDeadlineAt, 'Selection deadline')}</div></div></li>
                        <li className={`wf-timeline-item ${crmStep === 6 ? 'active' : crmStep > 6 ? 'done' : ''}`}><span className="wf-timeline-dot">{activeCaseSummary.eobSubmissionStatus === 'SUBMITTED' ? '✓' : ''}</span><div><strong>EOB Submission to IDR</strong><div className="lc-muted">{activeCaseSummary.eobSubmissionStatus === 'SUBMITTED' ? `Submitted ${formatShortTimestamp(activeCaseSummary.eobSubmittedAt)}` : 'Awaiting EOB submission'}</div></div></li>
                        <li className={`wf-timeline-item ${crmStep >= 7 ? 'active' : ''}`}><span className="wf-timeline-dot">{activeCaseSummary.paymentStatus === 'COMPLETED' ? '✓' : ''}</span><div><strong>IDR Judgment &amp; Payment</strong><div className="lc-muted">{activeCaseSummary.paymentStatus === 'COMPLETED' ? `Paid $${activeCaseSummary.paymentAmount} · ${activeCaseSummary.paymentReference}` : activeCaseSummary.idrDeterminationOutcome || 'Pending determination and payment'}</div></div></li>
                      </ul>
                    </article>
                  </div>

                  <div className="wf-bottom-grid">
                    <article className="wf-card">
                      <h3>Provider Notifications</h3>
                      <p className="lc-muted" style={{ margin: 0 }}>
                        {activeComms[0]?.message || (activeCaseSummary.negotiationStatus === 'COUNTEROFFER_PENDING' ? 'Provider submitted counteroffer / response for review.' : 'No new provider alerts for this case.')}
                      </p>
                    </article>
                    <article className="wf-card">
                      <h3>IDR Readiness</h3>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 'auto' }}>
                        <span>Status: <Status value={activeCaseSummary.idrStatus || 'NOT_REQUIRED'} /></span>
                        <button type="button" className="lc-button secondary" onClick={() => { setIdrTab('prep'); switchPage('IDR'); selectCase(activeCaseSummary.disputeId, false) }}>Prepare for IDR</button>
                      </div>
                    </article>
                    <article className="wf-card">
                      <h3>EOB &amp; Final Payment</h3>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 'auto' }}>
                        <span>Payment: <Status value={activeCaseSummary.paymentStatus || 'NOT_APPLICABLE'} /></span>
                        <button type="button" className="lc-button secondary" onClick={() => { setIdrTab('payment'); switchPage('IDR'); selectCase(activeCaseSummary.disputeId, false) }}>Review Payment</button>
                      </div>
                    </article>
                  </div>
                </>
              ) : null}

              <article className="lc-panel">
                <div className="lc-panel-head">
                  <div>
                    <h2>Negotiation · Strategy &amp; Bilateral Offers</h2>
                    <p className="lc-muted" style={{ margin: 0 }}>Manage open negotiations, payer offers, provider counteroffers, and settlements.</p>
                  </div>
                  <input placeholder="Search Dispute ID or Provider" value={query} onChange={(e) => setQuery(e.target.value)} style={{ maxWidth: '280px' }} />
                </div>
                <div className="lc-filter-pills" role="group" aria-label="Negotiation filters">
                  {[
                    ['ALL', 'All Negotiations'],
                    ['IN_NEGOTIATION', 'In Negotiation'],
                    ['AWAITING_RESPONSE', 'Awaiting Response'],
                    ['CLOSED', 'Closed'],
                  ].map(([key, label]) => (
                    <button key={key} type="button" className={`lc-pill-btn ${negotiationFilter === key ? 'active' : ''}`} onClick={() => setNegotiationFilter(key)}>
                      {label}
                    </button>
                  ))}
                </div>
                <DataTable
                  headers={['Dispute ID', 'Provider', 'Last Payer Offer', 'Last Provider Counteroffer', 'Status', 'Action']}
                  rows={cases
                    .filter((item) => {
                      const matchesQuery = `${item.disputeId} ${item.claimId} ${item.provider}`.toLowerCase().includes(query.toLowerCase())
                      if (!matchesQuery) return false
                      if (negotiationFilter === 'IN_NEGOTIATION') return ['OPEN', 'COUNTEROFFER_PENDING'].includes(item.negotiationStatus)
                      if (negotiationFilter === 'AWAITING_RESPONSE') return item.negotiationStatus === 'COUNTEROFFER_PENDING'
                      if (negotiationFilter === 'CLOSED') return ['AGREEMENT_REACHED', 'CLOSED'].includes(item.negotiationStatus)
                      return true
                    })
                    .map((item) => (
                      <tr key={item.disputeId} className={caseDetail?.case?.disputeId === item.disputeId ? 'selected' : ''} onClick={() => { setNegotiationTab('offers'); selectCase(item.disputeId, false) }}>
                        <td><strong>{item.disputeId}</strong></td>
                        <td>{item.provider}</td>
                        <td>{item.lastPayerOffer ? `$${item.lastPayerOffer}` : '—'}</td>
                        <td>{item.lastProviderOffer ? `$${item.lastProviderOffer}` : '—'}</td>
                        <td><Status value={item.negotiationStatus} /></td>
                        <td>
                          <button type="button" className="lc-button secondary" onClick={(e) => { e.stopPropagation(); setNegotiationTab('offers'); selectCase(item.disputeId, false) }}>
                            View
                          </button>
                        </td>
                      </tr>
                    ))}
                />
              </article>

              <Drawer
                open={Boolean(selectedDispute)}
                title={selectedDispute ? `Negotiation Workspace · ${selectedDispute.id}` : 'Negotiation Workspace'}
                subtitle={selectedDispute ? `Provider: ${selectedDispute.provider} · Negotiation Strategy & Offer Management` : ''}
                onClose={() => setSelectedDispute(null)}
              >
                {selectedDispute ? (
                  <>
                    <EndToEndWorkflowBar
                      claimObj={claims.find((c) => c.id === selectedDispute.claimRecordId) || null}
                      disputeObj={selectedDispute}
                      caseObj={caseDetail?.case || cases.find((c) => c.disputeId === selectedDispute.id) || null}
                      workflowResult={workflowResult}
                      review={review}
                      onSelectStage={(target) => switchPage(target)}
                    />
                    <div className="lc-subtabs" role="tablist" aria-label="Negotiation detail tabs">
                      {[['offers', 'Offer History'], ['discussion', 'Discussion'], ['documents', 'Documents']].map(([id, label]) => (
                        <button key={id} type="button" role="tab" aria-selected={negotiationTab === id} className={`lc-subtab ${negotiationTab === id ? 'active' : ''}`} onClick={() => setNegotiationTab(id)}>
                          {label}
                        </button>
                      ))}
                    </div>
                    {negotiationTab === 'documents' ? (
                      <article className="lc-panel">
                        <h3>Negotiation Strategy &amp; Supporting Documents</h3>
                        {workflowResult ? <pre className="lc-json">{JSON.stringify(workflowResult.agent_results?.['PY-15'] || workflowResult, null, 2)}</pre> : <p className="lc-muted">No Pre-IDR documents loaded.</p>}
                      </article>
                    ) : (
                      <NegotiationWorkspace
                        caseDetail={caseDetail}
                        busy={busy}
                        initialOfferAction={requestedOfferAction}
                        onSyncHandoff={(id) => runWorkspaceMutation(() => syncCrmCaseHandoff(token, id), 'Pre-IDR handoff synchronized.')}
                        onOpenNegotiation={(id, reason) => runWorkspaceMutation(() => openCaseNegotiation(token, id, reason), 'Open negotiation initiated.')}
                        onSubmitOffer={submitNegotiationOffer}
                        onRecordCommunication={(id, payload) => runWorkspaceMutation(() => recordNegotiationCommunication(token, id, payload), 'Negotiation communication logged.')}
                        onFailNegotiation={(id, reason) => runWorkspaceMutation(() => failCaseNegotiation(token, id, reason), 'Negotiation marked failed; moved to IDR Management.')}
                        onRecordSettlement={(id, payload) => runWorkspaceMutation(() => recordCaseSettlement(token, id, payload), 'Settlement approved and recorded.')}
                        onFulfillSettlement={(id, payload) => runWorkspaceMutation(() => fulfillCaseSettlement(token, id, payload), 'Settlement fulfillment recorded.')}
                        onAuthorizeIdr={(id, payload) => runWorkspaceMutation(() => authorizeCaseIdr(token, id, payload), 'Human IDR authorization recorded.')}
                        onSubmitIdr={(id, payload) => runWorkspaceMutation(() => submitCaseIdr(token, id, payload), 'IDR submission recorded.')}
                        onRecordIdrOutcome={(id, payload) => runWorkspaceMutation(() => recordCaseIdrOutcome(token, id, payload), 'IDR determination outcome recorded.')}
                        onSelectIdrEntity={(id, payload) => runWorkspaceMutation(() => selectCaseIdrEntity(token, id, payload), 'IDR entity selection recorded.')}
                        onSubmitIdrEob={(id, payload) => runWorkspaceMutation(() => submitCaseIdrEob(token, id, payload), 'EOB submission recorded.')}
                        onProcessPayment={(id, payload) => runWorkspaceMutation(() => processCrmCasePayment(token, id, payload), 'Final payment and remittance recorded.')}
                        onCloseCase={(id, notes) => runWorkspaceMutation(() => closeCrmCase(token, id, notes), 'Dispute case closed.')}
                        onReviewAction={hasPermission('workflow:review') ? handleWorkspaceReview : null}
                      />
                    )}
                  </>
                ) : null}
              </Drawer>
            </>
            )
          })() : null}

          {token && activePage === 'IDR' ? (
            <>
              <article className="lc-panel">
                <div className="lc-panel-head">
                  <div>
                    <h2>IDR Preparation &amp; Determination</h2>
                    <p className="lc-muted" style={{ margin: 0 }}>Track IDR readiness, mandatory human authorization, determination outcomes, and payment fulfillment. Records are tracked in CRM and do not directly submit to the official CMS IDR Gateway.</p>
                  </div>
                  <input placeholder="Search Dispute ID or Provider" value={query} onChange={(e) => setQuery(e.target.value)} style={{ maxWidth: '280px' }} />
                </div>
                <div className="lc-filter-pills" role="group" aria-label="IDR filters">
                  {[
                    ['ALL', 'All IDR Cases'],
                    ['IN_REVIEW', 'In Review'],
                    ['DETERMINED', 'Determined'],
                    ['PAYMENT_PENDING', 'Payment Pending'],
                  ].map(([key, label]) => (
                    <button key={key} type="button" className={`lc-pill-btn ${idrFilter === key ? 'active' : ''}`} onClick={() => setIdrFilter(key)}>
                      {label}
                    </button>
                  ))}
                </div>
                <DataTable
                  headers={['Dispute ID', 'Provider', 'Determination Amount', 'Next Step', 'Status', 'Action']}
                  rows={cases
                    .filter((item) => {
                      const matchesQuery = `${item.disputeId} ${item.claimId} ${item.provider}`.toLowerCase().includes(query.toLowerCase())
                      if (!matchesQuery) return false
                      if (idrFilter === 'IN_REVIEW') return ['ASSESSMENT_PENDING', 'AUTHORIZED', 'SUBMITTED'].includes(item.idrStatus)
                      if (idrFilter === 'DETERMINED') return item.idrStatus === 'DETERMINATION_RECORDED'
                      if (idrFilter === 'PAYMENT_PENDING') return item.negotiationStatus === 'AGREEMENT_REACHED' && item.settlementFulfillmentStatus !== 'FULFILLED'
                      return true
                    })
                    .map((item) => (
                      <tr key={item.disputeId} className={caseDetail?.case?.disputeId === item.disputeId ? 'selected' : ''} onClick={() => { setIdrTab('overview'); selectCase(item.disputeId, false) }}>
                        <td><strong>{item.disputeId}</strong></td>
                        <td>{item.provider}</td>
                        <td>{item.idrDeterminationAmount ? `$${item.idrDeterminationAmount}` : (item.settlementAmount ? `$${item.settlementAmount}` : '—')}</td>
                        <td>{item.idrStatus === 'NOT_STARTED' ? 'Monitor / Escalate if unresolved' : item.idrStatus === 'DETERMINATION_RECORDED' ? 'Record fulfillment & close' : 'Review & Authorize'}</td>
                        <td><Status value={item.idrStatus} /></td>
                        <td>
                          <button type="button" className="lc-button secondary" onClick={(e) => { e.stopPropagation(); setIdrTab('overview'); selectCase(item.disputeId, false) }}>
                            View
                          </button>
                        </td>
                      </tr>
                    ))}
                />
              </article>

              <Drawer
                open={Boolean(selectedDispute)}
                title={selectedDispute ? `IDR Detail · ${selectedDispute.id}` : 'IDR Detail'}
                subtitle={selectedDispute ? `Provider: ${selectedDispute.provider} · IDR Readiness & Human Approval Gate` : ''}
                onClose={() => setSelectedDispute(null)}
              >
                {selectedDispute ? (
                  <>
                    <EndToEndWorkflowBar
                      claimObj={claims.find((c) => c.id === selectedDispute.claimRecordId) || null}
                      disputeObj={selectedDispute}
                      caseObj={caseDetail?.case || cases.find((c) => c.disputeId === selectedDispute.id) || null}
                      workflowResult={workflowResult}
                      review={review}
                      onSelectStage={(target) => switchPage(target)}
                    />
                    <div className="lc-subtabs" role="tablist" aria-label="IDR detail tabs">
                      {[['overview', 'Overview'], ['prep', 'IDR Preparation'], ['determination', 'Determination'], ['payment', 'Payment']].map(([id, label]) => (
                        <button key={id} type="button" role="tab" aria-selected={idrTab === id} className={`lc-subtab ${idrTab === id ? 'active' : ''}`} onClick={() => setIdrTab(id)}>
                          {label}
                        </button>
                      ))}
                    </div>
                    {idrTab === 'overview' ? (() => {
                      const cObj = caseDetail?.case || cases.find((c) => c.disputeId === selectedDispute.id) || null
                      return (
                        <article className="lc-panel">
                          <div className="lc-three-col">
                            <div className="lc-subcard">
                              <h3>Key Details</h3>
                              <p className="lc-muted">Provider: <strong>{selectedDispute.provider}</strong></p>
                              <p className="lc-muted">Claim ID: <strong>{selectedDispute.claimId}</strong></p>
                              <p className="lc-muted">Dispute Amount: <strong>{cObj?.amount || selectedDispute.amount ? `$${cObj?.amount ?? selectedDispute.amount}` : '—'}</strong></p>
                              <p className="lc-muted">Current Status: <Status value={cObj?.idrStatus || 'NOT_STARTED'} /></p>
                            </div>
                            <div className="lc-subcard">
                              <h3>IDR Preparation Status</h3>
                              <div className="lc-checklist">
                                {[
                                  { label: 'IDR Packaging', done: Boolean(selectedDispute.workflowId) },
                                  { label: 'IDR Readiness', done: selectedDispute.workflowStatus === 'COMPLETED' },
                                  { label: 'IDR Submission', done: ['SUBMITTED', 'DETERMINATION_RECORDED', 'CLOSED'].includes(cObj?.idrStatus) },
                                  { label: 'Determination', done: ['DETERMINATION_RECORDED', 'CLOSED'].includes(cObj?.idrStatus) },
                                ].map((step) => (
                                  <div className="lc-check-item" key={step.label}>
                                    <span className="lc-check-left">
                                      <span className={`lc-check-badge ${step.done ? 'done' : 'pending'}`}>{step.done ? '✓' : '•'}</span>
                                      {step.label}
                                    </span>
                                    <Status value={step.done ? 'COMPLETED' : 'PENDING'} />
                                  </div>
                                ))}
                              </div>
                            </div>
                            <div className="lc-subcard">
                              <h3>Determination</h3>
                              <p className="lc-muted">Amount: <strong>{cObj?.idrDeterminationAmount ? `$${cObj.idrDeterminationAmount}` : 'Pending'}</strong></p>
                              <p className="lc-muted">Decision: <strong>{cObj?.idrOutcome || 'Awaiting determination'}</strong></p>
                              <p className="lc-muted">Notes: {cObj?.idrDeterminationNotes || '—'}</p>
                            </div>
                          </div>
                        </article>
                      )
                    })() : null}
                    {idrTab === 'prep' && workflowResult ? (
                      <article className="lc-panel">
                        <h3>IDR Package Readiness</h3>
                        <pre className="lc-json">{JSON.stringify(workflowResult.agent_results?.['PY-16'] || workflowResult, null, 2)}</pre>
                      </article>
                    ) : null}
                    <NegotiationWorkspace
                      caseDetail={caseDetail}
                      busy={busy}
                      initialOfferAction={requestedOfferAction}
                      onSyncHandoff={(id) => runWorkspaceMutation(() => syncCrmCaseHandoff(token, id), 'Pre-IDR handoff synchronized.')}
                      onOpenNegotiation={(id, reason) => runWorkspaceMutation(() => openCaseNegotiation(token, id, reason), 'Open negotiation initiated.')}
                      onSubmitOffer={submitNegotiationOffer}
                      onRecordCommunication={(id, payload) => runWorkspaceMutation(() => recordNegotiationCommunication(token, id, payload), 'Negotiation communication logged.')}
                      onFailNegotiation={(id, reason) => runWorkspaceMutation(() => failCaseNegotiation(token, id, reason), 'Negotiation marked failed; moved to IDR Management.')}
                      onRecordSettlement={(id, payload) => runWorkspaceMutation(() => recordCaseSettlement(token, id, payload), 'Settlement approved and recorded.')}
                      onFulfillSettlement={(id, payload) => runWorkspaceMutation(() => fulfillCaseSettlement(token, id, payload), 'Settlement fulfillment recorded.')}
                      onAuthorizeIdr={(id, payload) => runWorkspaceMutation(() => authorizeCaseIdr(token, id, payload), 'Human IDR authorization recorded.')}
                      onSubmitIdr={(id, payload) => runWorkspaceMutation(() => submitCaseIdr(token, id, payload), 'IDR submission recorded.')}
                      onRecordIdrOutcome={(id, payload) => runWorkspaceMutation(() => recordCaseIdrOutcome(token, id, payload), 'IDR determination outcome recorded.')}
                      onSelectIdrEntity={(id, payload) => runWorkspaceMutation(() => selectCaseIdrEntity(token, id, payload), 'IDR entity selection recorded.')}
                      onSubmitIdrEob={(id, payload) => runWorkspaceMutation(() => submitCaseIdrEob(token, id, payload), 'EOB submission recorded.')}
                      onProcessPayment={(id, payload) => runWorkspaceMutation(() => processCrmCasePayment(token, id, payload), 'Final payment and remittance recorded.')}
                      onCloseCase={(id, notes) => runWorkspaceMutation(() => closeCrmCase(token, id, notes), 'Dispute case closed.')}
                      onReviewAction={hasPermission('workflow:review') ? handleWorkspaceReview : null}
                    />
                  </>
                ) : null}
              </Drawer>
            </>
          ) : null}

          {token && activePage === 'Notifications' ? (
            <article className="lc-panel">
              <div className="lc-panel-head">
                <div>
                  <h2>Provider Notifications &amp; Deadline Alerts</h2>
                  <p className="lc-muted" style={{ margin: 0 }}>Track provider updates, approaching 30-day negotiation / 4-day IDR selection deadlines, and acknowledgements.</p>
                </div>
                <button
                  type="button"
                  className="lc-button secondary"
                  disabled={busy}
                  onClick={async () => {
                    setBusy(true); setError('')
                    try {
                      const res = await evaluateCrmDeadlines(token)
                      await refreshAll(token)
                      setNotice(`Deadlines evaluated: ${res.checked} cases checked, ${res.notifications_created} new alerts.`)
                    } catch (err) { setError(errorMessage(err)) }
                    finally { setBusy(false) }
                  }}
                >
                  Evaluate Deadlines
                </button>
              </div>
              {notifications.length ? (
                <DataTable
                  headers={['Dispute ID', 'Type', 'Title', 'Message', 'Status', 'Created', 'Action']}
                  rows={notifications.map((n) => (
                    <tr key={n.id}>
                      <td><strong>{n.disputeId}</strong></td>
                      <td>{n.notificationType}</td>
                      <td>{n.title}</td>
                      <td>{n.message}</td>
                      <td><Status value={n.status} /></td>
                      <td>{formatShortTimestamp(n.createdAt)}</td>
                      <td>
                        {n.status === 'UNREAD' && hasPermission('workflow:review') ? (
                          <button
                            type="button"
                            className="lc-button secondary"
                            disabled={busy}
                            onClick={async () => {
                              setBusy(true)
                              try {
                                await acknowledgeCrmNotification(token, n.id)
                                await refreshAll(token)
                              } catch (err) { setError(errorMessage(err)) }
                              finally { setBusy(false) }
                            }}
                          >
                            Acknowledge
                          </button>
                        ) : <span className="lc-muted">{n.acknowledgedBy || '—'}</span>}
                      </td>
                    </tr>
                  ))}
                />
              ) : (
                <DataTable
                  headers={['Dispute ID', 'Claim ID', 'Provider', 'Negotiation Status', 'IDR Status', 'Updated', 'Action']}
                  rows={cases.map((item) => (
                    <tr key={item.disputeId} onClick={() => { setNegotiationTab('discussion'); selectCase(item.disputeId, false); switchPage('Negotiation') }}>
                      <td><strong>{item.disputeId}</strong></td>
                      <td>{item.claimId}</td>
                      <td>{item.provider}</td>
                      <td><Status value={item.negotiationStatus} /></td>
                      <td><Status value={item.idrStatus} /></td>
                      <td>{formatShortTimestamp(item.handoffUpdatedAt)}</td>
                      <td><button type="button" className="lc-button secondary">Open Thread</button></td>
                    </tr>
                  ))}
                />
              )}
            </article>
          ) : null}

          {token && activePage === 'Payments' ? (
            <div className="lc-two-col">
              <article className="lc-panel">
                <h2>Settlement &amp; IDR Payment Fulfillment</h2>
                <DataTable
                  headers={['Dispute ID', 'Provider', 'Settlement Amount', 'Fulfillment', 'Case Status', 'Action']}
                  rows={cases.map((item) => (
                    <tr key={item.disputeId} onClick={() => { selectCase(item.disputeId, false); switchPage('Negotiation') }}>
                      <td><strong>{item.disputeId}</strong></td>
                      <td>{item.provider}</td>
                      <td>{item.settlementAmount ? `$${item.settlementAmount}` : '—'}</td>
                      <td><Status value={item.fulfillmentStatus || 'NOT_APPLICABLE'} /></td>
                      <td><Status value={item.negotiationStatus} /></td>
                      <td><button type="button" className="lc-button secondary">Manage</button></td>
                    </tr>
                  ))}
                />
              </article>
              <article className="lc-panel">
                <h2>Processed Payments &amp; EOB / Remittances</h2>
                <DataTable
                  headers={['Claim ID', 'Amount Paid', 'Status', 'Remittance']}
                  rows={payments.map((p) => {
                    const rem = remittances.find((r) => r.claim_id === p.claim_id)
                    return (
                      <tr key={p.id}>
                        <td><strong>{p.claim_number || p.claim_id}</strong></td>
                        <td>${Number(p.amount || 0).toFixed(2)}</td>
                        <td><Status value={p.status || 'RECORDED'} /></td>
                        <td>{rem ? 'EOB Generated' : 'Pending'}</td>
                      </tr>
                    )
                  })}
                />
              </article>
            </div>
          ) : null}

          {token && activePage === 'Reports' ? <>
            <div className="lc-metrics" style={{ gridTemplateColumns: 'repeat(5, minmax(0, 1fr))' }}>
              {[
                { label: 'Handed-Over Cases', value: cases.length, onClick: () => { setDisputeFilter('ALL'); switchPage('Disputes') } },
                { label: 'Active Disputes', value: openDisputesCount, onClick: () => { setDisputeFilter('ALL'); switchPage('Disputes') } },
                { label: 'In Negotiation', value: inNegotiationCount, onClick: () => { setNegotiationFilter('IN_NEGOTIATION'); switchPage('Negotiation') } },
                { label: 'In IDR', value: inIdrCount, onClick: () => { setIdrFilter('ALL'); switchPage('IDR') } },
                { label: 'Completed Resolutions', value: completedResolutionsCount, onClick: () => { setIdrFilter('ALL'); switchPage('Payments') } },
              ].map((m) => (
                <button type="button" className="lc-metric clickable" key={m.label} onClick={m.onClick}>
                  <span>{m.label}</span>
                  <strong>{m.value ?? '—'}</strong>
                  <small>Drill down →</small>
                </button>
              ))}
            </div>
            <div className="lc-two-col">
              <article className="lc-panel">
                <h2>Negotiation &amp; IDR Outcome Summary</h2>
                <p className="lc-muted" style={{ margin: '0 0 0.75rem' }}>Click any row to drill down into matching cases.</p>
                <DataTable
                  headers={['Pipeline Metric', 'Count']}
                  rows={[
                    { metric: 'Total CRM Dispute Cases', count: cases.length, page: 'Disputes' },
                    { metric: 'Open / Counteroffer Negotiations', count: cases.filter((c) => ['OPEN', 'COUNTEROFFER_PENDING'].includes(c.negotiationStatus)).length, page: 'Negotiation' },
                    { metric: 'Agreed Settlements (Incl. Fulfilled)', count: cases.filter((c) => c.negotiationStatus === 'AGREEMENT_REACHED').length, page: 'Negotiation' },
                    { metric: 'IDR Escalated Cases', count: cases.filter((c) => ['AUTHORIZED', 'SUBMITTED', 'DETERMINATION_RECORDED', 'CLOSED'].includes(c.idrStatus)).length, page: 'IDR' },
                    { metric: 'Closed Cases', count: cases.filter((c) => c.negotiationStatus === 'CLOSED').length, page: 'IDR' },
                  ].map((row) => (
                    <tr key={row.metric} onClick={() => switchPage(row.page)}>
                      <td>{row.metric}</td><td><strong>{row.count}</strong></td>
                    </tr>
                  ))}
                />
              </article>
              <article className="lc-panel">
                <h2>Claims &amp; Payment Summary</h2>
                <p className="lc-muted" style={{ margin: '0 0 0.75rem' }}>Click any row to drill down into Claims or Underpayment Analysis.</p>
                <DataTable
                  headers={['Claims Metric', 'Count']}
                  rows={[
                    { metric: 'Validated Claims', count: dashboard?.validated ?? 0, view: 'PROCESSING' },
                    { metric: 'Adjudicated Claims', count: dashboard?.adjudicated ?? 0, view: 'PROCESSING' },
                    { metric: 'Processed Payments', count: dashboard?.simulated_payments ?? payments.length, view: 'ANALYSIS' },
                    { metric: 'Remittances Generated', count: dashboard?.remittances ?? remittances.length, view: 'ANALYSIS' },
                    { metric: 'Provider-Initiated Disputes', count: dashboard?.disputes ?? disputes.length, view: 'PROCESSING' },
                  ].map((row) => (
                    <tr key={row.metric} onClick={() => { setClaimsView(row.view); switchPage('Claims') }}>
                      <td>{row.metric}</td><td><strong>{row.count}</strong></td>
                    </tr>
                  ))}
                />
              </article>
            </div>
          </> : null}
        </section>
      </main>
    </div>
  )
}
