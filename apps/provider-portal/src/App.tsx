import { useEffect, useState } from 'react';
import { LoginPage } from './features/auth/LoginPage';
import { AppShell } from './components/layout/AppShell';
import { restoreSession, signOut, type PortalUser } from './services/api';

function App() {
  const [currentUser, setCurrentUser] = useState<PortalUser | null>(null);
  const [loading, setLoading] = useState(true);
  const [sessionError, setSessionError] = useState('');
  const [sessionAttempt, setSessionAttempt] = useState(0);
  const [logoutError, setLogoutError] = useState('');

  useEffect(() => {
    let active = true;
    void restoreSession().then(
      user => { if (active) setCurrentUser(user); },
      error => {
        if (active) setSessionError(error instanceof Error ? error.message : 'Session verification failed.');
      },
    ).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [sessionAttempt]);

  async function logout() {
    try {
      await signOut();
      setLogoutError('');
      setCurrentUser(null);
    } catch (failure) {
      setLogoutError(failure instanceof Error ? failure.message : 'Sign-out failed.');
    }
  }

  if (loading) return <p role="status" className="p-6">Checking session?</p>;
  if (sessionError) return <main className="mx-auto mt-16 max-w-lg space-y-4 rounded-xl border border-slate-200 bg-white p-6">
    <h1 className="text-lg font-semibold">Could not verify your session</h1>
    <p role="alert" className="text-sm text-slate-700">{sessionError}</p>
    <button type="button" className="rounded-lg border border-slate-300 px-4 py-2 text-sm" onClick={() => {
      setSessionError('');
      setLoading(true);
      setSessionAttempt(attempt => attempt + 1);
    }}>Retry session check</button>
  </main>;
  if (currentUser) return <>
    {logoutError && <p role="alert" className="bg-red-50 px-6 py-2 text-red-800">{logoutError}</p>}
    <AppShell user={currentUser} onLogout={() => { void logout(); }} />
  </>;
  return <div className="min-h-screen w-full bg-[#f4f8fe]">
    <LoginPage onLoginSuccess={setCurrentUser} />
  </div>;
}

export default App;
