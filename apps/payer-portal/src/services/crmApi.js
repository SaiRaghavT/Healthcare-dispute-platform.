const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://127.0.0.1:8000').replace(/\/$/, '')
const sessionState = { crm: false, preidr: false }
const sessionExpired = { crm: false, preidr: false }
let lastActiveAppKey = 'preidr'

function activeAppKey() {
  if (window.location.pathname.startsWith('/crm')) return 'crm'
  if (window.location.pathname.startsWith('/pre-idr')) return 'preidr'
  return lastActiveAppKey
}

export function setCrmSessionActive(active, appKey = activeAppKey()) {
  if (active && (appKey === 'preidr' || appKey === 'crm')) {
    lastActiveAppKey = appKey
    sessionExpired[appKey] = false
  } else if (!active && (appKey === 'preidr' || appKey === 'crm')) {
    sessionExpired[appKey] = false
  }
  sessionState[appKey] = Boolean(active)
}

async function request(path, accessToken, options = {}) {
  const appKey = options.appKey || activeAppKey()
  if (sessionExpired[appKey]) {
    throw new Error('Your sign-in session has expired. Sign in again to continue.')
  }
  const response = await fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers: {
      Accept: 'application/json',
      Authorization: `Bearer ${accessToken}`,
      ...(options.body ? { 'Content-Type': 'application/json' } : {}),
      ...options.headers,
    },
  })
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    if (response.status === 401) {
      sessionState[appKey] = false
      sessionExpired[appKey] = true
      window.dispatchEvent(new Event(appKey === 'preidr' ? 'preidr:unauthorized' : 'payercrm:unauthorized'))
    }
    const detail = typeof body.detail === 'string'
      ? body.detail
      : body.detail?.message || (body.detail ? JSON.stringify(body.detail) : '')
    throw new Error(detail || `CRM API request failed (${response.status}).`)
  }
  return body
}

export async function loginWithCredentials(username, password, app = null) {
  const response = await fetch(`${API_BASE_URL}/api/auth/dev-login`, {
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password, ...(app ? { app } : {}) }),
  })
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    const detail = typeof body.detail === 'string' ? body.detail : ''
    throw new Error(detail || 'Invalid username or password. Please try again.')
  }
  return body
}

export async function requestDevDemoSession() {
  const response = await fetch(`${API_BASE_URL}/api/auth/dev-demo-session`, {
    method: 'POST',
    headers: { Accept: 'application/json' },
  })
  const body = await response.json().catch(() => ({}))
  if (!response.ok) {
    const detail = typeof body.detail === 'string' ? body.detail : ''
    const err = new Error(detail || `Development demo session unavailable (${response.status}).`)
    err.status = response.status
    throw err
  }
  return body
}

export async function getCurrentActorContext(accessToken) {
  return request('/api/payer-crm/me', accessToken)
}

export async function getCrmDisputes(accessToken, offset = 0) {
  return request(`/api/payer-crm/disputes?limit=100&offset=${offset}`, accessToken)
}

export async function getLlmConfigurationStatus(accessToken) {
  return request('/api/payer-crm/llm-status', accessToken)
}

export async function getClaims(accessToken) {
  return request('/api/claims?limit=200', accessToken)
}

export async function getClaim(accessToken, claimId) {
  return request(`/api/claims/${encodeURIComponent(claimId)}`, accessToken)
}

export async function getClaimPayments(accessToken) {
  return request('/api/claims/payments?limit=200', accessToken)
}

export async function getClaimRemittances(accessToken) {
  return request('/api/claims/remittances?limit=200', accessToken)
}

export async function getClaimDashboard(accessToken) {
  return request('/api/claims/dashboard', accessToken)
}

export async function submitClaim(accessToken, claim) {
  return request('/api/claims', accessToken, { method: 'POST', body: JSON.stringify(claim) })
}

export async function adjudicateClaim(accessToken, claimId, payload) {
  return request(`/api/claims/${encodeURIComponent(claimId)}/adjudicate`, accessToken, {
    method: 'POST', body: JSON.stringify(payload),
  })
}

export async function simulateClaimPayment(accessToken, claimId) {
  return request(`/api/claims/${encodeURIComponent(claimId)}/process-payment`, accessToken, { method: 'POST' })
}

export async function initiateClaimDispute(accessToken, claimId, payload) {
  return request(`/api/claims/${encodeURIComponent(claimId)}/initiate-dispute`, accessToken, {
    method: 'POST', body: JSON.stringify(payload),
  })
}

export async function runPreIdrWorkflow(accessToken, dispute, claimRecordId, file) {
  const appKey = activeAppKey()
  if (!sessionState[appKey]) throw new Error('Your sign-in session has expired. Sign in again to continue.')
  const form = new FormData()
  form.append('dispute', JSON.stringify({ ...dispute, claimRecordId }))
  form.append('file', file)
  const response = await fetch(`${API_BASE_URL}/api/payer-preidr/workflows/run`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${accessToken}`, 'Idempotency-Key': crypto.randomUUID() },
    body: form,
  })
  const body = await response.json().catch(() => ({}))
  if (!response.ok && response.status !== 207) {
    if (response.status === 401) {
      sessionState[appKey] = false
      window.dispatchEvent(new Event(appKey === 'preidr' ? 'preidr:unauthorized' : 'payercrm:unauthorized'))
    }
    const detail = typeof body.detail === 'string'
      ? body.detail
      : body.detail?.message || (body.detail ? JSON.stringify(body.detail) : '')
    throw new Error(detail || `Pre-IDR request failed (${response.status}).`)
  }
  return body
}

export async function getWorkflowResult(accessToken, workflowId) {
  return request(`/api/payer-preidr/workflows/${encodeURIComponent(workflowId)}/result`, accessToken)
}

export async function getWorkflowHistory(accessToken, workflowId) {
  return request(`/api/payer-preidr/workflows/${encodeURIComponent(workflowId)}/history`, accessToken)
}

export async function getWorkflowReview(accessToken, workflowId) {
  return request(`/api/payer-preidr/workflows/${encodeURIComponent(workflowId)}/review`, accessToken)
}

export async function submitWorkflowReview(accessToken, workflowId, action, reason) {
  return request(`/api/payer-preidr/workflows/${encodeURIComponent(workflowId)}/review`, accessToken, {
    method: 'POST',
    body: JSON.stringify({ action, reason }),
  })
}

export async function getCrmCases(accessToken, offset = 0) {
  return request(`/api/payer-crm/cases?limit=100&offset=${offset}`, accessToken)
}

export async function getCrmCaseDetail(accessToken, disputeId) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}`, accessToken)
}

export async function syncCrmCaseHandoff(accessToken, disputeId) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/handoff`, accessToken, {
    method: 'POST',
    headers: { 'Idempotency-Key': crypto.randomUUID() },
  })
}

export async function openCaseNegotiation(accessToken, disputeId, reason) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/negotiation/open`, accessToken, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  })
}

export async function recordNegotiationOffer(accessToken, disputeId, payload) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/negotiation/offers`, accessToken, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function recordNegotiationCommunication(accessToken, disputeId, payload) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/negotiation/communications`, accessToken, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function failCaseNegotiation(accessToken, disputeId, reason) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/negotiation/fail`, accessToken, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  })
}

export async function recordCaseSettlement(accessToken, disputeId, payload) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/settlement`, accessToken, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function fulfillCaseSettlement(accessToken, disputeId, payload) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/settlement/fulfill`, accessToken, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function authorizeCaseIdr(accessToken, disputeId, payload) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/idr/authorize`, accessToken, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function submitCaseIdr(accessToken, disputeId, payload) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/idr/submit`, accessToken, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function recordCaseIdrOutcome(accessToken, disputeId, payload) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/idr/outcome`, accessToken, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function closeCrmCase(accessToken, disputeId, closure_notes) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/close`, accessToken, {
    method: 'POST',
    body: JSON.stringify({ closure_notes }),
  })
}

export async function getRuleConfigurationOverview(accessToken) {
  return request('/api/payer-crm/rule-configurations', accessToken)
}

export async function validateTenantRuleConfiguration(accessToken, payload) {
  return request('/api/payer-crm/rule-configurations/validate', accessToken, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function approveTenantRuleConfiguration(accessToken, agentId, payload) {
  return request(`/api/payer-crm/rule-configurations/${encodeURIComponent(agentId)}/approve`, accessToken, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function saveTenantRuleConfiguration(accessToken, agentId, payload) {
  return request(`/api/payer-crm/rule-configurations/${encodeURIComponent(agentId)}`, accessToken, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export async function onboardSyntheticDemoBundle(accessToken, payload = { activate: true }) {
  return request('/api/payer-crm/rule-configurations/onboarding/demo-bundle', accessToken, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}


export async function recordProviderAgreement(accessToken, claimId, notes = 'Provider agreed with payment.') {
  return request(`/api/claims/${encodeURIComponent(claimId)}/provider-agree`, accessToken, {
    method: 'POST',
    body: JSON.stringify({ notes }),
  })
}

export async function selectCaseIdrEntity(accessToken, disputeId, payload) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/idr/select`, accessToken, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function submitCaseIdrEob(accessToken, disputeId, payload) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/idr/eob`, accessToken, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function processCrmCasePayment(accessToken, disputeId, payload) {
  return request(`/api/payer-crm/cases/${encodeURIComponent(disputeId)}/payment/process`, accessToken, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function getCrmNotifications(accessToken, status = '') {
  const qs = status ? `?status=${encodeURIComponent(status)}` : ''
  return request(`/api/payer-crm/notifications${qs}`, accessToken)
}

export async function acknowledgeCrmNotification(accessToken, notificationId) {
  return request(`/api/payer-crm/notifications/${encodeURIComponent(notificationId)}/acknowledge`, accessToken, {
    method: 'POST',
  })
}

export async function evaluateCrmDeadlines(accessToken) {
  return request('/api/payer-crm/deadlines/evaluate', accessToken, { method: 'POST' })
}
