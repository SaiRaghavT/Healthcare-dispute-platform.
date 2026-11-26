import { useEffect, useMemo, useState } from 'react'
import NegotiationWorkspace from '../components/NegotiationWorkspace'
import {
  adjudicateClaim,
  approveTenantRuleConfiguration,
  authorizeCaseIdr,
  closeCrmCase,
  failCaseNegotiation,
  fulfillCaseSettlement,
  getClaim,
  getClaimDashboard,
  getClaimPayments,
  getClaimRemittances,
  getClaims,
  getCrmCaseDetail,
  getCrmCases,
  getCrmDisputes,
  getCurrentActorContext,
  getLlmConfigurationStatus,
  getRuleConfigurationOverview,
  getWorkflowResult,
  getWorkflowReview,
  initiateClaimDispute,
  onboardSyntheticDemoBundle,
  openCaseNegotiation,
  recordCaseIdrOutcome,
  recordCaseSettlement,
  recordNegotiationCommunication,
  recordNegotiationOffer,
  runPreIdrWorkflow,
  saveTenantRuleConfiguration,
  simulateClaimPayment,
  submitCaseIdr,
  submitWorkflowReview,
  submitClaim,
  syncCrmCaseHandoff,
  validateTenantRuleConfiguration,
} from '../services/crmApi'
import { getOidcManager, handleOidcRedirect } from '../services/oidcClient'

const claimStages = ['SUBMITTED', 'VALIDATED', 'ADJUDICATED', 'PAYMENT_PROCESSED', 'REMITTANCE_GENERATED']
const disputeStages = ['INITIATED', 'REGISTERED', 'RECONCILED', 'VALIDATED', 'PRE_IDR_PREPARED', 'HUMAN_REVIEW', 'NEGOTIATION_IDR']
const nav = ['Dashboard', 'Claims', 'Payments', 'Remittance', 'Disputes', 'Negotiation', 'Agent Monitoring', 'Rule Configs', 'Reports']

function errorMessage(error) {
  return error instanceof Error ? error.message : 'The request could not be completed.'
}

function Lifecycle({ stages, active, title }) {
  const index = stages.indexOf(active)
  return (
    <div className="lc-tracker" aria-label={title}>
      {stages.map((stage, position) => (
        <div key={stage} className={`lc-step ${position < index ? 'done' : position === index ? 'current' : ''}`}>
          <span>{position < index ? '✓' : position + 1}</span><small>{stage.replaceAll('_', ' ')}</small>
        </div>
      ))}
    </div>
  )
}

function Status({ value }) {
  const tone = ['FAILED', 'REJECTED', 'EXPIRED', 'INVALID', 'REVOKED'].includes(value) ? 'danger'
    : ['COMPLETED', 'VALIDATED', 'ADJUDICATED', 'REMITTANCE_GENERATED', 'CONFIGURED', 'APPROVED', 'PRODUCTION'].includes(value) ? 'success'
      : ['SIMULATED', 'PENDING_REVIEW', 'PENDING_APPROVAL', 'SYNTHETIC_DEMO', 'DRAFT', 'NOT_YET_EFFECTIVE'].includes(value) ? 'info' : 'neutral'
  return <span className={`lc-status ${tone}`}>{value || 'UNKNOWN'}</span>
}

function DataTable({ headers, rows, empty = 'No records found.', pageSize = 10 }) {
  const [page, setPage] = useState(1)
  const totalPages = Math.max(1, Math.ceil(rows.length / pageSize))
  const safePage = Math.min(page, totalPages)
  const start = (safePage - 1) * pageSize
  const pageRows = rows.slice(start, start + pageSize)
  useEffect(() => {
    if (page > totalPages) setPage(1)
  }, [page, totalPages])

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

export default function ClaimLifecycleCRM() {
  const [tokenDraft, setTokenDraft] = useState('')
  const [token, setToken] = useState('')
  const [oidcReady, setOidcReady] = useState(false)
  const [activePage, setActivePage] = useState('Dashboard')
  const [actorProfile, setActorProfile] = useState(null)
  const [claims, setClaims] = useState([])
  const [payments, setPayments] = useState([])
  const [remittances, setRemittances] = useState([])
  const [disputes, setDisputes] = useState([])
  const [cases, setCases] = useState([])
  const [caseDetail, setCaseDetail] = useState(null)
  const [dashboard, setDashboard] = useState(null)
  const [llmStatus, setLlmStatus] = useState(null)
  const [ruleConfigOverview, setRuleConfigOverview] = useState(null)
  const [selectedId, setSelectedId] = useState('')
  const [selectedClaim, setSelectedClaim] = useState(null)
  const [selectedDispute, setSelectedDispute] = useState(null)
  const [workflowResult, setWorkflowResult] = useState(null)
  const [review, setReview] = useState(null)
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
  const [ruleAgentId, setRuleAgentId] = useState('PY-07')
  const [ruleOrigin, setRuleOrigin] = useState('PRODUCTION')
  const [ruleApprovalStatus, setRuleApprovalStatus] = useState('PENDING_APPROVAL')
  const [ruleAuthority, setRuleAuthority] = useState('')
  const [ruleActivate, setRuleActivate] = useState(false)
  const [rulePayloadDraft, setRulePayloadDraft] = useState('')
  const [ruleValidationResult, setRuleValidationResult] = useState(null)

  const query = screenQueries[activePage] || ''
  const setQuery = (value) => setScreenQueries((prev) => ({ ...prev, [activePage]: value }))
  const hasPermission = (perm) => !actorProfile || (actorProfile.permissions || []).includes(perm)

  const filteredClaims = useMemo(() => {
    const q = (screenQueries.Claims || '').toLowerCase()
    return claims.filter((claim) => {
      const matchesQuery = `${claim.claim_number} ${claim.provider_name} ${claim.member_id}`.toLowerCase().includes(q)
      return matchesQuery && (statusFilter === 'ALL' || claim.status === statusFilter)
    })
  }, [claims, screenQueries.Claims, statusFilter])
  const filteredDisputes = useMemo(() => {
    const q = (screenQueries.Disputes || '').toLowerCase()
    return disputes.filter((dispute) => (
      `${dispute.id} ${dispute.claimId} ${dispute.provider} ${dispute.member}`.toLowerCase().includes(q)
    ))
  }, [disputes, screenQueries.Disputes])
  const filteredPayments = useMemo(() => {
    const q = (screenQueries.Payments || '').toLowerCase()
    return payments.filter((p) => `${p.reference} ${p.claim_id} ${p.claim_number} ${p.status}`.toLowerCase().includes(q))
  }, [payments, screenQueries.Payments])
  const filteredRemittances = useMemo(() => {
    const q = (screenQueries.Remittance || '').toLowerCase()
    return remittances.filter((r) => `${r.claim_id} ${r.claim_number} ${r.payment_id}`.toLowerCase().includes(q))
  }, [remittances, screenQueries.Remittance])

  const refreshAll = async (accessToken) => {
    const [me, claimPage, paymentPage, remitPage, disputePage, casePage, summary, llm, ruleCfg] = await Promise.all([
      getCurrentActorContext(accessToken).catch(() => null),
      getClaims(accessToken), getClaimPayments(accessToken), getClaimRemittances(accessToken),
      getCrmDisputes(accessToken), getCrmCases(accessToken), getClaimDashboard(accessToken), getLlmConfigurationStatus(accessToken),
      getRuleConfigurationOverview(accessToken).catch(() => null),
    ])
    setActorProfile(me)
    setClaims(claimPage.claims)
    setPayments(paymentPage.payments)
    setRemittances(remitPage.remittances)
    setDisputes(disputePage.disputes)
    setCases(casePage.cases || [])
    setDashboard(summary)
    setLlmStatus(llm)
    setRuleConfigOverview(ruleCfg)
    if (!rulePayloadDraft && ruleCfg?.templates?.length) {
      const defaultTpl = ruleCfg.templates.find((item) => item.agent_id === ruleAgentId) || ruleCfg.templates[0]
      if (defaultTpl?.template_payload) {
        setRulePayloadDraft(JSON.stringify(defaultTpl.template_payload, null, 2))
      }
    }
    setSelectedId((current) => claimPage.claims.some((item) => item.id === current) ? current : (claimPage.claims[0]?.id ?? ''))
  }

  useEffect(() => {
    let active = true
    let lastAccessToken = ''
    const acceptUser = (user) => {
      if (!active || !user?.access_token || user.access_token === lastAccessToken) return
      lastAccessToken = user.access_token
      setToken(user.access_token)
      setError('')
      refreshAll(user.access_token).catch((requestError) => setError(errorMessage(requestError)))
    }
    let manager
    getOidcManager().then((oidcManager) => {
      if (!active) return
      manager = oidcManager
      setOidcReady(Boolean(manager))
      if (!manager) return
      manager.events.addUserLoaded(acceptUser)
      manager.events.addSilentRenewError(() => {
        if (active) setError('Your sign-in session could not be renewed. Sign in again to continue.')
      })
      const callbackPending = new URLSearchParams(window.location.search).has('state')
      if (callbackPending) {
        handleOidcRedirect(manager)
          .then(acceptUser)
          .catch((callbackError) => { if (active) setError(errorMessage(callbackError)) })
          .finally(() => window.history.replaceState({}, document.title, window.location.pathname))
      } else {
        manager.getUser().then(acceptUser).catch((loadError) => { if (active) setError(errorMessage(loadError)) })
      }
    }).catch((configError) => { if (active) setError(errorMessage(configError)) })
    return () => {
      active = false
      if (manager) manager.events.removeUserLoaded(acceptUser)
    }
  }, [])

  const signIn = async () => {
    setBusy(true); setError('')
    try {
      const manager = await getOidcManager()
      if (!manager) throw new Error('OIDC sign-in is not configured for this deployment.')
      manager.startSilentRenew()
      await manager.signinRedirect()
    } catch (requestError) { setError(errorMessage(requestError)); setBusy(false) }
  }

  const connect = async (event) => {
    event.preventDefault()
    const candidate = tokenDraft.trim()
    if (!candidate) return setError('Enter an OIDC bearer access token.')
    setBusy(true); setError('')
    try {
      await refreshAll(candidate)
      setToken(candidate)
      setTokenDraft('')
      setNotice('Connected to the authenticated payer API.')
    } catch (requestError) { setError(errorMessage(requestError)) } finally { setBusy(false) }
  }

  const disconnect = () => {
    getOidcManager().then((manager) => {
      manager?.stopSilentRenew()
      return manager?.removeUser()
    }).catch(() => {})
    setToken(''); setTokenDraft(''); setActorProfile(null); setClaims([]); setPayments([]); setRemittances([]); setDisputes([]); setCases([]); setCaseDetail(null)
    setDashboard(null); setLlmStatus(null); setRuleConfigOverview(null); setSelectedId(''); setSelectedClaim(null); setSelectedDispute(null)
    setWorkflowResult(null); setReview(null); setNotice(''); setError('')
  }

  const refresh = async () => {
    if (!token) return
    setBusy(true); setError('')
    try { await refreshAll(token); setNotice('CRM data refreshed from PostgreSQL.') }
    catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const selectClaim = async (claimId) => {
    setSelectedId(claimId); setSelectedDispute(null); setWorkflowResult(null); setReview(null)
    if (!token) return
    setBusy(true)
    try { setSelectedClaim(await getClaim(token, claimId)) }
    catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const selectDispute = async (dispute) => {
    setSelectedDispute(dispute); setSelectedClaim(null); setWorkflowResult(null); setReview(null)
    if (!token || !dispute.workflowId) return
    setBusy(true)
    try {
      const [result, reviewState] = await Promise.all([
        getWorkflowResult(token, dispute.workflowId), getWorkflowReview(token, dispute.workflowId),
      ])
      setWorkflowResult(result); setReview(reviewState)
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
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
      await refreshAll(token); setSelectedId(result.claim_id); setActivePage('Claims')
      setNotice(`Claim ${intake.claim_number} submitted and validated by CL-01.`)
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
      await refreshAll(token); await selectClaim(selectedClaim.claim_id)
      setNotice('CL-02 adjudication and payer payment calculation saved.')
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const simulatePayment = async () => {
    if (!selectedClaim) return
    setBusy(true); setError('')
    try {
      await simulateClaimPayment(token, selectedClaim.claim_id)
      await refreshAll(token); await selectClaim(selectedClaim.claim_id)
      setNotice('CL-03 recorded a simulated payment and generated remittance. No funds were transferred.')
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const initiateDispute = async (event) => {
    event.preventDefault()
    if (!selectedClaim) return
    setBusy(true); setError('')
    try {
      await initiateClaimDispute(token, selectedClaim.claim_id, disputeForm)
      await refreshAll(token); await selectClaim(selectedClaim.claim_id)
      setNotice('Provider dispute initiation registered through PY-01. The claim remains in its own lifecycle.')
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
      await selectClaim(selectedClaim.claim_id)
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

  const selectCase = async (disputeId, switchToTab = false) => {
    if (!token || !disputeId) return
    setBusy(true); setError('')
    try {
      const detail = await getCrmCaseDetail(token, disputeId)
      setCaseDetail(detail)
      if (switchToTab) setActivePage('Negotiation')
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

  const loadRuleTemplateDraft = (agentId) => {
    const tpl = (ruleConfigOverview?.templates || []).find((item) => item.agent_id === agentId)
    setRuleAgentId(agentId)
    setRuleValidationResult(null)
    if (tpl?.template_payload) {
      setRulePayloadDraft(JSON.stringify(tpl.template_payload, null, 2))
      setRuleOrigin(tpl.rule_origin || 'PRODUCTION')
      setRuleApprovalStatus(tpl.approval_status || 'PENDING_APPROVAL')
    }
  }

  const validateRuleDraft = async () => {
    if (!token) return
    setBusy(true); setError('')
    try {
      const parsed = JSON.parse(rulePayloadDraft || '{}')
      const res = await validateTenantRuleConfiguration(token, { agent_id: ruleAgentId, config_payload: parsed })
      setRuleValidationResult(res)
      setNotice(`Validated ${ruleAgentId} payload cleanly (window active: ${String(Boolean(res.effective_window_active))}).`)
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const saveRuleDraft = async (event) => {
    event.preventDefault()
    if (!token) return
    setBusy(true); setError('')
    try {
      const parsed = JSON.parse(rulePayloadDraft || '{}')
      await saveTenantRuleConfiguration(token, ruleAgentId, {
        approval_status: ruleApprovalStatus,
        approving_authority: ruleAuthority.trim() || null,
        rule_origin: ruleOrigin,
        activate: ruleActivate,
        config_payload: parsed,
      })
      await refreshAll(token)
      setNotice(`Saved ${ruleAgentId} rule configuration (${ruleOrigin}, ${ruleApprovalStatus}${ruleActivate ? ', ACTIVATED' : ''}).`)
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const approveAndActivateVersion = async (agentId, ruleVersion, authorityFallback) => {
    if (!token) return
    const authority = (ruleAuthority || authorityFallback || '').trim()
    if (!authority || authority.toUpperCase().startsWith('PENDING')) {
      setError('Enter an explicit named Approving Authority (not PENDING*) before approving & activating.')
      return
    }
    setBusy(true); setError('')
    try {
      await approveTenantRuleConfiguration(token, agentId, {
        rule_version: ruleVersion,
        approving_authority: authority,
        activate: true,
      })
      await refreshAll(token)
      setNotice(`Approved and activated ${agentId} version ${ruleVersion} (${authority}).`)
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const activateDemoSimulationBundle = async () => {
    if (!token) return
    if (!window.confirm('Activate all 10 SYNTHETIC_DEMO rules (PY-05 → PY-16) for this tenant? These rules are explicitly marked non-production.')) return
    setBusy(true); setError('')
    try {
      const res = await onboardSyntheticDemoBundle(token, { activate: true })
      await refreshAll(token)
      setNotice(`Activated ${res.activated_count} SYNTHETIC_DEMO rules (${res.bundle_id}) for end-to-end simulation.`)
    } catch (requestError) { setError(errorMessage(requestError)) }
    finally { setBusy(false) }
  }

  const switchPage = (item) => {
    setActivePage(item)
    setError('')
    setNotice('')
  }

  const claimActiveStage = (claim) => claim.status === 'REMITTANCE_GENERATED' ? 'REMITTANCE_GENERATED'
    : claim.status === 'ADJUDICATED' ? 'ADJUDICATED' : claim.status
  const disputeActiveStage = (dispute) => {
    if (!dispute.workflowId) return 'REGISTERED'
    const status = dispute.agentStatus || {}
    if (['Open Negotiation', 'IDR Management', 'Payment & Closure'].includes(dispute.currentStage)) return 'NEGOTIATION_IDR'
    if (review?.status) return 'HUMAN_REVIEW'
    if (status['PY-04'] === 'COMPLETED') return 'VALIDATED'
    if (status['PY-03'] === 'COMPLETED') return 'RECONCILED'
    if (status['PY-02'] === 'COMPLETED') return 'PRE_IDR_PREPARED'
    return 'REGISTERED'
  }

  return (
    <div className="lc-shell">
      <aside className="lc-sidebar">
        <div className="lc-brand"><span className="lc-mark">H</span><div><strong>Healthcare Disputes</strong><small>Claims &amp; payer operations</small></div></div>
        <nav aria-label="CRM navigation">{nav.map((item) => <button key={item} className={activePage === item ? 'active' : ''} onClick={() => switchPage(item)}>{item}</button>)}</nav>
        <div className="lc-sidebar-foot">Two linked, separate lifecycles<br /><strong>Claims → Remittance</strong><br /><strong>Disputes → Pre-IDR review</strong></div>
      </aside>
      <main className="lc-main">
        <header className="lc-topbar"><div><p className="lc-eyebrow">PAYER CRM</p><h1>{activePage}</h1></div><div className="lc-top-actions">{token ? <>{actorProfile ? <Status value={actorProfile.role} /> : null}<Status value={llmStatus?.status || 'unknown'} /><button className="lc-button secondary" onClick={refresh} disabled={busy}>Refresh</button><button className="lc-button secondary" onClick={disconnect}>Disconnect</button></> : null}</div></header>
        <section className="lc-content">
          {!token ? <article className="lc-panel lc-connect"><h2>Connect to your authorized workspace</h2>{oidcReady ? <><p>Sign in through your organization. Authorization Code with PKCE is used; access and refresh tokens remain in memory.</p><button className="lc-button primary" type="button" onClick={signIn} disabled={busy}>{busy ? 'Redirecting…' : 'Sign in with your organization'}</button></> : <><p>OIDC sign-in is not configured for this deployment. For a controlled local session, enter an already issued bearer access token. It stays in memory and clears on reload.</p><form onSubmit={connect}><label>Bearer access token<input type="password" autoComplete="off" value={tokenDraft} onChange={(event) => setTokenDraft(event.target.value)} /></label><button className="lc-button primary" disabled={busy}>{busy ? 'Connecting…' : 'Connect'}</button></form></>}</article> : null}
          {error ? <div className="lc-alert error" role="alert">{error}</div> : null}
          {notice ? <div className="lc-alert success" role="status">{notice}</div> : null}

          {token && activePage === 'Dashboard' ? <>
            <div className="lc-metrics">{[['Claims', dashboard?.claims], ['Awaiting validation', dashboard?.submitted], ['Awaiting adjudication', dashboard?.validated], ['Simulated payments', dashboard?.simulated_payments], ['Remittances', dashboard?.remittances], ['Disputes', dashboard?.disputes]].map(([label, value]) => <article className="lc-metric" key={label}><span>{label}</span><strong>{value ?? '—'}</strong></article>)}</div>
            <div className="lc-two-col"><article className="lc-panel"><h2>Claim lifecycle</h2><Lifecycle title="Claim lifecycle" stages={claimStages} active={claimActiveStage(claims[0] || {})} /><p>Submit → validate → adjudicate → simulate payment → generate remittance.</p></article><article className="lc-panel"><h2>Dispute lifecycle</h2><Lifecycle title="Dispute lifecycle" stages={disputeStages} active={disputes[0] ? disputeActiveStage(disputes[0]) : 'INITIATED'} /><p>A claim becomes a dispute only after a provider formally initiates one.</p></article></div>
            <article className="lc-panel"><h2>Recent claims</h2><DataTable headers={['Claim', 'Provider', 'Date', 'Billed', 'Status']} rows={claims.slice(0, 6).map((claim) => <tr key={claim.id} onClick={() => { setActivePage('Claims'); selectClaim(claim.id) }}><td>{claim.claim_number}</td><td>{claim.provider_name}</td><td>{claim.service_date}</td><td>${claim.total_billed}</td><td><Status value={claim.status} /></td></tr>)} /></article>
          </> : null}

          {token && activePage === 'Claims' ? <>
            {hasPermission('claim:submit') ? (
              <article className="lc-panel"><h2>Submit a claim</h2><form className="lc-form-grid" onSubmit={submitNewClaim}>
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
              </form></article>
            ) : <p className="lc-muted">Role <code>{actorProfile?.role}</code> has read-only claim access.</p>}
            <article className="lc-panel"><div className="lc-panel-head"><h2>Claims</h2><div className="lc-filters"><input placeholder="Search claim, provider or member" value={query} onChange={(e) => setQuery(e.target.value)} /><select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}><option value="ALL">All statuses</option>{claimStages.map((status) => <option key={status}>{status}</option>)}</select></div></div><DataTable headers={['Claim', 'Provider', 'Member', 'Service date', 'Billed', 'Lifecycle']} rows={filteredClaims.map((claim) => <tr key={claim.id} className={selectedId === claim.id ? 'selected' : ''} onClick={() => selectClaim(claim.id)}><td>{claim.claim_number}</td><td>{claim.provider_name}</td><td>{claim.member_id}</td><td>{claim.service_date}</td><td>${claim.total_billed}</td><td><Status value={claim.status} /></td></tr>)} /></article>
            {selectedClaim ? <article className="lc-panel"><h2>Claim detail · {selectedClaim.claim.claim_number}</h2><Lifecycle title="Claim lifecycle" stages={claimStages} active={claimActiveStage(selectedClaim)} /><p>Provider {selectedClaim.claim.provider_name} · Member {selectedClaim.claim.member_id} · Billed ${selectedClaim.claim_intake_result?.total_billed ?? selectedClaim.claim.lines.reduce((total, line) => total + Number(line.billed_amount), 0).toFixed(2)}</p><p>CL-01 · <Status value={selectedClaim.agent_status?.['CL-01']} />　CL-02 · <Status value={selectedClaim.agent_status?.['CL-02']} />　CL-03 · <Status value={selectedClaim.agent_status?.['CL-03']} /></p>
              {selectedClaim.claim_status === 'VALIDATED' && hasPermission('claim:adjudicate') ? <form className="lc-form-grid compact" onSubmit={runAdjudication}><h3>CL-02 adjudication</h3><label>Allowed amount<input required type="number" min="0" step="0.01" value={adjudication.allowed_amount} onChange={(e) => setAdjudication({ ...adjudication, allowed_amount: e.target.value })} /></label><label>Member responsibility<input required type="number" min="0" step="0.01" value={adjudication.member_responsibility} onChange={(e) => setAdjudication({ ...adjudication, member_responsibility: e.target.value })} /></label><label>Coverage<select value={String(adjudication.covered)} onChange={(e) => setAdjudication({ ...adjudication, covered: e.target.value === 'true' })}><option value="true">Covered</option><option value="false">Not covered</option></select></label>{!adjudication.covered ? <label>Denial code<input required value={adjudication.denial_code} onChange={(e) => setAdjudication({ ...adjudication, denial_code: e.target.value })} /></label> : null}<label>Reviewer note<input value={adjudication.reviewer_note} onChange={(e) => setAdjudication({ ...adjudication, reviewer_note: e.target.value })} /></label><button className="lc-button primary" disabled={busy}>Adjudicate and calculate</button></form> : null}
              {selectedClaim.adjudication_result ? <p>Allowed ${selectedClaim.adjudication_result.total_allowed} · Member ${selectedClaim.adjudication_result.member_responsibility} · Simulated payer amount ${selectedClaim.adjudication_result.payer_amount}</p> : null}
              {selectedClaim.claim_status === 'ADJUDICATED' && hasPermission('claim:payment_simulate') ? <button className="lc-button primary" onClick={simulatePayment} disabled={busy}>Process simulated payment &amp; generate remittance</button> : null}
              {selectedClaim.claim_status === 'REMITTANCE_GENERATED' && !selectedClaim.dispute_id && hasPermission('claim:dispute_initiate') ? <form className="lc-form-grid compact" onSubmit={initiateDispute}><h3>Provider dispute initiation</h3><label className="lc-check"><input type="checkbox" required checked={disputeForm.provider_formally_initiates} onChange={(e) => setDisputeForm({ ...disputeForm, provider_formally_initiates: e.target.checked })} /> Provider formally initiates this dispute</label><label>Reason<textarea required minLength="3" value={disputeForm.reason} onChange={(e) => setDisputeForm({ ...disputeForm, reason: e.target.value })} /></label><label>Amount in dispute<input required type="number" min="0.01" step="0.01" value={disputeForm.amount_in_dispute} onChange={(e) => setDisputeForm({ ...disputeForm, amount_in_dispute: e.target.value })} /></label><label>Received date<input required type="date" value={disputeForm.received_date} onChange={(e) => setDisputeForm({ ...disputeForm, received_date: e.target.value })} /></label><label>Negotiation deadline<input required type="date" value={disputeForm.deadline} onChange={(e) => setDisputeForm({ ...disputeForm, deadline: e.target.value })} /></label><label>Assigned reviewer<input required value={disputeForm.assigned_reviewer} onChange={(e) => setDisputeForm({ ...disputeForm, assigned_reviewer: e.target.value })} /></label><button className="lc-button primary" disabled={busy}>Formally initiate dispute</button></form> : null}
              {selectedClaim.dispute_id && hasPermission('workflow:execute') ? <form className="lc-form-grid compact" onSubmit={startPreIdr}><h3>Dispute registered · {selectedClaim.dispute_id}</h3><p>Upload supporting evidence to continue through the existing PY workflow.</p><label>Supporting document<input required type="file" onChange={(e) => setDocumentFile(e.target.files?.[0] ?? null)} /></label><button className="lc-button primary" disabled={busy || !documentFile}>Run PY-01 → PY-16 workflow</button></form> : null}
              <details><summary>Lifecycle audit events</summary><pre className="lc-json">{JSON.stringify(selectedClaim.audit_events || [], null, 2)}</pre></details>
            </article> : null}
          </> : null}

          {token && activePage === 'Payments' ? <article className="lc-panel"><div className="lc-panel-head"><div><h2>Payments · simulated only</h2><p className="lc-muted" style={{ margin: 0 }}>No real money movement is available in this prototype.</p></div><input placeholder="Search payment reference or claim" value={query} onChange={(e) => setQuery(e.target.value)} style={{ maxWidth: '280px' }} /></div><DataTable headers={['Reference', 'Claim', 'Provider claim number', 'Amount', 'Status', 'Created']} rows={filteredPayments.map((payment) => <tr key={payment.id}><td>{payment.reference}</td><td>{payment.claim_id}</td><td>{payment.claim_number}</td><td>${payment.amount}</td><td><Status value={payment.status} /></td><td>{payment.created_at}</td></tr>)} /></article> : null}

          {token && activePage === 'Remittance' ? <article className="lc-panel"><div className="lc-panel-head"><div><h2>Remittance records</h2><p className="lc-muted" style={{ margin: 0 }}>Generated records are labeled simulated 835 summaries and are not sent to a clearinghouse.</p></div><input placeholder="Search remittance claim or payment" value={query} onChange={(e) => setQuery(e.target.value)} style={{ maxWidth: '280px' }} /></div><DataTable headers={['Claim', 'Claim number', 'Payment', 'Format', 'Created', 'Details']} rows={filteredRemittances.map((item) => <tr key={item.id}><td>{item.claim_id}</td><td>{item.claim_number}</td><td>{item.payment_id}</td><td>SIMULATED_835_SUMMARY</td><td>{item.created_at}</td><td><details><summary>View</summary><pre className="lc-json">{JSON.stringify(item.remittance, null, 2)}</pre></details></td></tr>)} /></article> : null}

          {token && activePage === 'Disputes' ? <div className="lc-two-col"><article className="lc-panel"><div className="lc-panel-head"><h2>Disputes</h2><input placeholder="Search disputes" value={query} onChange={(e) => setQuery(e.target.value)} /></div><DataTable headers={['Dispute', 'Claim', 'Provider', 'Stage', 'Status']} rows={filteredDisputes.map((dispute) => <tr key={dispute.id} className={selectedDispute?.id === dispute.id ? 'selected' : ''} onClick={() => selectDispute(dispute)}><td>{dispute.id}</td><td>{dispute.claimId}</td><td>{dispute.provider}</td><td>{dispute.currentStage}</td><td><Status value={dispute.workflowStatus || dispute.status} /></td></tr>)} /></article><article className="lc-panel"><h2>Dispute lifecycle</h2>{selectedDispute ? <><Lifecycle title="Dispute lifecycle" stages={disputeStages} active={disputeActiveStage(selectedDispute)} /><p>Related claim: {selectedDispute.claimRecordId || 'No linked claim record'}</p><p>Workflow: {selectedDispute.workflowStatus || 'Not started'}</p><div className="lc-actions" style={{ marginBottom: '0.75rem' }}><button type="button" className="lc-button primary" disabled={busy} onClick={() => selectCase(selectedDispute.id, true)}>Open Negotiation Workspace</button></div>{workflowResult ? <details><summary>Persisted PY agent results</summary><pre className="lc-json">{JSON.stringify(workflowResult, null, 2)}</pre></details> : null}{review && hasPermission('workflow:review') ? <><h3>Human review · {review.status}</h3><label>Reason<input value={reviewReason} onChange={(e) => setReviewReason(e.target.value)} /></label><div className="lc-actions">{review.allowed_actions.map((action) => <button className="lc-button secondary" key={action} disabled={busy} onClick={() => reviewAction(action)}>{action.replaceAll('_', ' ')}</button>)}</div></> : (review ? <p className="lc-muted">Human review status: <strong>{review.status}</strong> (reviewer role required for transitions).</p> : null)}</> : <p>Select a dispute to inspect linked workflow and review history.</p>}</article></div> : null}

          {token && activePage === 'Negotiation' ? <>
            <article className="lc-panel">
              <div className="lc-panel-head">
                <h2>CRM Negotiation Cases</h2>
                <input placeholder="Search cases" value={query} onChange={(e) => setQuery(e.target.value)} />
              </div>
              <DataTable
                headers={['Dispute', 'Claim', 'Provider', 'Handoff', 'Negotiation', 'IDR', 'Amount']}
                rows={cases
                  .filter((item) => `${item.disputeId} ${item.claimId} ${item.provider}`.toLowerCase().includes(query.toLowerCase()))
                  .map((item) => (
                    <tr
                      key={item.disputeId}
                      className={caseDetail?.case?.disputeId === item.disputeId ? 'selected' : ''}
                      onClick={() => selectCase(item.disputeId)}
                    >
                      <td>{item.disputeId}</td>
                      <td>{item.claimId}</td>
                      <td>{item.provider}</td>
                      <td><Status value={item.handoffStatus} /></td>
                      <td><Status value={item.negotiationStatus} /></td>
                      <td><Status value={item.idrStatus} /></td>
                      <td>{item.amount ? `$${item.amount}` : '—'}</td>
                    </tr>
                  ))}
              />
            </article>
            <NegotiationWorkspace
              caseDetail={caseDetail}
              busy={busy}
              onSyncHandoff={(id) => runWorkspaceMutation(() => syncCrmCaseHandoff(token, id), 'Pre-IDR handoff synchronized.')}
              onOpenNegotiation={(id, reason) => runWorkspaceMutation(() => openCaseNegotiation(token, id, reason), 'Open negotiation initiated.')}
              onSubmitOffer={(id, payload) => runWorkspaceMutation(() => recordNegotiationOffer(token, id, payload), 'Negotiation offer action recorded.')}
              onRecordCommunication={(id, payload) => runWorkspaceMutation(() => recordNegotiationCommunication(token, id, payload), 'Negotiation communication logged.')}
              onFailNegotiation={(id, reason) => runWorkspaceMutation(() => failCaseNegotiation(token, id, reason), 'Negotiation marked failed; moved to IDR Management.')}
              onRecordSettlement={(id, payload) => runWorkspaceMutation(() => recordCaseSettlement(token, id, payload), 'Settlement approved and recorded.')}
              onFulfillSettlement={(id, payload) => runWorkspaceMutation(() => fulfillCaseSettlement(token, id, payload), 'Settlement fulfillment recorded.')}
              onAuthorizeIdr={(id, payload) => runWorkspaceMutation(() => authorizeCaseIdr(token, id, payload), 'Human IDR authorization recorded.')}
              onSubmitIdr={(id, payload) => runWorkspaceMutation(() => submitCaseIdr(token, id, payload), 'IDR submission recorded.')}
              onRecordIdrOutcome={(id, payload) => runWorkspaceMutation(() => recordCaseIdrOutcome(token, id, payload), 'IDR determination outcome recorded.')}
              onCloseCase={(id, notes) => runWorkspaceMutation(() => closeCrmCase(token, id, notes), 'Dispute case closed.')}
              onReviewAction={handleWorkspaceReview}
            />
          </> : null}

          {token && activePage === 'Agent Monitoring' ? <article className="lc-panel"><div className="lc-panel-head"><h2>Claim and dispute agent execution</h2><input placeholder="Search claim number or workflow status" value={query} onChange={(e) => setQuery(e.target.value)} style={{ maxWidth: '280px' }} /></div><DataTable headers={['Record', 'CL-01 Intake', 'CL-02 Adjudication', 'CL-03 Payment/remittance', 'PY workflow']} rows={claims.filter((claim) => `${claim.claim_number} ${disputes.find((item) => item.claimRecordId === claim.id)?.workflowStatus || ''}`.toLowerCase().includes(query.toLowerCase())).map((claim) => <tr key={claim.id}><td>{claim.claim_number}</td><td><Status value={claim.agent_status?.['CL-01']} /></td><td><Status value={claim.agent_status?.['CL-02']} /></td><td><Status value={claim.agent_status?.['CL-03']} /></td><td>{disputes.find((item) => item.claimRecordId === claim.id)?.workflowStatus || 'Not initiated'}</td></tr>)} /></article> : null}

          {token && activePage === 'Rule Configs' ? <article className="lc-panel">
            <h2>Rule Configuration Governance &amp; Tenant Onboarding</h2>
            <p className="lc-muted">Only <code>PAYER_ADMINISTRATOR</code> accounts can stage, modify, approve, or activate regulatory and business rules. Synthetic Demo rules are explicitly isolated via <code>SYNTHETIC_DEMO</code> provenance and never represent legally approved production policies.</p>
            {ruleConfigOverview?.inventory ? (
              <>
                <div className="lc-panel-head" style={{ marginBottom: '0.6rem' }}>
                  <p className="lc-muted" style={{ margin: 0 }}>
                    Tenant: <code>{ruleConfigOverview.inventory.organization_id || '—'}</code> · Configured: <strong>{ruleConfigOverview.inventory.summary?.configured ?? 0}</strong> (Prod: {ruleConfigOverview.inventory.summary?.production_active ?? 0}, Demo: {ruleConfigOverview.inventory.summary?.demo_active ?? 0}) · Pending: <strong>{ruleConfigOverview.inventory.summary?.pending_approval ?? 0}</strong> · Unconfigured: <strong>{ruleConfigOverview.inventory.summary?.unconfigured ?? 0}</strong> · Expired: <strong>{ruleConfigOverview.inventory.summary?.expired ?? 0}</strong> · Env: {ruleConfigOverview.inventory.environment}
                  </p>
                  {hasPermission('tenant:admin') ? (
                    <button type="button" className="lc-button secondary" disabled={busy} onClick={activateDemoSimulationBundle}>
                      Activate Synthetic Demo Rules (PY-05 → PY-16)
                    </button>
                  ) : null}
                </div>

                {hasPermission('tenant:admin') ? (
                  <>
                    <h3>Tenant Rule Onboarding Workbench (Stage · Validate · Approve · Activate)</h3>
                    <form className="lc-form" onSubmit={saveRuleDraft} style={{ marginBottom: '1rem', padding: '0.75rem', border: '1px solid #d7d2c6', borderRadius: '0.5rem' }}>
                      <div className="lc-actions" style={{ flexWrap: 'wrap', gap: '0.5rem' }}>
                        <label>Agent{' '}
                          <select value={ruleAgentId} onChange={(e) => loadRuleTemplateDraft(e.target.value)}>
                            {(ruleConfigOverview.inventory.configurable_agents || []).map((item) => (
                              <option key={item.agent_id} value={item.agent_id}>{item.agent_id} · {item.agent_name} ({item.required_reviewer_role})</option>
                            ))}
                          </select>
                        </label>
                        <label>Origin{' '}
                          <select value={ruleOrigin} onChange={(e) => setRuleOrigin(e.target.value)}>
                            <option value="PRODUCTION">PRODUCTION</option>
                            <option value="SYNTHETIC_DEMO">SYNTHETIC_DEMO</option>
                          </select>
                        </label>
                        <label>Approval Status{' '}
                          <select value={ruleApprovalStatus} onChange={(e) => setRuleApprovalStatus(e.target.value)}>
                            <option value="PENDING_APPROVAL">PENDING_APPROVAL</option>
                            <option value="DRAFT">DRAFT</option>
                            <option value="APPROVED">APPROVED</option>
                            <option value="REVOKED">REVOKED</option>
                          </select>
                        </label>
                        <label>Approving Authority{' '}
                          <input type="text" placeholder="e.g. Chief Compliance Officer" value={ruleAuthority} onChange={(e) => setRuleAuthority(e.target.value)} />
                        </label>
                        <label>
                          <input type="checkbox" checked={ruleActivate} onChange={(e) => setRuleActivate(e.target.checked)} /> Activate immediately (requires APPROVED + active effective window)
                        </label>
                        <button type="button" className="lc-button secondary" disabled={busy} onClick={() => loadRuleTemplateDraft(ruleAgentId)}>Load Template</button>
                        <button type="button" className="lc-button secondary" disabled={busy} onClick={validateRuleDraft}>Validate JSON</button>
                        <button type="submit" className="lc-button" disabled={busy}>Save / Stage Rule</button>
                      </div>
                      <textarea rows={8} value={rulePayloadDraft} onChange={(e) => setRulePayloadDraft(e.target.value)} placeholder="Click Load Template or paste validated agent rule JSON..." style={{ width: '100%', fontFamily: 'monospace', marginTop: '0.5rem' }} />
                      {ruleValidationResult ? (
                        <p className="lc-muted" style={{ marginTop: '0.35rem' }}>
                          Validation: <Status value={ruleValidationResult.valid ? 'VALIDATED' : 'INVALID'} /> · Version <code>{ruleValidationResult.rule_version}</code> · Required Reviewer Role: <strong>{ruleValidationResult.required_reviewer_role}</strong> · Effective Window Active: {String(Boolean(ruleValidationResult.effective_window_active))}
                        </p>
                      ) : null}
                    </form>
                  </>
                ) : (
                  <p className="lc-muted">Role <code>{actorProfile?.role}</code> has read-only rule governance visibility.</p>
                )}

                <h3>Already Configured Project Policies</h3>
                <DataTable
                  headers={['Component', 'Rule ID', 'Version', 'Effective Date', 'Status', 'Source']}
                  rows={(ruleConfigOverview.inventory.configured_policies || []).map((pol) => (
                    <tr key={pol.component}>
                      <td>{pol.component}</td><td><code>{pol.rule_id}</code></td><td><code>{pol.rule_version}</code></td><td>{pol.effective_date}</td><td><Status value={pol.configuration_status} /></td><td>{pol.source_reference}</td>
                    </tr>
                  ))}
                />
                <h3>PY-05 · PY-06 · PY-07 · PY-08 · PY-09 · PY-11 · PY-12 · PY-13 · PY-15 · PY-16 Configuration Inventory</h3>
                <DataTable
                  headers={['Agent', 'Configuration', 'Status', 'Approval', 'Origin', 'Reviewer Role', 'Version', 'Effective / Expiry', 'Approving Authority / By', 'Pending Items / Action']}
                  rows={(ruleConfigOverview.inventory.configurable_agents || []).map((item) => {
                    const stagedVersion = (item.tenant_versions || []).find((v) => ['PENDING_APPROVAL', 'DRAFT'].includes(v.approval_status))
                    return (
                      <tr key={item.agent_id}>
                        <td><strong>{item.agent_id}</strong> · {item.agent_name}</td>
                        <td>{item.configuration_name}<br /><small className="lc-muted">{item.source_reference}</small></td>
                        <td><Status value={item.configuration_status} />{item.is_active ? <small className="lc-muted"> (Active)</small> : null}</td>
                        <td><Status value={item.approval_status} /></td>
                        <td><Status value={item.rule_origin || 'PRODUCTION'} /></td>
                        <td><code>{item.required_reviewer_role || 'COMPLIANCE'}</code></td>
                        <td><code>{item.rule_version || 'NONE'}</code></td>
                        <td>{item.effective_date || '—'}{item.expiration_date ? ` → ${item.expiration_date}` : ''}</td>
                        <td>{item.approving_authority || '—'}{item.approved_by ? <><br /><small className="lc-muted">By: {item.approved_by}</small></> : null}</td>
                        <td>
                          {(item.pending_approval_items || []).join('; ') || 'None'}
                          {stagedVersion && hasPermission('tenant:admin') ? (
                            <div style={{ marginTop: '0.35rem' }}>
                              <button type="button" className="lc-button secondary" disabled={busy} onClick={() => approveAndActivateVersion(item.agent_id, stagedVersion.rule_version, item.approving_authority)}>
                                Approve &amp; Activate {stagedVersion.rule_version}
                              </button>
                            </div>
                          ) : null}
                        </td>
                      </tr>
                    )
                  })}
                />
                <h3>All 16 Pre-IDR Agent Configuration Dependencies</h3>
                <DataTable
                  headers={['Agent', 'Rule / Dependency', 'Status', 'Approval', 'Origin', 'Reviewer Role', 'Version', 'Effective / Expiry', 'Missing Information']}
                  rows={(ruleConfigOverview.inventory.all_agent_dependencies || []).map((item) => (
                    <tr key={item.agent_id}>
                      <td><strong>{item.agent_id}</strong> · {item.agent_name}</td>
                      <td>{item.rule_name}</td>
                      <td><Status value={item.inventory_status} /></td>
                      <td><Status value={item.approval_status} /></td>
                      <td><Status value={item.rule_origin || 'PRODUCTION'} /></td>
                      <td><code>{item.required_reviewer_role || 'CORE_STANDARD'}</code></td>
                      <td><code>{item.rule_version || 'NONE'}</code></td>
                      <td>{item.effective_date || '—'}{item.expiration_date ? ` → ${item.expiration_date}` : ''}</td>
                      <td>{(item.missing_information || []).join('; ') || 'None'}</td>
                    </tr>
                  ))}
                />
                <h3>Configuration Change Audit History</h3>
                <DataTable
                  headers={['Timestamp', 'Agent', 'Action', 'Version', 'Approval', 'Origin', 'Authority / Role', 'Actor']}
                  rows={(ruleConfigOverview.auditEvents || []).map((ev) => (
                    <tr key={ev.id}>
                      <td>{ev.created_at || '—'}</td>
                      <td><strong>{ev.agent_id}</strong></td>
                      <td><code>{ev.action}</code></td>
                      <td><code>{ev.rule_version}</code></td>
                      <td><Status value={ev.approval_status} /></td>
                      <td><Status value={ev.rule_origin || 'PRODUCTION'} /></td>
                      <td>{ev.approving_authority || '—'}{ev.required_reviewer_role ? ` (${ev.required_reviewer_role})` : ''}</td>
                      <td>{ev.actor_subject} ({ev.actor_role})</td>
                    </tr>
                  ))}
                  empty="No tenant configuration changes recorded yet."
                />
                <details style={{ marginTop: '0.75rem' }}>
                  <summary>View Validated JSON Configuration Templates (PY-05 → PY-16)</summary>
                  <pre className="lc-json">{JSON.stringify(ruleConfigOverview.templates || [], null, 2)}</pre>
                </details>
              </>
            ) : <p className="lc-muted">Rule configuration inventory is loading or unavailable.</p>}
          </article> : null}

          {token && activePage === 'Reports' ? <>
            <div className="lc-metrics">{[['Claims submitted', dashboard?.claims], ['Validated claims', dashboard?.validated], ['Adjudicated claims', dashboard?.adjudicated], ['Simulated payments', dashboard?.simulated_payments], ['Remittances generated', dashboard?.remittances], ['Provider initiated disputes', dashboard?.disputes]].map(([label, value]) => <article className="lc-metric" key={label}><span>{label}</span><strong>{value ?? '—'}</strong></article>)}</div>
            <div className="lc-two-col">
              <article className="lc-panel">
                <h2>Negotiation &amp; IDR Outcome Summary</h2>
                <DataTable
                  headers={['Pipeline Metric', 'Count']}
                  rows={[
                    ['Total CRM Dispute Cases', cases.length],
                    ['Open / Counteroffer Negotiations', cases.filter((c) => ['OPEN', 'COUNTEROFFER_PENDING'].includes(c.negotiationStatus)).length],
                    ['Agreed Settlements (Incl. Fulfilled)', cases.filter((c) => c.negotiationStatus === 'AGREEMENT_REACHED').length],
                    ['IDR Escalated Cases', cases.filter((c) => ['AUTHORIZED', 'SUBMITTED', 'DETERMINATION_RECORDED', 'CLOSED'].includes(c.idrStatus)).length],
                    ['Closed Cases', cases.filter((c) => c.negotiationStatus === 'CLOSED').length],
                  ].map(([metric, count]) => <tr key={metric}><td>{metric}</td><td><strong>{count}</strong></td></tr>)}
                />
              </article>
              <article className="lc-panel">
                <h2>Rule Governance &amp; Pre-IDR Coverage</h2>
                <DataTable
                  headers={['Governance Metric', 'Value']}
                  rows={[
                    ['Configurable Rule Agents (PY-05..PY-16)', ruleConfigOverview?.inventory?.summary?.total_agents ?? 10],
                    ['Active Configured Rules (Production)', ruleConfigOverview?.inventory?.summary?.production_active ?? 0],
                    ['Active Configured Rules (Synthetic Demo)', ruleConfigOverview?.inventory?.summary?.demo_active ?? 0],
                    ['Pending Approval Rules', ruleConfigOverview?.inventory?.summary?.pending_approval ?? 0],
                    ['Total PY Agents Configured (of 16)', `${ruleConfigOverview?.inventory?.summary?.all_16_agents?.CONFIGURED ?? 0} / ${ruleConfigOverview?.inventory?.summary?.all_16_agents?.total ?? 16}`],
                  ].map(([metric, val]) => <tr key={metric}><td>{metric}</td><td><strong>{val}</strong></td></tr>)}
                />
              </article>
            </div>
          </> : null}
        </section>
      </main>
    </div>
  )
}
