import assert from 'node:assert/strict'
import { spawn, execFileSync } from 'node:child_process'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from '@playwright/test'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

if (process.env.RUN_CRM_BROWSER_E2E !== '1') {
  throw new Error('Set RUN_CRM_BROWSER_E2E=1 to permit isolated PostgreSQL test rows.')
}

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../../..')
const python = resolve(root, '.venv/Scripts/python.exe')
const support = resolve(root, 'tests/e2e/browser_e2e_support.py')
const apiBase = 'http://127.0.0.1:8001'
const webBase = 'http://127.0.0.1:5181'
const identityIssuer = 'http://127.0.0.1:9100'
const chromePath = 'C:/Program Files/Google/Chrome/Application/chrome.exe'
const children = []
let browser
let tenantId

function start(executable, args, options = {}) {
  const child = spawn(executable, args, {
    cwd: root,
    windowsHide: true,
    stdio: ['ignore', 'ignore', 'ignore'],
    ...options,
  })
  children.push(child)
  return child
}

async function waitFor(url, label) {
  for (let attempt = 0; attempt < 80; attempt += 1) {
    try {
      const response = await fetch(url)
      if (response.ok) return response
    } catch {}
    await delay(250)
  }
  throw new Error(`${label} did not become ready.`)
}

async function waitForNotice(page, text, apiFailures, apiResponses, apiRequests) {
  const deadline = Date.now() + 12000
  while (Date.now() < deadline) {
    if (await page.getByRole('alert').isVisible().catch(() => false)) {
      const details = await page.getByRole('alert').textContent()
      throw new Error(`CRM action failed: ${details}; API errors=${apiFailures.join(',')}`)
    }
    if (await page.getByText(text, { exact: true }).isVisible().catch(() => false)) return
    await delay(150)
  }
  const notices = await page.locator('[role="status"]').allTextContents()
  const paymentButtonVisible = await page.getByRole('button', { name: /Process simulated payment/ }).isVisible().catch(() => false)
  throw new Error(`CRM action timed out waiting for notice: ${text}; visible notices=${notices.join('|')}; paymentButton=${paymentButtonVisible}; API errors=${apiFailures.join(',')}; API requests=${apiRequests.slice(-15).join(',')}; API responses=${apiResponses.slice(-15).join(',')}`)
}

async function waitForWorkflow(page, apiFailures) {
  const deadline = Date.now() + 60000
  while (Date.now() < deadline) {
    if (await page.getByRole('alert').isVisible().catch(() => false)) {
      const details = await page.getByRole('alert').textContent()
      throw new Error(`Pre-IDR CRM action failed: ${details}; API errors=${apiFailures.join(',')}`)
    }
    const notice = page.getByText(/^Pre-IDR workflow /)
    if (await notice.isVisible().catch(() => false)) return notice.textContent()
    await delay(150)
  }
  throw new Error(`Pre-IDR CRM action timed out; API errors=${apiFailures.join(',')}`)
}

function pythonJson(args) {
  return JSON.parse(execFileSync(python, [support, ...args], { cwd: root, encoding: 'utf8' }).trim())
}

function pythonRun(args) {
  execFileSync(python, [support, ...args], { cwd: root, stdio: 'ignore' })
}

async function main() {
  const tenant = pythonJson(['seed'])
  tenantId = tenant.organization_id
  start(python, [support, 'serve'])
  await waitFor(`${identityIssuer}/status`, 'test OIDC issuer')

  start(python, ['-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', '8001'], {
    env: {
      ...process.env,
      APP_ENV: 'development',
      OIDC_ISSUER: identityIssuer,
      OIDC_AUDIENCE: 'payer-crm-browser-e2e',
      OIDC_CLIENT_ID: 'payer-crm-browser-e2e',
      OIDC_JWKS_URL: `${identityIssuer}/jwks`,
      CORS_ALLOWED_ORIGINS: webBase,
      LLM_ENABLED: 'true',
      LLM_PROVIDER: 'mock',
      LLM_EMBEDDING_ENABLED: 'true',
      LLM_EMBEDDING_PROVIDER: 'mock',
    },
  })
  await waitFor(`${apiBase}/ready`, 'test API')

  start(process.execPath, [resolve(root, 'apps/payer-portal/node_modules/vite/bin/vite.js'), '--host', '127.0.0.1', '--port', '5181'], {
    cwd: resolve(root, 'apps/payer-portal'),
      env: { ...process.env, VITE_API_BASE_URL: apiBase, VITE_OIDC_REFRESH_WINDOW_SECONDS: '20' },
  })
  await waitFor(webBase, 'CRM web application')

  browser = await chromium.launch({ executablePath: chromePath, headless: true, args: ['--no-sandbox'] })
  const page = await browser.newPage()
  const apiFailures = []
  const apiResponses = []
  const apiRequests = []
  const browserErrors = []
  const failedRequests = []
  const oidcResponses = []
  let accessToken
  page.on('pageerror', (error) => browserErrors.push(error.name))
  page.on('requestfailed', (request) => {
    const url = new URL(request.url())
    failedRequests.push(`${url.host}${url.pathname}:${request.failure()?.errorText}`)
  })
  page.on('response', (response) => {
    if (response.url().startsWith(identityIssuer)) oidcResponses.push(`${new URL(response.url()).pathname}:${response.status()}`)
    if (response.url().startsWith(apiBase) && response.status() >= 400) {
      apiFailures.push(`${new URL(response.url()).pathname}:${response.status()}`)
    }
    if (response.url().startsWith(apiBase)) apiResponses.push(`${new URL(response.url()).pathname}:${response.status()}`)
  })
  page.on('request', (request) => {
    if (request.url().startsWith(apiBase)) {
      apiRequests.push(`${request.method()} ${new URL(request.url()).pathname}`)
      const authorization = request.headers().authorization
      if (authorization?.startsWith('Bearer ')) accessToken = authorization.slice(7)
    }
  })

  await page.goto(webBase)
  await page.getByRole('button', { name: 'Sign in with your organization' }).click()
  try {
    await page.getByRole('button', { name: 'Refresh', exact: true }).waitFor({ timeout: 10000 })
  } catch {
    const uiError = await page.locator('[role="alert"]').allTextContents()
    const currentUrl = new URL(page.url())
    const buttons = await page.getByRole('button').allTextContents()
    const issuerStatus = await (await fetch(`${identityIssuer}/status`)).json()
    throw new Error(`OIDC browser login failed (path=${currentUrl.pathname}, queryKeys=${[...currentUrl.searchParams.keys()].join(',')}, buttons=${buttons.join('|')}, alerts=${uiError.join('|')}, issuerKeys=${issuerStatus.authorization_query_keys.join(',')}, oidc=${oidcResponses.join('|')}, api=${apiFailures.join('|')}, failedRequests=${failedRequests.join('|')}, pageErrors=${browserErrors.join('|')}).`)
  }
  let initialRefreshCount = 0
  for (let attempt = 0; attempt < 100; attempt += 1) {
    initialRefreshCount = (await (await fetch(`${identityIssuer}/status`)).json()).refresh_count
    if (initialRefreshCount > 0) break
    await delay(250)
  }
  assert.ok(initialRefreshCount > 0, 'OIDC refresh should complete before exercising CRM workflows.')
  console.log('E2E: OIDC refresh-token grant passed.')
  const crossTenantResponse = await fetch(`${apiBase}/api/claims`, {
    headers: { Authorization: `Bearer ${accessToken}`, 'X-Organization-ID': '00000000-0000-0000-0000-000000000099' },
  })
  assert.equal(crossTenantResponse.status, 403, 'A tenant member cannot read claims from an unjoined tenant.')
  console.log('E2E: cross-tenant access denied.')
  await page.getByText('Claim lifecycle', { exact: true }).waitFor()
  console.log('E2E: PKCE sign-in and dashboard API passed.')

  await page.getByRole('button', { name: 'Claims', exact: true }).click()
  const claimNumber = `CRM-E2E-${tenantId.slice(0, 8)}`
  const claimFields = {
    'Claim number': claimNumber,
    Provider: 'CRM Browser Test Clinic',
    'Provider NPI': '1234567893',
    'Member ID': 'MEM-1001',
    'Service date': '2026-10-15',
    'Procedure code': '99213',
    'Diagnosis code': 'J18.9',
    'Billed amount': '1500.00',
  }
  for (const [label, value] of Object.entries(claimFields)) await page.getByLabel(label, { exact: true }).fill(value)
  const intakeFormState = await page.locator('.lc-form-grid').first().evaluate((form) => ({
    valid: form.checkValidity(),
    invalid: [...form.elements].filter((element) => !element.validity.valid).map((element) => ({
      label: element.labels?.[0]?.textContent?.trim() || element.tagName,
      reason: element.validationMessage,
    })),
    submitDisabled: form.querySelector('button[type="submit"]')?.disabled ?? false,
  }))
  if (!intakeFormState.valid) throw new Error(`Claim intake form invalid: ${JSON.stringify(intakeFormState)}`)
  await page.getByRole('button', { name: 'Submit and validate' }).click()
  await waitForNotice(page, `Claim ${claimNumber} submitted and validated by CL-01.`, apiFailures, apiResponses, apiRequests)
  console.log('E2E: CL-01 persisted claim intake passed.')
  await page.getByRole('row').filter({ hasText: claimNumber }).last().click()
  await page.getByRole('heading', { name: new RegExp(`Claim detail.*${claimNumber}`) }).waitFor()
  await page.getByLabel('Allowed amount').fill('1200.00')
  await page.getByLabel('Member responsibility').fill('0.00')
  const adjudicationFormState = await page.locator('.lc-form-grid.compact').first().evaluate((form) => ({
    valid: form.checkValidity(),
    invalid: [...form.elements].filter((element) => !element.validity.valid).map((element) => ({
      label: element.labels?.[0]?.textContent?.trim() || element.tagName,
      reason: element.validationMessage,
    })),
  }))
  if (!adjudicationFormState.valid) throw new Error(`Adjudication form invalid: ${JSON.stringify(adjudicationFormState)}`)
  const adjudicationResponse = page.waitForResponse((response) => response.url().includes('/adjudicate'), { timeout: 12000 })
  await page.getByRole('button', { name: 'Adjudicate and calculate' }).click()
  assert.equal((await adjudicationResponse).status(), 200)
  await waitForNotice(page, 'CL-02 adjudication and payer payment calculation saved.', apiFailures, apiResponses, apiRequests)
  console.log('E2E: CL-02 persisted adjudication passed.')
  await page.getByText(/CL-02\s*·\s*COMPLETED/).waitFor()
  await page.getByRole('button', { name: 'Process simulated payment & generate remittance' }).click()
  await waitForNotice(page, 'CL-03 recorded a simulated payment and generated remittance. No funds were transferred.', apiFailures, apiResponses, apiRequests)
  console.log('E2E: CL-03 payment and remittance passed.')
  await page.getByRole('heading', { name: new RegExp(`Claim detail.*${claimNumber}`) }).waitFor()
  await page.getByRole('checkbox', { name: 'Provider formally initiates this dispute' }).check()
  await page.getByLabel('Reason').fill('Provider requests review of the allowed amount.')
  await page.getByLabel('Amount in dispute').fill('300.00')
  await page.getByLabel('Negotiation deadline').fill('2027-01-01')
  await page.getByLabel('Assigned reviewer').fill('Browser QA Reviewer')
  await page.getByRole('button', { name: 'Formally initiate dispute' }).click()
  await waitForNotice(page, 'Provider dispute initiation registered through PY-01. The claim remains in its own lifecycle.', apiFailures, apiResponses, apiRequests)
  console.log('E2E: formal dispute initiation passed.')

  const eob = [
    'EXPLANATION OF BENEFITS (EOB)', `Claim Number: ${claimNumber}`, 'Member ID: MEM-1001',
    'Provider NPI: 1234567893', 'Date of Service: 2026-10-15', 'Billed Amount: 1500.00',
    'Allowed Amount: 1200.00', 'Paid Amount: 1200.00', 'Diagnosis Code: J18.9', 'CPT Code: 99213',
  ].join('\n')
  await page.getByLabel('Supporting document').setInputFiles({
    name: 'e2e-eob.txt', mimeType: 'text/plain', buffer: Buffer.from(eob),
  })
  const pyWorkflowResponse = page.waitForResponse((response) => response.url().endsWith('/api/payer-preidr/workflows/run'))
  await page.getByRole('button', { name: 'Run PY-01 → PY-14 workflow' }).click()
  const pyWorkflow = await (await pyWorkflowResponse).json()
  const workflowNotice = await waitForWorkflow(page, apiFailures)
  console.log(`E2E: PY workflow response: ${workflowNotice}`)
  assert.match(workflowNotice, /finished with status COMPLETED\./)
  for (const agent of ['PY-01', 'PY-03', 'PY-06', 'PY-07', 'PY-08', 'PY-11', 'PY-12', 'PY-13', 'PY-15', 'PY-16']) assert.equal(pyWorkflow.agent_status[agent], 'COMPLETED', `${agent} should complete.`)

  const pages = [
    'Payments', 'Remittance', 'Disputes', 'Agent Monitoring', 'Rule Configs', 'Reports', 'Dashboard',
  ]
  for (const nav of pages) {
    await page.getByRole('button', { name: nav, exact: true }).click()
    await page.getByRole('heading', { level: 1, name: nav, exact: true }).waitFor()
    if (nav === 'Payments' || nav === 'Remittance') await page.getByText(claimNumber, { exact: true }).waitFor()
    if (nav === 'Rule Configs') await page.getByText('Rule Configuration Governance & Tenant Onboarding', { exact: true }).waitFor()
  }

  await page.getByRole('button', { name: 'Disputes', exact: true }).click()
  await page.getByPlaceholder('Search disputes').fill(claimNumber)
  const disputeRow = page.getByRole('row').filter({ hasText: claimNumber }).last()
  await disputeRow.waitFor()
  await disputeRow.click()
  await page.getByText(`Related claim:`, { exact: false }).waitFor()
  await page.getByText('Persisted PY agent results', { exact: true }).waitFor()
  await page.getByRole('button', { name: 'APPROVE', exact: true }).click()
  await page.getByText('Reviewer action APPROVE recorded.').waitFor()

  await page.getByRole('button', { name: 'Open Negotiation Workspace', exact: true }).click()
  await page.getByRole('heading', { name: /Dispute Case/ }).waitFor()
  await page.getByText('Pre-IDR Agent Registry & Assessment Status (PY-01 → PY-16)', { exact: true }).waitFor()
  await page.getByText('PY-02 · Document Intelligence (AI)', { exact: true }).first().waitFor()
  await page.getByText('PY-03 · Claim Reconciliation', { exact: true }).first().waitFor()
  await page.getByText('PY-05 · QPA Validation', { exact: true }).first().waitFor()
  await page.getByText('PY-07 · Eligibility & Pathway', { exact: true }).first().waitFor()
  await page.getByText('PY-08 · Deadlines & Compliance', { exact: true }).first().waitFor()
  await page.getByText('Unable to calculate compliance deadlines', { exact: false }).first().waitFor()
  await page.getByText('PY-10 · Communication Quality (AI)', { exact: true }).first().waitFor()
  await page.getByText('PY-11 · Batching Intelligence', { exact: true }).first().waitFor()
  await page.getByText('PY-14 · Similar Historical Disputes (AI Vectors)', { exact: true }).first().waitFor()
  await page.getByText('PY-15 · Negotiation Strategy', { exact: true }).first().waitFor()
  await page.getByText('PY-16 · IDR Readiness', { exact: true }).first().waitFor()
  await page.getByText('UNCONFIGURED', { exact: true }).first().waitFor()

  await page.getByRole('button', { name: 'Open Negotiation', exact: true }).click()
  await waitForNotice(page, 'Open negotiation initiated.', apiFailures, apiResponses, apiRequests)

  await page.getByLabel('Amount ($)', { exact: true }).fill('150.00')
  await page.getByLabel('Decision notes', { exact: true }).fill('Browser E2E initial payer offer.')
  await page.getByRole('button', { name: 'Record Offer Action', exact: true }).click()
  await waitForNotice(page, 'Negotiation offer action recorded.', apiFailures, apiResponses, apiRequests)

  await page.getByLabel('Communication message', { exact: true }).fill('Browser E2E communication entry.')
  await page.getByRole('button', { name: 'Log Communication', exact: true }).click()
  await waitForNotice(page, 'Negotiation communication logged.', apiFailures, apiResponses, apiRequests)

  await page.getByLabel('Agreed settlement amount ($)', { exact: true }).fill('200.00')
  await page.getByLabel('Settlement terms', { exact: true }).fill('Browser E2E agreed settlement terms.')
  await page.getByRole('checkbox', { name: /Confirm both parties agreed/ }).check()
  await page.getByRole('button', { name: 'Approve & Record Settlement', exact: true }).click()
  await waitForNotice(page, 'Settlement approved and recorded.', apiFailures, apiResponses, apiRequests)

  await page.getByLabel('Fulfillment reference', { exact: true }).fill('E2E-PAY-200')
  await page.getByRole('button', { name: 'Mark Settlement Fulfilled', exact: true }).click()
  await waitForNotice(page, 'Settlement fulfillment recorded.', apiFailures, apiResponses, apiRequests)

  await page.getByRole('button', { name: 'Close Case', exact: true }).click()
  await waitForNotice(page, 'Dispute case closed.', apiFailures, apiResponses, apiRequests)
  console.log('E2E: CRM Negotiation Workspace full lifecycle passed.')

  await page.getByRole('button', { name: 'Rule Configs', exact: true }).click()
  await page.getByRole('button', { name: 'Activate Synthetic Demo Rules (PY-05 → PY-16)', exact: true }).click()
  await waitForNotice(page, 'Activated 10 SYNTHETIC_DEMO rules (PREIDR-SYNTHETIC-DEMO-V1) for end-to-end simulation.', apiFailures, apiResponses, apiRequests)
  await page.getByText('SYNTHETIC_DEMO', { exact: true }).first().waitFor()
  console.log('E2E: Rule Configs 10-agent SYNTHETIC_DEMO onboarding UI passed.')

  await page.getByRole('button', { name: 'Claims', exact: true }).click()
  await page.getByPlaceholder('Search claim, provider or member').fill('not-a-real-record')
  await page.getByText('No records found.', { exact: true }).waitFor()
  await page.getByPlaceholder('Search claim, provider or member').fill(claimNumber)
  await page.locator('.lc-filters select').selectOption('REMITTANCE_GENERATED')
  const claimRow = page.getByRole('row').filter({ hasText: claimNumber }).last()
  await claimRow.waitFor()
  await claimRow.click()
  await page.getByText('Lifecycle audit events', { exact: true }).waitFor()

  let refreshCount = 0
  for (let attempt = 0; attempt < 80; attempt += 1) {
    refreshCount = (await (await fetch(`${identityIssuer}/status`)).json()).refresh_count
    if (refreshCount > 0) break
    await delay(250)
  }
  assert.ok(refreshCount > 0, 'OIDC refresh-token grant should keep the browser session active.')
  assert.deepEqual(apiFailures, [], `No CRM API errors expected; got ${apiFailures.join(', ')}`)

  const summary = pythonJson(['summary', tenantId])
  assert.deepEqual(summary, {
    claims: 1, adjudications: 1, payments: 1, remittances: 1, disputes: 1,
    claim_events: 6, py_workflows: 1, linked_disputes: 1,
  })
  console.log('Browser E2E passed: PKCE login, token refresh, all CRM pages, CL-01/02/03, simulated payment, remittance, formal dispute, PY workflow, reviewer action, filters, and isolated PostgreSQL persistence.')
}

try {
  await main()
} finally {
  await browser?.close()
  for (const child of children.reverse()) {
    if (child.exitCode === null) child.kill()
  }
  if (tenantId) pythonRun(['cleanup', tenantId])
}
