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

export default function SplitLoginScreen({
  defaultApp = 'preidr',
  oidcReady = false,
  autoConnecting = false,
  externalError = '',
  onCredentialSuccess,
  standaloneApp = null,
}) {
  const [selectedApp, setSelectedApp] = useState(defaultApp === 'crm' ? 'crm' : 'preidr')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [busy, setBusy] = useState(false)
  const [localError, setLocalError] = useState('')

  const info = APP_INFO[selectedApp]
  const activeError = localError || externalError

  const switchTab = (nextApp) => {
    setSelectedApp(nextApp)
    setLocalError('')
  }

  const resolveRedirectPath = (targetApp) => {
    if (standaloneApp) return window.location.pathname
    return targetApp === 'preidr' ? '/pre-idr' : '/crm'
  }

  const handleSubmit = async (event) => {
    event.preventDefault()
    if (busy) return
    setLocalError('')

    if (oidcReady) {
      setBusy(true)
      try {
        const redirectPath = resolveRedirectPath(selectedApp)
        const manager = await getOidcManager(selectedApp, redirectPath)
        if (!manager) throw new Error('Identity provider sign-in is not configured.')
        const extraQueryParams = { prompt: 'login' }
        const trimmedUser = username.trim()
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

    const trimmed = username.trim()
    if (!trimmed || !password) {
      setLocalError('Enter your username and password.')
      return
    }

    setBusy(true)
    try {
      const auth = await loginWithCredentials(trimmed, password, selectedApp)
      if (!auth?.access_token) throw new Error('Invalid username or password.')
      setUsername('')
      setPassword('')
      await onCredentialSuccess?.({ app: selectedApp, token: auth.access_token })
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
          <div className="login-app-tabs" role="tablist" aria-label="Application selection">
            <button
              type="button"
              role="tab"
              aria-selected={selectedApp === 'preidr'}
              className={`login-app-tab ${selectedApp === 'preidr' ? 'active' : ''}`}
              onClick={() => switchTab('preidr')}
            >
              Pre-IDR
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={selectedApp === 'crm'}
              className={`login-app-tab ${selectedApp === 'crm' ? 'active' : ''}`}
              onClick={() => switchTab('crm')}
            >
              CRM
            </button>
          </div>

          <h2>{info.loginHeading}</h2>

          {autoConnecting ? (
            <div className="login-loading" role="status">
              <span className="login-spinner" />
              Checking session…
            </div>
          ) : (
            <form className="login-fallback" autoComplete="off" onSubmit={handleSubmit}>
              <label>
                Email / Username
                <input
                  type="text"
                  name={`${selectedApp}-username`}
                  autoComplete="off"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  placeholder="Enter your email or username"
                />
              </label>

              <div className="login-field">
                <label htmlFor="split-login-password">Password</label>
                <div className="login-token-wrap">
                  <input
                    id="split-login-password"
                    name={`${selectedApp}-password`}
                    type={showPassword ? 'text' : 'password'}
                    autoComplete="new-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    placeholder="Enter your password"
                  />
                  <button
                    type="button"
                    className="login-token-toggle"
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    onClick={() => setShowPassword((prev) => !prev)}
                  >
                    {showPassword ? 'Hide' : 'Show'}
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
