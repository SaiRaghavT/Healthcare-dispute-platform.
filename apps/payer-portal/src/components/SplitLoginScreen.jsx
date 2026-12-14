import { useState } from 'react'
import { loginWithCredentials } from '../services/crmApi'
import { getOidcManager } from '../services/oidcClient'

const APP_INFO = {
  preidr: {
    tabLabel: 'Pre-IDR',
    heading: 'Pre-IDR Engine',
    description: 'Prepare disputes before they move to CRM.',
    loginHeading: 'Sign in to Pre-IDR Engine',
    steps: [
      { title: '01 — Dispute Intake', detail: 'Register and validate disputes.' },
      { title: '02 — AI Analysis', detail: 'Analyze documents, claims, QPA and payments.' },
      { title: '03 — Readiness', detail: 'Check eligibility, deadlines and evidence.' },
    ],
  },
  crm: {
    tabLabel: 'CRM',
    heading: 'Payer CRM',
    description: 'Manage handed-over disputes through negotiation, IDR, and closure.',
    loginHeading: 'Sign in to Payer CRM',
    steps: [
      { title: '01 — Case Review & Communication', detail: 'Review Pre-IDR packages and provider follow-ups.' },
      { title: '02 — Negotiation & Settlement', detail: 'Manage offers, counteroffers, and agreements.' },
      { title: '03 — IDR & Closure', detail: 'Track formal IDR, payments, and case closure.' },
    ],
  },
}

const DEFAULT_FORM_STATE = {
  preidr: { username: 'admin@gmail.com', password: '', showPassword: false },
  crm: { username: 'admin@gmail.com', password: '', showPassword: false },
}

export default function SplitLoginScreen({
  defaultApp = 'preidr',
  oidcReady = false,
  autoConnecting = false,
  externalError = '',
  onClearExternalError,
  onCredentialSuccess,
  standaloneApp = null,
}) {
  const selectedApp = defaultApp === 'crm' ? 'crm' : 'preidr'
  const [formState, setFormState] = useState(() => ({
    preidr: { ...DEFAULT_FORM_STATE.preidr },
    crm: { ...DEFAULT_FORM_STATE.crm },
  }))
  const [busy, setBusy] = useState(false)
  const [localError, setLocalError] = useState('')

  const info = APP_INFO[selectedApp]
  const currentForm = formState[selectedApp]
  const activeError = localError || externalError

  const updateCurrentForm = (patch) => {
    setFormState((prev) => ({
      ...prev,
      [selectedApp]: { ...prev[selectedApp], ...patch },
    }))
  }

  const resolveRedirectPath = (targetApp) => {
    if (standaloneApp) return window.location.pathname
    return targetApp === 'preidr' ? '/pre-idr' : '/crm'
  }

  const handleSubmit = async (event) => {
    event.preventDefault()
    if (busy) return
    setLocalError('')
    onClearExternalError?.()

    if (oidcReady) {
      setBusy(true)
      try {
        const redirectPath = resolveRedirectPath(selectedApp)
        const manager = await getOidcManager(selectedApp, redirectPath)
        if (!manager) throw new Error('Identity provider sign-in is not configured.')
        const extraQueryParams = { prompt: 'login' }
        const trimmedUser = currentForm.username.trim()
        await manager.signinRedirect({
          extraQueryParams,
          ...(trimmedUser ? { login_hint: trimmedUser } : {}),
        })
      } catch (err) {
        setLocalError(err instanceof Error ? err.message : 'Unable to start sign-in.')
        setBusy(false)
      }
      return
    }

    const trimmed = currentForm.username.trim()
    if (!trimmed || !currentForm.password) {
      setLocalError('Enter your username and password.')
      return
    }

    setBusy(true)
    try {
      const auth = await loginWithCredentials(trimmed, currentForm.password, selectedApp)
      if (!auth?.access_token) throw new Error('Invalid username or password.')
      await onCredentialSuccess?.({ app: selectedApp, token: auth.access_token })
      updateCurrentForm({ password: '', showPassword: false })
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : 'Invalid username or password.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="login-screen">
      <section className="login-brand-panel" aria-label={`${info.heading} overview`}>
        <div className="login-welcome">
          <h1>{info.heading}</h1>
          <p className="login-subtitle">{info.description}</p>
          <ol className="login-steps">
            {info.steps.map((step) => (
              <li key={step.title} className="login-step-item">
                <strong>{step.title}</strong>
                <span>{step.detail}</span>
              </li>
            ))}
          </ol>
        </div>
      </section>

      <section className="login-form-panel" aria-label={info.loginHeading}>
        <div className="login-form-card">
          <h2>{info.loginHeading}</h2>

          {autoConnecting ? (
            <div className="login-loading" role="status">
              <span className="login-spinner" />
              Checking session…
            </div>
          ) : (
            <form key={selectedApp} className="login-fallback" autoComplete="off" onSubmit={handleSubmit}>
              <label htmlFor={`login-${selectedApp}-username`}>
                Email / Username
                <input
                  id={`login-${selectedApp}-username`}
                  type="text"
                  name={`${selectedApp}-username`}
                  autoComplete={`section-${selectedApp} username`}
                  value={currentForm.username}
                  onChange={(e) => updateCurrentForm({ username: e.target.value })}
                  placeholder={selectedApp === 'preidr' ? 'preidr_admin' : 'crm_admin'}
                />
              </label>

              <div className="login-field">
                <label htmlFor={`login-${selectedApp}-password`}>Password</label>
                <div className="login-token-wrap">
                  <input
                    id={`login-${selectedApp}-password`}
                    name={`${selectedApp}-password`}
                    type={currentForm.showPassword ? 'text' : 'password'}
                    autoComplete="new-password"
                    value={currentForm.password}
                    onChange={(e) => updateCurrentForm({ password: e.target.value })}
                    placeholder="Enter your password"
                  />
                  <button
                    type="button"
                    className="login-token-toggle"
                    aria-label={currentForm.showPassword ? 'Hide password' : 'Show password'}
                    onClick={() => updateCurrentForm({ showPassword: !currentForm.showPassword })}
                  >
                    {currentForm.showPassword ? 'Hide' : 'Show'}
                  </button>
                </div>
              </div>

              <button type="submit" className="lc-button login-submit login-turquoise-btn" disabled={busy}>
                {busy ? 'Signing in…' : 'Sign In'}
              </button>
            </form>
          )}

          {activeError ? (
            <div className="lc-alert error" role="alert" style={{ marginTop: '1rem' }}>
              {activeError}
            </div>
          ) : null}
        </div>
      </section>
    </main>
  )
}
