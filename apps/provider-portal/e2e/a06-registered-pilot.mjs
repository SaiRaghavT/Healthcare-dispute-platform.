import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import { setTimeout as delay } from 'node:timers/promises';

const require = createRequire(import.meta.url);
const { A06_LIVE_CLAIM_REFERENCE: reference, A06_LIVE_CLAIM_ID: claimId, A06_LIVE_EVENT_ID: eventId,
  A06_LIVE_EMAIL: email, A06_LIVE_PASSWORD: password, VITE_BACKEND_TARGET: backend } = process.env;
assert(reference && claimId && eventId && email && password && /^http:\/\/127\.0\.0\.1:\d+$/.test(backend ?? ''), 'Use the guarded PostgreSQL harness');
const { chromium } = require(process.env.PROVIDER_PREIDR_PLAYWRIGHT_MODULE || 'playwright');
const base = '/api/v1/provider-preidr/deadline-intelligence';
const portal = 'http://127.0.0.1:5188';
const vite = spawn(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', '5188', '--strictPort'],
  { stdio: 'inherit' });
let browser;
try {
  for (let attempt = 0; ; attempt++) {
    assert.equal(vite.exitCode, null, 'Vite stopped before startup');
    try {
      if ((await fetch(`${portal}/@vite/client`)).ok) break;
    } catch (error) {
      if (!(error instanceof TypeError)) throw error;
    }
    assert(attempt < 120, 'Portal startup timed out');
    await delay(250);
  }

  browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.setDefaultTimeout(12_000);

  async function selectClaim() {
    await page.getByRole('heading', { name: 'Claim operations dashboard' }).waitFor();
    const registrations = page.getByRole('region', { name: 'Recent registered claims' });
    await registrations.getByRole('row', { name: new RegExp(reference) }).waitFor();
    assert.equal(await registrations.getByRole('row').count(), 2);
    await registrations.getByText('Ready for analysis', { exact: true }).waitFor();
    await page.getByRole('region', { name: 'Recent intake receipts' }).getByText('approved', { exact: true }).waitFor();
    await page.getByText('Registered claims', { exact: true }).locator('..').getByText('1', { exact: true }).waitFor();
    await page.getByRole('button', { name: 'Claims', exact: true }).click();
    const review = page.getByRole('region', { name: 'Claims', exact: true });
    await review.getByLabel('Claim reference').fill(reference);
    const list = page.waitForResponse(res => new URL(res.url()).pathname.endsWith('/registered-claims'));
    await review.getByRole('button', { name: 'Search claims' }).click();
    assert((await list).ok());
    const evidenceResponse = page.waitForResponse(res => new URL(res.url()).pathname === `${base}/claims/${claimId}/evidence`);
    await review.getByRole('button', { name: reference, exact: true }).click();
    const evidence = await evidenceResponse;
    assert(evidence.ok());
    assert.equal((await evidence.json()).facts.remittance_date.event_id, eventId);
    await review.getByText(/synthetic remittance/).first().waitFor();
    const analysisResponse = page.waitForResponse(res => new URL(res.url()).pathname.endsWith('/analysis/history'));
    await review.getByRole('button', { name: 'Load latest analysis' }).click();
    const analysis = await analysisResponse;
    assert(analysis.ok(), await analysis.text());
    assert.equal((await analysis.json()).items[0].financial.paid_amount_effective, '100.00');
    return review;
  }

  await page.goto(portal);
  await page.locator('#work-email').fill(email);
  await page.locator('#provider-password').fill(password);
  const loginResponse = page.waitForResponse(res => new URL(res.url()).pathname === '/api/v1/auth/login');
  await page.getByRole('button', { name: 'Log In', exact: true }).click();
  assert((await loginResponse).ok(), 'The backend must authenticate the reviewer');
  const dashboard = page.getByRole('heading', { name: 'Claim operations dashboard' });
  await dashboard.waitFor();
  await page.reload();
  await dashboard.waitFor();
  assert.equal(await page.getByRole('button', { name: 'Log In', exact: true }).count(), 0);

  await page.context().clearCookies({ name: 'preidr_access' });
  const refreshed = page.waitForResponse(res => new URL(res.url()).pathname === '/api/v1/auth/refresh');
  await page.reload();
  assert((await refreshed).ok(), 'An expired access cookie must use the refresh session');
  await dashboard.waitFor();

  await page.route('**/api/v1/auth/me', route => route.fulfill({
    status: 503, json: { detail: 'Temporary backend outage' },
  }), { times: 1 });
  await page.reload();
  await page.getByRole('heading', { name: 'Could not verify your session' }).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Log In', exact: true }).count(), 0);
  await page.getByRole('button', { name: 'Retry session check' }).click();
  await dashboard.waitFor();

  let review = await selectClaim();
  const previewResponse = page.waitForResponse(res => new URL(res.url()).pathname === `${base}/evaluate`);
  await review.getByRole('button', { name: 'Preview deadlines' }).click();
  const preview = await previewResponse;
  assert(preview.ok(), await preview.text());
  const evaluation = await preview.json();
  const milestone = evaluation.milestones.find(item => item.trigger_evidence?.event_id === eventId);
  assert(milestone, 'The reviewed event must be the deadline trigger');
  const regulatorySource = review.getByRole('link', { name: milestone.applied_rule.source_title, exact: true }).first();
  await regulatorySource.waitFor();
  assert.equal(await regulatorySource.getAttribute('href'), milestone.applied_rule.source_url);

  const saveResponse = page.waitForResponse(res => res.request().method() === 'POST'
    && new URL(res.url()).pathname === `${base}/assessments`);
  await review.getByRole('button', { name: 'Save assessment' }).click();
  const save = await saveResponse;
  assert(save.ok(), await save.text());
  const snapshot = await save.json();
  assert.deepEqual(snapshot.result.milestones, evaluation.milestones);
  await review.getByText(`Saved assessment ${snapshot.assessment_id}`, { exact: true }).waitFor();

  await page.reload();
  review = await selectClaim();
  const historyResponse = page.waitForResponse(res => new URL(res.url()).pathname === `${base}/claims/${claimId}/assessments`);
  await review.getByRole('button', { name: 'Load saved assessments' }).click();
  const history = await historyResponse;
  assert(history.ok(), await history.text());
  assert.deepEqual((await history.json()).find(item => item.assessment_id === snapshot.assessment_id), snapshot);
  await review.getByRole('button', { name: new RegExp(`Open assessment ${snapshot.assessment_id}`) }).click();
  await review.getByText(`Saved assessment ${snapshot.assessment_id}`, { exact: true }).waitFor();
  await review.getByText(/Evidence: synthetic remittance/).first().waitFor();
  const logoutResponse = page.waitForResponse(res => new URL(res.url()).pathname === '/api/v1/auth/logout');
  await page.getByRole('button', { name: 'Sign Out' }).click();
  assert((await logoutResponse).ok());
  await page.getByRole('button', { name: 'Log In', exact: true }).waitFor();
  await page.reload();
  await page.getByRole('button', { name: 'Log In', exact: true }).waitFor();
  console.log('Live A06 browser pilot passed');
} finally {
  await browser?.close();
  vite.kill();
}
