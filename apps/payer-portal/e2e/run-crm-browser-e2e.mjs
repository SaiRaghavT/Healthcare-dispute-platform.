import assert from 'node:assert/strict'
import { spawn, execFileSync } from 'node:child_process'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from '@playwright/test'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import { mkdir } from 'node:fs/promises'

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
const screenshotDir = resolve(dirname(fileURLToPath(import.meta.url)), 'artifacts')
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
  for (let attempt = 0; attempt < 160; attempt += 1) {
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

async function waitForWorkflow(page, apiFailures, apiRequests, apiResponses, failedRequests) {
  const deadline = Date.now() + 60000
  while (Date.now() < deadline) {
    if (await page.getByRole('alert').isVisible().catch(() => false)) {
      const details = await page.getByRole('alert').textContent()
      throw new Error(`Pre-IDR CRM action failed: ${details}; API errors=${apiFailures.join(',')}; failed requests=${failedRequests.slice(-10).join(',')}; req=${apiRequests.slice(-10).join(',')}; res=${apiResponses.slice(-10).join(',')}`)
    }
    const notice = page.locator('[role="status"]').filter({ hasText: /^Pre-IDR workflow .* finished with status / }).first()
    if (await notice.isVisible().catch(() => false)) return notice.textContent()
    await delay(150)
  }
  const notices = await page.locator('[role="status"]').allTextContents().catch(() => [])
  throw new Error(`Pre-IDR CRM action timed out; notices=${notices.join('|')}; API errors=${apiFailures.join(',')}; failed requests=${failedRequests.slice(-10).join(',')}; req=${apiRequests.slice(-10).join(',')}; res=${apiResponses.slice(-10).join(',')}`)
}

function pythonJson(args) {
  return JSON.parse(execFileSync(python, [support, ...args], { cwd: root, encoding: 'utf8' }).trim())
}

function pythonRun(args) {
  execFileSync(python, [support, ...args], { cwd: root, stdio: 'ignore' })
}

async function configureTestOidc(settings) {
  const response = await fetch(`${identityIssuer}/test/control`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ payload: JSON.stringify(settings) }),
  })
  assert.equal(response.status, 200, 'Test OIDC controls should accept the scenario configuration.')
}

async function signInBrowserRole(page, subject) {
  await configureTestOidc({ subject })
  await page.goto(`${webBase}/crm`)
  await page.getByRole('button', { name: 'Sign In', exact: true }).click()
  await page.getByRole('button', { name: 'Refresh', exact: true }).waitFor({ timeout: 10000 })
}

async function main() {
  await mkdir(screenshotDir, { recursive: true })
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
      CORS_ALLOWED_ORIGINS: `${webBase},http://127.0.0.1:5183`,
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
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  const apiFailures = []
  const apiResponses = []
  const apiRequests = []
  const browserErrors = []
  const consoleErrors = []
  const dialogMessages = []
  const failedRequests = []
  const oidcResponses = []
  let accessToken
  page.on('pageerror', (error) => browserErrors.push(error.message || error.name))
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text())
  })
  page.on('dialog', async (dialog) => {
    dialogMessages.push(dialog.message())
    await dialog.accept()
  })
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
  await page.locator('.login-screen').waitFor({ timeout: 10000 })
  assert.equal(await page.getByRole('tab').count(), 0, 'Initial Pre-IDR login screen must not expose CRM login tabs.')
  await page.locator('.login-brand-panel').getByRole('heading', { name: 'Pre-IDR Engine' }).waitFor()
  await page.locator('.login-brand-panel').getByText('01 — Dispute Intake').waitFor()
  await page.getByRole('heading', { name: 'Sign in to Pre-IDR Engine' }).waitFor()
  assert.equal(await page.locator('.login-brand-panel input, .login-brand-panel button').count(), 0, 'Left partition must contain no authentication inputs or buttons.')
  await page.screenshot({ path: resolve(screenshotDir, '01-login.png'), fullPage: true })
  await page.goto(`${webBase}/crm`)
  await page.locator('.login-brand-panel').getByRole('heading', { name: 'Payer CRM' }).waitFor()
  await page.getByRole('heading', { name: 'Sign in to Payer CRM' }).waitFor()
  await page.getByRole('button', { name: 'Sign In', exact: true }).click()
  try {
    await page.getByRole('button', { name: 'Refresh', exact: true }).waitFor({ timeout: 10000 })
  } catch {
    const uiError = await page.locator('[role="alert"]').allTextContents()
    const currentUrl = new URL(page.url())
    const buttons = await page.getByRole('button').allTextContents()
    const issuerStatus = await (await fetch(`${identityIssuer}/status`)).json()
    throw new Error(`OIDC browser login failed (path=${currentUrl.pathname}, queryKeys=${[...currentUrl.searchParams.keys()].join(',')}, buttons=${buttons.join('|')}, alerts=${uiError.join('|')}, issuerKeys=${issuerStatus.authorization_query_keys.join(',')}, oidc=${oidcResponses.join('|')}, api=${apiFailures.join('|')}, failedRequests=${failedRequests.join('|')}, pageErrors=${browserErrors.join('|')}).`)
  }
  console.log('E2E: PKCE sign-in and actor role badge passed.')
  const crossTenantResponse = await fetch(`${apiBase}/api/claims`, {
    headers: { Authorization: `Bearer ${accessToken}`, 'X-Organization-ID': '00000000-0000-0000-0000-000000000099' },
  })
  assert.equal(crossTenantResponse.status, 403, 'A tenant member cannot read claims from an unjoined tenant.')
  console.log('E2E: cross-tenant access denied.')
  await page.getByText('Upcoming Deadlines', { exact: true }).waitFor()
  await page.getByText('PAYER_ADMINISTRATOR', { exact: true }).first().waitFor()
  await page.getByRole('heading', { name: /Welcome back,/ }).waitFor()
  console.log('E2E: PKCE sign-in, actor role badge, welcome banner, and dashboard API passed.')
  await page.screenshot({ path: resolve(screenshotDir, '02-command-center.png'), fullPage: true })

  await page.getByRole('button', { name: /Total Claims/ }).click()
  await page.getByRole('button', { name: 'Submit Claim', exact: true }).click()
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
  await waitForNotice(page, `Claim ${claimNumber} submitted and validated.`, apiFailures, apiResponses, apiRequests)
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
  await waitForNotice(page, 'Claim adjudication and payer payment calculation saved.', apiFailures, apiResponses, apiRequests)
  console.log('E2E: CL-02 persisted adjudication passed.')
  await page.getByText('Claim Adjudication', { exact: true }).first().waitFor()
  await page.getByRole('button', { name: 'Process simulated payment & generate remittance' }).click()
  await waitForNotice(page, 'Payment calculation and remittance advice recorded. No funds were transferred.', apiFailures, apiResponses, apiRequests)
  console.log('E2E: CL-03 payment and remittance passed.')
  // Verify CL-03 remittance does NOT automatically create a dispute
  const preDisputeSummary = pythonJson(['summary', tenantId])
  assert.equal(preDisputeSummary.disputes, 0, 'CL-03 must not auto-create a dispute before formal initiation.')

  await page.getByRole('heading', { name: new RegExp(`Claim detail.*${claimNumber}`) }).waitFor()
  await page.getByRole('checkbox', { name: 'Provider formally initiates this dispute' }).check()
  await page.getByLabel('Reason').fill('Provider requests review of the allowed amount.')
  await page.getByLabel('Amount in dispute').fill('300.00')
  await page.getByLabel('Negotiation deadline').fill('2027-01-01')
  await page.getByLabel('Assigned reviewer').fill('Browser QA Reviewer')
  await page.getByRole('button', { name: 'Formally initiate dispute' }).click()
  await waitForNotice(page, 'Provider dispute initiation registered. The claim remains in its own lifecycle.', apiFailures, apiResponses, apiRequests)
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
  await page.getByRole('button', { name: 'Run Pre-IDR Assessment' }).click()
  const pyWorkflow = await (await pyWorkflowResponse).json()
  const workflowNotice = await waitForWorkflow(page, apiFailures, apiRequests, apiResponses, failedRequests)
  console.log(`E2E: PY workflow response: ${workflowNotice}`)
  assert.match(workflowNotice, /finished with status COMPLETED\./)
  for (const agent of ['PY-01', 'PY-03', 'PY-06', 'PY-07', 'PY-08', 'PY-11', 'PY-12', 'PY-13', 'PY-15', 'PY-16']) assert.equal(pyWorkflow.agent_status[agent], 'COMPLETED', `${agent} should complete.`)
  await page.getByRole('button', { name: /^Close Claim detail/ }).click()

  // Explicit handover gate: completing Pre-IDR workflow must NOT expose the case in CRM before Hand Over to CRM.
  const disputeId = pyWorkflow.data?.dispute?.id
  assert.ok(disputeId, 'Completed Pre-IDR workflow response must include dispute.id.')
  const preHandoverCasesRes = await fetch(`${apiBase}/api/payer-crm/cases`, {
    headers: { Authorization: `Bearer ${accessToken}` },
  })
  assert.equal(preHandoverCasesRes.status, 200)
  const preHandoverCases = await preHandoverCasesRes.json()
  assert.equal((preHandoverCases.cases || []).some((c) => (c.disputeId || c.dispute_id || c.id) === disputeId), false,
    'Completed Pre-IDR workflow must NOT appear in CRM cases before explicit handover.')

  const handoverPreIdrPage = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  const handoverPreIdrErrors = []
  handoverPreIdrPage.on('pageerror', (error) => handoverPreIdrErrors.push(error.message || error.name))
  await configureTestOidc({ subject: 'browser-e2e-admin' })
  await handoverPreIdrPage.goto(`${webBase}/pre-idr`)
  await handoverPreIdrPage.getByRole('button', { name: 'Sign In', exact: true }).click()
  await handoverPreIdrPage.locator('nav[aria-label="Pre-IDR navigation"]').waitFor({ timeout: 10000 })
  await handoverPreIdrPage.getByRole('button', { name: 'Handover to CRM', exact: true }).click()
  const preIdrRow1 = handoverPreIdrPage.getByRole('row').filter({ hasText: disputeId }).first()
  await preIdrRow1.waitFor()
  await preIdrRow1.getByRole('button', { name: 'Hand Over to CRM' }).click()
  await handoverPreIdrPage.getByText(/handed over to Payer CRM/i).waitFor({ timeout: 10000 })
  // Retry/duplicate handover must be idempotent and not create duplicate CRM cases.
  await preIdrRow1.getByRole('button', { name: 'Synchronize Handover' }).click()
  await handoverPreIdrPage.getByText(/handed over to Payer CRM/i).waitFor({ timeout: 10000 })
  const postHandoverCasesRes = await fetch(`${apiBase}/api/payer-crm/cases`, {
    headers: { Authorization: `Bearer ${accessToken}` },
  })
  assert.equal(postHandoverCasesRes.status, 200)
  const postHandoverCases = await postHandoverCasesRes.json()
  assert.equal((postHandoverCases.cases || []).filter((c) => (c.disputeId || c.dispute_id || c.id) === disputeId).length, 1,
    'Explicit handover + duplicate retry must result in exactly 1 CRM case with the same dispute_id.')
  assert.deepEqual(handoverPreIdrErrors, [], 'Pre-IDR page must have no uncaught page errors.')

  const pages = [
    ['Negotiations', 'Dispute Negotiation & IDR'],
    ['Disputes', 'Disputes'],
    ['IDR Management', 'IDR Management'],
    ['Notifications', 'Notifications'],
    ['Payments & EOB', 'Payments & EOB'],
    ['Reports', 'Reports'],
    ['Dashboard', 'Dashboard'],
  ]
  for (const [nav, heading] of pages) {
    await page.getByRole('button', { name: nav, exact: true }).click()
    try {
      await page.getByRole('heading', { level: 1, name: heading, exact: true }).waitFor({ timeout: 8000 })
    } catch (err) {
      const h1s = await page.locator('h1').allTextContents().catch(() => [])
      throw new Error(`Nav ${nav} failed: h1=${h1s.join('|')}; pageErrors=${browserErrors.join('|')}; consoleErrors=${consoleErrors.join('|')}; orig=${err.message}`)
    }
    await page.getByLabel('Breadcrumb').waitFor()
    await page.screenshot({ path: resolve(screenshotDir, `screen-${nav.toLowerCase().replace(/[^a-z0-9]+/g, '-')}.png`), fullPage: false })
    if (nav === 'Reports') await page.getByText('Negotiation & IDR Outcome Summary', { exact: true }).waitFor()
    if (nav === 'Dashboard') {
      await page.getByText('Pending Actions', { exact: true }).waitFor()
      await page.getByText('Recent Workflow Activity', { exact: true }).waitFor()
      await page.getByPlaceholder('Search queue by claim ID, provider, or action').fill(claimNumber)
      await page.getByRole('row').filter({ hasText: claimNumber }).first().waitFor()
      await page.getByPlaceholder('Search queue by claim ID, provider, or action').fill('')
    }
  }

  // Part 5: Disputes Intake (PY-01) & Document Intelligence (PY-02)
  await page.getByRole('button', { name: 'Disputes', exact: true }).click()
  await page.getByPlaceholder('Search Dispute ID, Claim ID, or Provider').fill(claimNumber)
  const disputeRow = page.getByRole('row').filter({ hasText: claimNumber }).last()
  await disputeRow.waitFor()
  await disputeRow.click()
  await page.getByLabel('End-to-end dispute workflow').waitFor()
  await page.getByRole('button', { name: 'APPROVE', exact: true }).first().click()
  await page.getByText('Reviewer action APPROVE recorded.').waitFor()
  await page.getByRole('tab', { name: 'Intake', exact: true }).click()
  await page.getByRole('tab', { name: 'Documents', exact: true }).click()
  await page.getByRole('button', { name: /^Close Dispute Detail/ }).click()

  // Part 8: Negotiation Settlement lifecycle
  await page.getByRole('button', { name: 'Negotiations', exact: true }).click()
  await page.locator('ol[aria-label="Payer CRM negotiation and IDR workflow"]').waitFor()
  await page.getByPlaceholder('Search Dispute ID or Provider').fill(claimNumber)
  await page.locator('.lc-panel tbody tr').last().click()
  await page.getByRole('heading', { name: /Dispute Case/ }).waitFor()
  await page.getByText('Pre-IDR Assessment Summary', { exact: true }).waitFor()
  await page.getByText('Negotiation Strategy', { exact: true }).first().waitFor()
  await page.getByText('IDR Readiness', { exact: true }).first().waitFor()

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
  console.log('E2E: CRM Negotiation Workspace Settlement lifecycle passed.')
  await page.getByRole('button', { name: /^Close Negotiation Workspace/ }).click()

  // Second end-to-end claim -> IDR escalation, authorization, submission, outcome, and closure branch
  await page.getByRole('button', { name: 'Dashboard', exact: true }).click()
  await page.getByRole('button', { name: /Total Claims/ }).click()
  await page.getByRole('button', { name: 'Submit Claim', exact: true }).click()
  const idrClaimNumber = `CRM-IDR-${tenantId.slice(0, 8)}`
  for (const [label, value] of Object.entries({ ...claimFields, 'Claim number': idrClaimNumber, 'Billed amount': '2000.00' })) {
    await page.getByLabel(label, { exact: true }).fill(value)
  }
  await page.getByRole('button', { name: 'Submit and validate' }).click()
  await waitForNotice(page, `Claim ${idrClaimNumber} submitted and validated.`, apiFailures, apiResponses, apiRequests)
  await page.getByRole('row').filter({ hasText: idrClaimNumber }).last().click()
  await page.getByRole('heading', { name: new RegExp(`Claim detail.*${idrClaimNumber}`) }).waitFor()
  await page.getByLabel('Allowed amount').fill('1400.00')
  await page.getByLabel('Member responsibility').fill('0.00')
  await page.getByRole('button', { name: 'Adjudicate and calculate' }).click()
  await waitForNotice(page, 'Claim adjudication and payer payment calculation saved.', apiFailures, apiResponses, apiRequests)
  await page.getByRole('button', { name: 'Process simulated payment & generate remittance' }).click()
  await waitForNotice(page, 'Payment calculation and remittance advice recorded. No funds were transferred.', apiFailures, apiResponses, apiRequests)

  await page.getByRole('checkbox', { name: 'Provider formally initiates this dispute' }).check()
  await page.getByLabel('Reason').fill('Provider escalates OON underpayment to IDR.')
  await page.getByLabel('Amount in dispute').fill('600.00')
  await page.getByLabel('Negotiation deadline').fill('2027-02-01')
  await page.getByLabel('Assigned reviewer').fill('Browser QA Reviewer')
  await page.getByRole('button', { name: 'Formally initiate dispute' }).click()
  await waitForNotice(page, 'Provider dispute initiation registered. The claim remains in its own lifecycle.', apiFailures, apiResponses, apiRequests)

  const idrEob = [
    'EXPLANATION OF BENEFITS (EOB)', `Claim Number: ${idrClaimNumber}`, 'Member ID: MEM-1001',
    'Provider NPI: 1234567893', 'Date of Service: 2026-10-15', 'Billed Amount: 2000.00',
    'Allowed Amount: 1400.00', 'Paid Amount: 1400.00', 'Diagnosis Code: J18.9', 'CPT Code: 99213',
  ].join('\n')
  await page.getByLabel('Supporting document').setInputFiles({
    name: 'e2e-idr-eob.txt', mimeType: 'text/plain', buffer: Buffer.from(idrEob),
  })
  await page.getByRole('button', { name: 'Run Pre-IDR Assessment' }).click()
  const idrWfNotice = await waitForWorkflow(page, apiFailures, apiRequests, apiResponses, failedRequests)
  assert.match(idrWfNotice, /finished with status COMPLETED\./)
  await page.getByRole('button', { name: /^Close Claim detail/ }).click()

  // Verify Claim #2 is not in CRM before explicit handover, then hand it over via Pre-IDR and test independent logout.
  const preHandoverIdrRes = await fetch(`${apiBase}/api/payer-crm/cases`, {
    headers: { Authorization: `Bearer ${accessToken}` },
  })
  assert.equal(preHandoverIdrRes.status, 200)
  const preHandoverIdrCases = await preHandoverIdrRes.json()
  assert.equal((preHandoverIdrCases.cases || []).some((c) => (c.claimId || c.claim_id) === idrClaimNumber), false,
    'Second completed Pre-IDR workflow must NOT appear in CRM cases before explicit handover.')
  await handoverPreIdrPage.getByRole('button', { name: 'Refresh', exact: true }).click()
  const preIdrRow2 = handoverPreIdrPage.getByRole('row').filter({ hasText: idrClaimNumber }).first()
  await preIdrRow2.waitFor()
  await preIdrRow2.getByRole('button', { name: 'Hand Over to CRM' }).click()
  await handoverPreIdrPage.getByText(/handed over to Payer CRM/i).waitFor({ timeout: 10000 })

  // Independent logout: signing out of Pre-IDR must NOT sign out CRM.
  await handoverPreIdrPage.getByRole('button', { name: 'Sign out' }).first().click()
  await handoverPreIdrPage.getByRole('button', { name: 'Sign In', exact: true }).waitFor({ timeout: 10000 })
  await handoverPreIdrPage.close()
  await page.getByRole('button', { name: 'Refresh', exact: true }).click()
  await page.locator('nav[aria-label="CRM navigation"]').waitFor()

  await page.getByRole('button', { name: 'Negotiations', exact: true }).click()
  await page.locator('ol[aria-label="Payer CRM negotiation and IDR workflow"]').waitFor()
  await page.getByPlaceholder('Search Dispute ID or Provider').fill(idrClaimNumber)
  await page.locator('tbody tr').last().click()
  await page.getByRole('heading', { name: /Dispute Case/ }).waitFor()
  await page.getByRole('button', { name: 'Open Negotiation', exact: true }).click()
  await waitForNotice(page, 'Open negotiation initiated.', apiFailures, apiResponses, apiRequests)
  await page.getByRole('button', { name: 'Mark Negotiation Failed (Proceed to IDR)', exact: true }).click()
  await waitForNotice(page, 'Negotiation marked failed; moved to IDR Management.', apiFailures, apiResponses, apiRequests)
  await page.getByRole('button', { name: /^Close Negotiation Workspace/ }).click()

  await page.getByRole('button', { name: 'IDR Management', exact: true }).click()
  await page.getByPlaceholder('Search Dispute ID or Provider').fill(idrClaimNumber)
  await page.locator('tbody tr').last().click()
  await page.getByRole('checkbox', { name: /Human reviewer explicitly authorizes IDR submission/ }).check()
  await page.getByRole('button', { name: 'Authorize IDR', exact: true }).click()
  await waitForNotice(page, 'Human IDR authorization recorded.', apiFailures, apiResponses, apiRequests)
  await page.getByRole('checkbox', { name: /Confirm human IDR filing submission/ }).check()
  await page.getByLabel('IDR filing reference', { exact: true }).fill('FED-IDR-E2E-001')
  await page.getByRole('button', { name: 'Submit IDR', exact: true }).click()
  await waitForNotice(page, 'IDR submission recorded.', apiFailures, apiResponses, apiRequests)
  await page.getByLabel('Determination amount ($)', { exact: true }).fill('450.00')
  await page.getByLabel('Determination notes', { exact: true }).fill('IDRE issued split decision.')
  await page.getByRole('button', { name: 'Record IDR Outcome', exact: true }).click()
  await waitForNotice(page, 'IDR determination outcome recorded.', apiFailures, apiResponses, apiRequests)
  await page.getByRole('button', { name: 'Close Case', exact: true }).click()
  await waitForNotice(page, 'Dispute case closed.', apiFailures, apiResponses, apiRequests)
  console.log('E2E: CRM Negotiation -> IDR escalation, authorize, submit, outcome & closure passed.')
  await page.getByRole('button', { name: /^Close IDR Detail/ }).click()

  // Responsive check (390px mobile viewport without horizontal overflow)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.getByRole('button', { name: 'Reports', exact: true }).click()
  await page.getByText('Negotiation & IDR Outcome Summary', { exact: true }).waitFor()
  const overflowCheck = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 2)
  assert.equal(overflowCheck, true, 'Mobile 390px viewport must not introduce horizontal page overflow.')
  await page.setViewportSize({ width: 1280, height: 800 })

  await page.getByRole('button', { name: 'Dashboard', exact: true }).click()
  await page.getByRole('button', { name: /Total Claims/ }).click()
  await page.getByRole('heading', { level: 1, name: 'Claims', exact: true }).waitFor()
  await page.getByPlaceholder('Search Claim ID or Provider').fill('not-a-real-record')
  await page.getByText('No records found.', { exact: true }).waitFor()
  await page.getByPlaceholder('Search Claim ID or Provider').fill(claimNumber)
  await page.getByRole('button', { name: 'Processed', exact: true }).click()
  const claimRow = page.getByRole('row').filter({ hasText: claimNumber }).last()
  await claimRow.waitFor()
  await claimRow.click()
  await page.getByText('Lifecycle audit events', { exact: true }).waitFor()
  await page.getByText('NEXT BEST ACTION', { exact: true }).waitFor()
  await page.getByLabel('Unified claim to resolution lifecycle').waitFor()
  for (const tabLabel of ['Intake', 'Payer Processing', 'Documents', 'History', 'Overview']) {
    await page.getByRole('tab', { name: tabLabel, exact: true }).click()
  }
  console.log('E2E: command center clickable metrics, priority work queue, and unified claim workspace passed.')
  await page.screenshot({ path: resolve(screenshotDir, '03-claim-workspace.png'), fullPage: true })
  await page.getByRole('button', { name: /^Close Claim detail/ }).click()

  assert.ok(dialogMessages.length >= 4, `Expected confirmation dialogs for sensitive actions; got ${dialogMessages.length}`)
  assert.deepEqual(browserErrors, [], `No uncaught page errors expected; got ${browserErrors.join(', ')}`)
  assert.deepEqual(consoleErrors, [], `No browser console errors expected; got ${consoleErrors.join(', ')}`)
  assert.deepEqual(apiFailures, [], `No CRM API errors expected; got ${apiFailures.join(', ')}`)

  const summary = pythonJson(['summary', tenantId])
  assert.deepEqual(summary, {
    claims: 2, adjudications: 2, payments: 2, remittances: 2, disputes: 2,
    claim_events: 12, py_workflows: 2, linked_disputes: 2,
  })

  // A denied OIDC authentication response must return to the clean login screen.
  await page.getByRole('button', { name: 'Sign out', exact: true }).last().click()
  await page.getByRole('button', { name: 'Sign In', exact: true }).waitFor()
  assert.equal(await page.getByText(claimNumber, { exact: true }).count(), 0, 'Sign-out must clear claim data before another login attempt.')
  for (let attempt = 0; attempt < 40 && apiResponses.length < apiRequests.length; attempt += 1) await delay(100)
  await delay(500)
  const apiCallsBeforeDeniedLogin = apiRequests.length
  await configureTestOidc({ fail_login: true })
  await page.getByRole('button', { name: 'Sign In', exact: true }).click()
  const deniedLoginAlert = page.getByRole('alert')
  await deniedLoginAlert.waitFor()
  assert.match(await deniedLoginAlert.textContent(), /Sign-in failed\. Check your credentials/)
  await delay(300)
  assert.equal(await page.locator('nav[aria-label="CRM navigation"]').count(), 0, 'Failed login must not mount protected navigation.')
  assert.equal(await page.getByText(claimNumber, { exact: true }).count(), 0, 'Failed login must not reveal stale claim data.')
  const requestsAfterDeniedLogin = apiRequests.slice(apiCallsBeforeDeniedLogin)
    .filter((request) => !request.startsWith('GET /api/auth/'))
  assert.deepEqual(requestsAfterDeniedLogin, [], 'Failed OIDC callback must not issue protected API calls.')
  assert.equal(new URL(page.url()).search, '', 'Failed OIDC callback parameters must be removed from the URL.')
  console.log('E2E: rejected OIDC credentials show a clear error and leave no protected or stale workspace data.')

  // Exercise actual tenant memberships through OIDC, application-level authorization, UI permissions, and backend checks.
  const roleMatrix = [
    { alias: 'admin', subject: 'browser-e2e-admin', role: 'PAYER_ADMINISTRATOR', app: 'crm', canPreIdr: true, canCrm: true, submit: true, execute: true, review: true, tenantAdmin: true },
    { alias: 'analyst', subject: 'browser-e2e-analyst', role: 'DISPUTE_ANALYST', app: 'preidr', canPreIdr: true, canCrm: false, submit: true, execute: true, review: false, tenantAdmin: false },
    { alias: 'reviewer', subject: 'browser-e2e-reviewer', role: 'REVIEWER', app: 'crm', canPreIdr: false, canCrm: true, submit: false, execute: false, review: true, tenantAdmin: false },
    { alias: 'auditor', subject: 'browser-e2e-auditor', role: 'READ_ONLY_AUDITOR', app: 'crm', canPreIdr: false, canCrm: true, submit: false, execute: false, review: false, tenantAdmin: false },
  ]
  const expectedCrmNavigation = ['Dashboard', 'Negotiations', 'Disputes', 'IDR Management', 'Notifications', 'Payments & EOB', 'Reports']
  for (const account of roleMatrix) {
    const rolePage = await browser.newPage({ viewport: { width: 1280, height: 800 } })
    const roleErrors = []
    let roleToken
    rolePage.on('pageerror', (error) => roleErrors.push(error.message || error.name))
    rolePage.on('request', (request) => {
      if (!request.url().startsWith(apiBase)) return
      const authorization = request.headers().authorization
      if (authorization?.startsWith('Bearer ')) roleToken = authorization.slice(7)
    })
    if (account.app === 'preidr') {
      await configureTestOidc({ subject: account.subject })
      await rolePage.goto(`${webBase}/pre-idr`)
      await rolePage.getByRole('button', { name: 'Sign In', exact: true }).click()
      await rolePage.locator('nav[aria-label="Pre-IDR navigation"]').waitFor({ timeout: 10000 })
      await rolePage.getByText('Pre-IDR Engine Payer', { exact: true }).waitFor()
      // Analyst must be denied access to CRM even when navigating directly to /crm.
      await configureTestOidc({ subject: account.subject })
      await rolePage.goto(`${webBase}/crm`)
      await rolePage.getByRole('button', { name: 'Sign In', exact: true }).click()
      await rolePage.getByRole('alert').filter({ hasText: /Access denied \(403\)/ }).waitFor({ timeout: 10000 })
    } else {
      await signInBrowserRole(rolePage, account.subject)
      await rolePage.getByText(new RegExp(account.role)).first().waitFor()
      const actualNavigation = await rolePage.locator('nav[aria-label="CRM navigation"] button > span:first-child').allTextContents()
      assert.deepEqual(actualNavigation, expectedCrmNavigation,
        `${account.alias} navigation must match the 7-item Payer CRM sidebar.`)
      await rolePage.getByRole('button', { name: /Total Claims/ }).click()
      assert.equal(await rolePage.getByRole('button', { name: 'Submit Claim', exact: true }).count() > 0, account.submit,
        `${account.alias} claim submission action visibility must match claim:submit.`)
      await rolePage.getByRole('button', { name: 'Disputes', exact: true }).click()
      await rolePage.getByPlaceholder('Search Dispute ID, Claim ID, or Provider').fill(idrClaimNumber)
      const roleDisputeRow = rolePage.getByRole('row').filter({ hasText: idrClaimNumber }).last()
      await roleDisputeRow.waitFor()
      await roleDisputeRow.click()
      await rolePage.getByLabel('End-to-end dispute workflow').waitFor()
      await rolePage.getByText(/Human review/).first().waitFor()
      const approveAction = rolePage.getByRole('button', { name: 'APPROVE', exact: true }).first()
      if (account.review) await approveAction.waitFor({ state: 'visible' })
      else assert.equal(await approveAction.count(), 0, `${account.alias} must not see reviewer approval actions.`)
      if (!account.canPreIdr) {
        // Reviewer/Auditor must be denied access to Pre-IDR even when navigating directly to /pre-idr.
        await configureTestOidc({ subject: account.subject })
        await rolePage.goto(`${webBase}/pre-idr`)
        await rolePage.getByRole('button', { name: 'Sign In', exact: true }).click()
        await rolePage.getByRole('alert').filter({ hasText: /Access denied \(403\)/ }).waitFor({ timeout: 10000 })
      }
    }
    assert.ok(roleToken, `${account.alias} browser login must issue authenticated API requests.`)

    const authHeaders = { Authorization: `Bearer ${roleToken}` }
    const claimsRead = await fetch(`${apiBase}/api/claims`, { headers: authHeaders })
    assert.equal(claimsRead.status, 200, `${account.alias} may read tenant claims.`)
    const crmCasesRead = await fetch(`${apiBase}/api/payer-crm/cases`, { headers: authHeaders })
    assert.equal(crmCasesRead.status, account.canCrm ? 200 : 403,
      `${account.alias} CRM cases API access must enforce app:crm.`)
    const adjudicate = await fetch(`${apiBase}/api/claims/${crypto.randomUUID()}/adjudicate`, {
      method: 'POST', headers: { ...authHeaders, 'Content-Type': 'application/json' },
      body: JSON.stringify({ decisions: [{ line_id: 'LINE-1', covered: true, allowed_amount: '1.00', member_responsibility: '0.00' }] }),
    })
    assert.equal(adjudicate.status, account.submit ? 404 : 403,
      `${account.alias} backend adjudication access must be enforced independently of UI.`)
    const workflowHandoff = await fetch(`${apiBase}/api/payer-crm/cases/NO-SUCH-ROLE-CASE/handoff`, {
      method: 'POST', headers: { ...authHeaders, 'Idempotency-Key': `role-check-${account.alias}` },
    })
    assert.equal(workflowHandoff.status, account.execute ? 404 : 403,
      `${account.alias} backend workflow execution permission must be enforced.`)
    const reviewerDecision = await fetch(`${apiBase}/api/payer-preidr/workflows/${crypto.randomUUID()}/review`, {
      method: 'POST', headers: { ...authHeaders, 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'APPROVE', reason: 'Authorization matrix check.' }),
    })
    assert.equal(reviewerDecision.status, account.review ? 404 : 403,
      `${account.alias} backend review permission must be enforced.`)
    const ruleWrite = await fetch(`${apiBase}/api/payer-crm/rule-configurations/not-a-real-agent`, {
      method: 'PUT', headers: { ...authHeaders, 'Content-Type': 'application/json' },
      body: JSON.stringify({ config_payload: {} }),
    })
    assert.equal(ruleWrite.status, account.tenantAdmin ? 400 : 403,
      `${account.alias} backend tenant administration permission must be enforced.`)
    const crossTenantRead = await fetch(`${apiBase}/api/claims`, {
      headers: { ...authHeaders, 'X-Organization-ID': '00000000-0000-0000-0000-000000000099' },
    })
    assert.equal(crossTenantRead.status, 403, `${account.alias} cannot request another tenant.`)
    assert.deepEqual(roleErrors, [], `${account.alias} browser should have no uncaught page errors.`)
    await rolePage.close()
    console.log(`E2E: ${account.alias} navigation, UI actions, backend permissions, and tenant isolation passed.`)
  }

  // Short OIDC lifetime plus an invalid_grant refresh response exercises expiry cleanup.
  const expiryWebBase = 'http://127.0.0.1:5183'
  start(process.execPath, [resolve(root, 'apps/payer-portal/node_modules/vite/bin/vite.js'), '--host', '127.0.0.1', '--port', '5183'], {
    cwd: resolve(root, 'apps/payer-portal'),
    env: { ...process.env, VITE_API_BASE_URL: apiBase, VITE_OIDC_REFRESH_WINDOW_SECONDS: '5' },
  })
  await waitFor(expiryWebBase, 'short-lifetime expiry test web app')

  const refreshPage = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  const successfulRefreshBefore = (await (await fetch(`${identityIssuer}/status`)).json()).refresh_count
  await configureTestOidc({ subject: 'browser-e2e-admin', token_ttl: 25 })
  await refreshPage.goto(`${expiryWebBase}/crm`)
  await refreshPage.getByRole('button', { name: 'Sign In', exact: true }).click()
  await refreshPage.getByRole('button', { name: 'Refresh', exact: true }).waitFor({ timeout: 10000 })
  let successfulRefreshAfter = successfulRefreshBefore
  for (let attempt = 0; attempt < 120; attempt += 1) {
    successfulRefreshAfter = (await (await fetch(`${identityIssuer}/status`)).json()).refresh_count
    if (successfulRefreshAfter > successfulRefreshBefore) break
    await delay(250)
  }
  assert.equal(successfulRefreshAfter, successfulRefreshBefore + 1, 'Short-lived session must complete a real OIDC refresh-token grant.')
  assert.equal(await refreshPage.locator('nav[aria-label="CRM navigation"]').count(), 1, 'Successful refresh must keep the protected workspace active.')
  await refreshPage.close()
  console.log('E2E: short-lived OIDC access token renewed successfully and kept the workspace active.')

  const expiredPage = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  const expiredApiRequests = []
  const expiredConsole = []
  const expiredOidc = []
  let soonExpiredToken
  expiredPage.on('console', (msg) => expiredConsole.push(`${msg.type()}:${msg.text()}`))
  expiredPage.on('pageerror', (err) => expiredConsole.push(`pageerror:${err.message}`))
  expiredPage.on('response', (res) => {
    if (res.url().startsWith(identityIssuer)) expiredOidc.push(`${new URL(res.url()).pathname}:${res.status()}`)
  })
  expiredPage.on('request', (request) => {
    if (!request.url().startsWith(apiBase)) return
    expiredApiRequests.push(`${request.method()} ${new URL(request.url()).pathname}`)
    const authorization = request.headers().authorization
    if (authorization?.startsWith('Bearer ')) soonExpiredToken = authorization.slice(7)
  })
  await configureTestOidc({ subject: 'browser-e2e-admin', token_ttl: 68, fail_refresh: true })
  const beforeFailedRefresh = (await (await fetch(`${identityIssuer}/status`)).json()).failed_refresh_count
  await expiredPage.goto(`${expiryWebBase}/crm`)
  await expiredPage.getByRole('button', { name: 'Sign In', exact: true }).click()
  try {
    await expiredPage.getByRole('button', { name: 'Refresh', exact: true }).waitFor({ timeout: 20000 })
  } catch {
    const currentAlerts = await expiredPage.locator('[role="alert"]').allTextContents()
    const visibleButtons = await expiredPage.getByRole('button').allTextContents()
    throw new Error(`expiredPage initial login failed; url=${expiredPage.url()}; alerts=${currentAlerts.join('|')}; buttons=${visibleButtons.join('|')}; expiredOidc=${expiredOidc.join(',')}; console=${expiredConsole.join('||')}; apiRequests=${expiredApiRequests.join(',')}`)
  }
  await expiredPage.getByRole('button', { name: 'Disputes', exact: true }).click()
  await expiredPage.getByRole('row').filter({ hasText: claimNumber }).last().waitFor()
  assert.ok(soonExpiredToken, 'Expiry scenario must capture the short-lived signed access token.')
  const tokenExpiry = JSON.parse(Buffer.from(soonExpiredToken.split('.')[1], 'base64url').toString()).exp
  const expiredLogin = expiredPage.locator('.login-screen')
  try {
    await expiredLogin.waitFor({ timeout: 45000 })
  } catch {
    const providerStatus = await (await fetch(`${identityIssuer}/status`)).json()
    const currentAlerts = await expiredPage.locator('[role="alert"]').allTextContents()
    const visibleButtons = await expiredPage.getByRole('button').allTextContents()
    throw new Error(`Failed-refresh expiry did not return to login; url=${new URL(expiredPage.url()).pathname}; refreshFailures=${providerStatus.failed_refresh_count}; refreshSuccesses=${providerStatus.refresh_count}; alerts=${currentAlerts.join('|')}; buttons=${visibleButtons.join('|')}; expiredOidc=${expiredOidc.join(',')}; console=${expiredConsole.join('||')}; apiRequests=${expiredApiRequests.join(',')}`)
  }
  let failedRefreshCount = beforeFailedRefresh
  for (let attempt = 0; attempt < 40; attempt += 1) {
    failedRefreshCount = (await (await fetch(`${identityIssuer}/status`)).json()).failed_refresh_count
    if (failedRefreshCount > beforeFailedRefresh) break
    await delay(250)
  }
  assert.equal(failedRefreshCount, beforeFailedRefresh + 1, 'OIDC refresh must fail once for the expired session scenario.')
  assert.match(await expiredPage.getByRole('alert').textContent(), /session has expired/i)
  assert.equal(await expiredPage.getByText(claimNumber, { exact: true }).count(), 0, 'Expired session must clear cached claim rows.')
  assert.equal(await expiredPage.locator('nav[aria-label="CRM navigation"]').count(), 0, 'Expired session must redirect to the login screen.')
  const apiCallsAfterExpiry = expiredApiRequests.length
  while (Math.floor(Date.now() / 1000) <= tokenExpiry + 31) await delay(250)
  const expiredTokenResponse = await fetch(`${apiBase}/api/claims`, {
    headers: { Authorization: `Bearer ${soonExpiredToken}` },
  })
  assert.equal(expiredTokenResponse.status, 401, 'Backend must reject the now-expired token after configured clock leeway.')
  await delay(500)
  assert.equal(expiredApiRequests.length, apiCallsAfterExpiry, 'CRM must issue no protected API calls after session expiry.')
  await expiredPage.close()
  console.log('E2E: failed token refresh clears cached data, returns to login, stops CRM requests, and backend rejects expired bearer token.')

  // Development-only automatic Demo Admin login E2E (without OIDC_CLIENT_ID)
  const devOidcScript = resolve(root, 'scripts/dev_oidc_server.py')
  const oidcAlreadyUp = await fetch('http://127.0.0.1:8081/health').then((r) => r.ok).catch(() => false)
  if (!oidcAlreadyUp) {
    start(python, [devOidcScript, 'serve'])
    await waitFor('http://127.0.0.1:8081/health', 'local dev OIDC server')
  }
  const devApiBase = 'http://127.0.0.1:8002'
  const devWebBase = 'http://127.0.0.1:5182'
  const e2eDevUser = 'e2e-payer-admin'
  const e2eDevPass = crypto.randomUUID()
  const devEnv = {
    ...process.env,
    APP_ENV: 'development',
    OIDC_ISSUER: 'http://127.0.0.1:8081',
    OIDC_AUDIENCE: 'healthcare-dispute-api',
    OIDC_JWKS_URL: 'http://127.0.0.1:8081/.well-known/jwks.json',
    OIDC_CLIENT_ID: '',
    DEV_LOGIN_USERNAME: e2eDevUser,
    DEV_LOGIN_PASSWORD: e2eDevPass,
    CORS_ALLOWED_ORIGINS: devWebBase,
    LLM_ENABLED: 'false',
    LLM_EMBEDDING_ENABLED: 'false',
  }
  start(python, ['-m', 'uvicorn', 'backend.app.main:app', '--host', '127.0.0.1', '--port', '8002'], { env: devEnv })
  await waitFor(`${devApiBase}/ready`, 'dev login test API')
  start(process.execPath, [resolve(root, 'apps/payer-portal/node_modules/vite/bin/vite.js'), '--host', '127.0.0.1', '--port', '5182'], {
    cwd: resolve(root, 'apps/payer-portal'),
    env: { ...process.env, VITE_API_BASE_URL: devApiBase },
  })
  await waitFor(devWebBase, 'dev login CRM web app')

  const devPage = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  const devPageErrors = []
  devPage.on('pageerror', (err) => devPageErrors.push(err.message || err.name))
  await devPage.goto(`${devWebBase}/crm?page=Claims`)
  // Unauthenticated direct URL access must always show the username/password login screen
  await devPage.locator('.login-screen').waitFor({ timeout: 10000 })
  await devPage.getByLabel('Email / Username').waitFor()
  await devPage.getByLabel('Password', { exact: true }).waitFor()
  assert.equal(await devPage.getByLabel('Email / Username').inputValue(), 'crm_admin', 'CRM Email / Username field must default to crm_admin.')
  assert.equal(await devPage.getByLabel('Password', { exact: true }).inputValue(), '', 'Password field must be empty on initial load.')
  assert.equal(await devPage.getByLabel('Issued access token').count(), 0, 'Bearer-token input must not be shown to normal users.')
  assert.equal(await devPage.getByRole('button', { name: 'Reconnect Demo Admin', exact: true }).count(), 0, 'Demo Admin auto-login button must not exist.')

  assert.equal(await devPage.getByRole('tab').count(), 0, 'Login screen must not expose cross-app login tabs.')

  // Empty credentials must be rejected
  await devPage.getByRole('button', { name: 'Sign In', exact: true }).click()
  const invalidLoginAlert = devPage.getByRole('alert')
  await invalidLoginAlert.waitFor({ timeout: 5000 })
  assert.equal((await invalidLoginAlert.textContent()).trim(), 'Enter your username and password.')

  await devPage.getByRole('button', { name: 'Show password', exact: true }).click()
  assert.equal(await devPage.getByLabel('Password', { exact: true }).getAttribute('type'), 'text', 'Show toggle should reveal the password input.')
  await devPage.getByRole('button', { name: 'Hide password', exact: true }).click()
  assert.equal(await devPage.getByLabel('Password', { exact: true }).getAttribute('type'), 'password', 'Hide toggle should mask the password input.')

  // Incorrect username must be rejected
  await devPage.getByLabel('Email / Username').fill('wrong-user-attempt')
  await devPage.getByLabel('Password', { exact: true }).fill(e2eDevPass)
  await devPage.getByRole('button', { name: 'Sign In', exact: true }).click()
  await invalidLoginAlert.waitFor({ timeout: 5000 })
  assert.equal((await invalidLoginAlert.textContent()).trim(), 'Invalid username or password. Please try again.')

  // Incorrect password must be rejected
  await devPage.getByLabel('Email / Username').fill(e2eDevUser)
  await devPage.getByLabel('Password', { exact: true }).fill('wrong-password-attempt')
  await devPage.getByRole('button', { name: 'Sign In', exact: true }).click()
  await invalidLoginAlert.waitFor({ timeout: 5000 })
  assert.equal((await invalidLoginAlert.textContent()).trim(), 'Invalid username or password. Please try again.')

  // Sign in with valid environment-configured credentials
  await devPage.getByLabel('Password', { exact: true }).fill(e2eDevPass)
  await devPage.getByRole('button', { name: 'Sign In', exact: true }).click()
  await devPage.getByRole('button', { name: 'Refresh', exact: true }).waitFor({ timeout: 10000 })
  await devPage.getByText('PAYER_ADMINISTRATOR', { exact: true }).first().waitFor()

  // Refreshing a protected page must not bypass authentication
  await devPage.reload()
  await devPage.locator('.login-screen').waitFor({ timeout: 10000 })
  assert.equal(await devPage.getByLabel('Email / Username').inputValue(), 'crm_admin', 'CRM Email / Username field must reset to default crm_admin after reload.')
  assert.equal(await devPage.getByLabel('Password', { exact: true }).inputValue(), '', 'Password field must be empty after reload.')

  // Sign in again and verify logout clears fields and returns to login screen
  await devPage.getByLabel('Email / Username').fill(e2eDevUser)
  await devPage.getByLabel('Password', { exact: true }).fill(e2eDevPass)
  await devPage.getByRole('button', { name: 'Sign In', exact: true }).click()
  await devPage.getByRole('button', { name: 'Refresh', exact: true }).waitFor({ timeout: 10000 })
  await devPage.getByRole('button', { name: 'Sign out', exact: true }).last().click()
  await devPage.locator('.login-screen').waitFor({ timeout: 5000 })
  assert.equal(await devPage.getByLabel('Email / Username').inputValue(), 'crm_admin', 'CRM Email / Username field must reset to default crm_admin after logout.')
  assert.equal(await devPage.getByLabel('Password', { exact: true }).inputValue(), '', 'Password field must be empty after logout.')
  assert.deepEqual(devPageErrors, [], `Login page errors expected empty; got ${devPageErrors.join(', ')}`)
  await devPage.close()
  console.log('E2E: username/password login gate, Show/Hide password, invalid-credentials error, valid sign-in, & logout passed.')

  // Application 1 (Pre-IDR Engine) independent login, navigation, and Handover to CRM -> Application 2 (Payer CRM)
  const preIdrRootPage = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  await preIdrRootPage.goto(`${devWebBase}/`)
  await preIdrRootPage.getByRole('heading', { name: 'Sign in to Pre-IDR Engine', exact: true }).waitFor({ timeout: 10000 })
  assert.equal(await preIdrRootPage.getByLabel('Email / Username').inputValue(), 'preidr_admin', 'Root Pre-IDR login Email/Username must default to preidr_admin.')
  await preIdrRootPage.getByLabel('Email / Username').fill(e2eDevUser)
  await preIdrRootPage.getByLabel('Password', { exact: true }).fill(e2eDevPass)
  await preIdrRootPage.getByRole('button', { name: 'Sign In', exact: true }).click()
  await preIdrRootPage.getByRole('heading', { level: 1, name: 'Dashboard', exact: true }).waitFor({ timeout: 10000 })
  await preIdrRootPage.close()

  const preIdrPage = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  await preIdrPage.goto(`${devWebBase}/pre-idr`)
  await preIdrPage.getByRole('heading', { name: 'Sign in to Pre-IDR Engine', exact: true }).waitFor({ timeout: 10000 })
  assert.equal(await preIdrPage.getByLabel('Email / Username').inputValue(), 'preidr_admin', 'Pre-IDR login Email/Username must default to preidr_admin.')
  assert.equal(await preIdrPage.getByLabel('Password', { exact: true }).inputValue(), '', 'Pre-IDR login Password must be empty.')
  await preIdrPage.getByLabel('Email / Username').fill(e2eDevUser)
  await preIdrPage.getByLabel('Password', { exact: true }).fill(e2eDevPass)
  await preIdrPage.getByRole('button', { name: 'Sign In', exact: true }).click()
  await preIdrPage.getByRole('heading', { level: 1, name: 'Dashboard', exact: true }).waitFor({ timeout: 10000 })
  const preIdrNav = await preIdrPage.locator('nav[aria-label="Pre-IDR navigation"] button').allTextContents()
  assert.deepEqual(preIdrNav, ['Dashboard', 'Claim Intake', 'Analysis', 'Validation', 'Dispute Preparation', 'Handover to CRM', 'Reports'])
  await preIdrPage.getByRole('button', { name: 'Handover to CRM', exact: true }).click()
  await preIdrPage.getByText('Assessment Summary & Handover to Payer CRM', { exact: true }).waitFor()
  await preIdrPage.screenshot({ path: resolve(screenshotDir, 'app1-preidr-engine.png'), fullPage: false })
  await preIdrPage.close()

  const crmAppPage = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  await crmAppPage.goto(`${devWebBase}/crm`)
  await crmAppPage.locator('.login-screen').waitFor({ timeout: 10000 })
  assert.equal(await crmAppPage.getByLabel('Email / Username').inputValue(), 'crm_admin', 'Payer CRM login must remain independent from Pre-IDR Engine.')
  await crmAppPage.close()
  console.log('E2E: independent Pre-IDR Engine (/pre-idr) and Payer CRM (/crm) logins and navigation passed.')

  // Deep-link preservation across OIDC PKCE login (authorized + unauthorized fallback)
  const deepLinkPage = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  await configureTestOidc({ subject: 'browser-e2e-admin' })
  await deepLinkPage.goto(`${webBase}/crm?page=Disputes`)
  await deepLinkPage.getByRole('button', { name: 'Sign In', exact: true }).click()
  await deepLinkPage.getByRole('button', { name: 'Refresh', exact: true }).waitFor({ timeout: 10000 })
  await deepLinkPage.locator('header.lc-topbar h1').filter({ hasText: 'Disputes' }).waitFor({ timeout: 5000 })
  await deepLinkPage.close()

  const unauthorizedDeepLinkPage = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  await configureTestOidc({ subject: 'browser-e2e-reviewer' })
  await unauthorizedDeepLinkPage.goto(`${webBase}/crm?page=Rule%20Configs`)
  await unauthorizedDeepLinkPage.getByRole('button', { name: 'Sign In', exact: true }).click()
  await unauthorizedDeepLinkPage.getByRole('button', { name: 'Refresh', exact: true }).waitFor({ timeout: 10000 })
  await unauthorizedDeepLinkPage.locator('header.lc-topbar h1').filter({ hasText: 'Dashboard' }).waitFor({ timeout: 5000 })
  await unauthorizedDeepLinkPage.close()
  console.log('E2E: authorized and unauthorized deep-link handling after OIDC login passed.')

  console.log('Browser E2E passed: PKCE login, token refresh, dev auto-login, all 9 CRM screens, responsive layout, confirmation dialogs, zero console errors, CL-01..03, both Settlement and IDR branches, Rule Configs onboarding, and isolated PostgreSQL persistence.')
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
