import { useState, type FormEvent, type KeyboardEvent } from 'react';
import { Clock, CreditCard, Eye, EyeOff, Lock, Mail, ShieldCheck, TrendingUp } from 'lucide-react';
import { signIn, type PortalUser } from '../../services/api';
import './LoginPage.css';

interface LoginPageProps {
  onLoginSuccess?: (userData: PortalUser) => void;
}

const steps = [
  { icon: TrendingUp, title: 'Improve net recovery', detail: 'Focus on cases worth pursuing after fees and costs.' },
  { icon: Clock, title: 'Resolve earlier', detail: 'Negotiate with complete evidence and a clear offer range.' },
  { icon: ShieldCheck, title: 'Reduce invalid filing', detail: 'Check pathway, timing and batching first.' },
  { icon: CreditCard, title: 'Convert outcomes to cash', detail: 'Track every award through to payment.' },
];

export function LoginPage({ onLoginSuccess }: LoginPageProps) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState('');
  const [emailTouched, setEmailTouched] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  const [signedIn, setSignedIn] = useState(false);
  const validEmail = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim());
  const emailHasError = emailTouched && Boolean(email.trim()) && !validEmail;

  function checkCapsLock(event: KeyboardEvent<HTMLInputElement>) {
    setCapsLock(event.getModifierState('CapsLock'));
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (isLoading) return;
    setEmailTouched(true);
    if (!validEmail || !password) {
      setError(!email.trim() ? 'Enter your work email.' : !validEmail ? 'Enter a valid work email.' : 'Enter your password.');
      return;
    }
    setError('');
    setIsLoading(true);
    try {
      const user = await signIn(email.trim(), password);
      setSignedIn(true);
      onLoginSuccess?.(user);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Sign-in failed.');
    } finally {
      setIsLoading(false);
    }
  }

  return (
    <div className="portal-login">
      <aside className="login-story" aria-label="About Pre IDR Engine">
        <div>
          <p className="login-product">Pre IDR Engine</p>
          <p className="login-lede">Underpayment recovery, negotiation and dispute readiness for providers.</p>
          <ul className="login-steps">
            {steps.map(({ icon: Icon, title, detail }) => <li key={title}>
              <span className="login-step-icon"><Icon aria-hidden="true" /></span>
              <div><strong>{title}</strong><span>{detail}</span></div>
            </li>)}
          </ul>
        </div>
        <svg className="login-rings" viewBox="0 0 400 400" aria-hidden="true">
          {[120, 200, 280, 360].map(radius => <circle key={radius} cx="400" cy="400" r={radius} />)}
        </svg>
      </aside>
      <main className="login-access" aria-labelledby="portal-login-title">
        <p className="login-help">Need access? <strong>Contact your administrator.</strong></p>
        <div className="login-card">
          <h1 id="portal-login-title">{signedIn ? 'Signed in' : 'Welcome back'}</h1>
          {signedIn ? <p role="status">You're signed in as {email.trim()}.</p> : <>
            <p className="login-subtitle">Sign in to continue to Pre IDR Engine.</p>
            <form onSubmit={handleSubmit} aria-busy={isLoading} noValidate>
              <label htmlFor="work-email">Work email</label>
              <div className="login-field">
                <Mail aria-hidden="true" />
                <input id="work-email" type="email" autoComplete="username" placeholder="name@hospital.org" value={email}
                  onChange={event => { setEmail(event.target.value); setError(''); }} onBlur={() => setEmailTouched(true)}
                  aria-invalid={emailHasError} aria-describedby={emailHasError ? 'portal-email-error' : undefined} required />
              </div>
              {emailHasError && <p id="portal-email-error" className="login-field-error">Enter a valid work email.</p>}
              <label htmlFor="provider-password">Password</label>
              <div className="login-field">
                <Lock aria-hidden="true" />
                <input id="provider-password" type={showPassword ? 'text' : 'password'} autoComplete="current-password" value={password}
                  onChange={event => { setPassword(event.target.value); setError(''); }}
                  onKeyDown={checkCapsLock} onKeyUp={checkCapsLock} onBlur={() => setCapsLock(false)} required />
                <button className="visibility" type="button" onClick={() => setShowPassword(value => !value)}
                  aria-label={showPassword ? 'Hide password' : 'Show password'}>
                  {showPassword ? <EyeOff aria-hidden="true" /> : <Eye aria-hidden="true" />}
                </button>
              </div>
              {capsLock && <p className="login-field-error" role="status">Caps Lock is on.</p>}
              <button className="submit" type="submit" disabled={isLoading}>{isLoading ? 'Signing in...' : 'Continue'}</button>
              <div className="signin-status" role="alert">{error}</div>
            </form>
          </>}
          <p className="login-fine">Pathway and eligibility results support analyst review.</p>
        </div>
      </main>
    </div>
  );
}

export default LoginPage;
