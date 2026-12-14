import React, { StrictMode, useCallback, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import ClaimsQueue from "./ClaimsQueue.jsx";
import ClaimIntake from "./ClaimIntake.jsx";
import ClaimWorkspace from "./ClaimWorkspace.jsx";
import Dashboard from "./Dashboard.jsx";
import { claimStages, readWorkspaceRoute, workspaceUrl } from "./workspaceRoutes.js";
import StagePage from "./StagePage.jsx";
import "./style.css";

const auth = "/api/v1/auth";
const productName = "Pre IDR Engine";
const storySteps = [
  ["claims", "Claim & Analysis", "Ingest claims, link remittances, and assess underpayments."],
  ["recovery", "Variance & Root Cause", "Review contract benchmarks and CARC/RARC denial codes."],
  ["deadlines", "Pathway & Evidence", "Verify Federal IDR eligibility, deadlines, and readiness."],
  ["payment", "Financials & Strategy", "Batch claims, model recovery, and set negotiation BATNA."],
  ["evidence", "IDR Preparation", "Lock verified exhibits and export signed submission ZIPs."],
];
const pageTitles = { dashboard: "Pre-IDR Dashboard", queue: "Claims Queue", intake: "Import claim", claim: "Claim Workspace", notFound: "Page not found" };
const stageIcons = { variance: "recovery", pathway: "deadlines", financials: "payment", idr: "evidence" };
const unavailable = "The sign-in service is unavailable. Try again shortly.";

function Icon({ name }) {
  const paths = {
    recovery: <path d="m3 17 6-6 4 4 8-8m-6 0h6v6" />,
    clock: <><circle cx="12" cy="12" r="9" /><path d="M12 7v5l3 2" /></>,
    payment: <><rect x="3" y="6" width="18" height="12" rx="2" /><circle cx="12" cy="12" r="2.5" /><path d="M6.5 9.5v5m11-5v5" /></>,
    brand: <><path d="M7 3h9l5 5v13H7zM16 3v6h5M4 7H3v16h14v-2" /><path d="M14 10v7m-3.5-3.5h7" strokeWidth="2.6" /></>,
    claims: <><path d="M12 21H3V3h11l4 4v4M14 3v5h4M6 9h5m-5 3h4m-4 3h2" /><circle cx="16.5" cy="15.5" r="4.5" /><path d="m20 19 3 3" /></>,
    home: <path d="m2 11 10-8 10 8M5 9v12h5v-6h4v6h5V9" />,
    evidence: <><path d="M12 2c3 2.6 6 3.2 9 3.5V12c0 4.5-3.4 8.2-9 11-5.6-2.8-9-6.5-9-11V5.5c3-.3 6-.9 9-3.5Z" /><path d="M12 8v8m-4-4h8" strokeWidth="2.5" /></>,
    deadlines: <><rect x="2" y="5" width="20" height="17" rx="2" /><path d="M2 10h20M7 2v6m10-6v6M6 16l2 2 4-4m2 2 2 2 4-4" /></>,
    email: <><rect x="2" y="4" width="20" height="16" rx="1.5" /><path d="m3 6 9 7 9-7" /></>,
    lock: <><rect x="4" y="10" width="16" height="12" rx="2" /><path d="M7 10V7a5 5 0 0 1 10 0v3m-5 5v3" /></>,
    eye: <><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12Z" /><circle cx="12" cy="12" r="3" /></>,
    hidden: <><path d="m3 3 18 18M10 5a12 12 0 0 1 2 0c7 0 11 7 11 7a20 20 0 0 1-4 4M6 7a21 21 0 0 0-5 5s4 7 11 7a12 12 0 0 0 4-.7" /></>,
  };
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>;
}

function csrf(name) {
  const cookie = document.cookie.split("; ").find((item) => item.startsWith(name + "="));
  return cookie ? decodeURIComponent(cookie.slice(name.length + 1)) : "";
}

const sessionCsrf = () => csrf("preidr_csrf");

async function post(path, data, csrfCookie = "preidr_csrf") {
  return fetch(auth + path, {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf(csrfCookie) },
    body: JSON.stringify(data),
  });
}

function App() {
  const [user, setUser] = useState(null);
  const [route, setRoute] = useState(() => readWorkspaceRoute(window.location));
  const { page, claimId, stage: claimStage, chooseClaim } = route;
  const stageTitle = page === "stage" ? claimStages.find(({ id }) => id === claimStage)?.title : null;
  const [selectedClaim, setSelectedClaim] = useState(null);
  const [claimError, setClaimError] = useState(null);
  const [providerState, setProviderState] = useState(null);
  const [providerAttempt, setProviderAttempt] = useState(0);
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const sessionExpired = useCallback(() => {
    setSelectedClaim(null);
    setClaimError(null);
    setUser(null);
    setSelectedClaim(null);
    setError("Your session expired. Sign in again.");
  }, []);
  const providers = providerState?.user === user ? providerState : null;
  const activeProvider = providers?.items?.find((item) => item.id === (route.providerId || providers.selected));
  const currentClaim = selectedClaim?.canonical_claim_id === claimId &&
    selectedClaim?.provider_organization_id === activeProvider?.id ? selectedClaim : null;
  const currentClaimError = claimError?.claimId === claimId && claimError?.providerId === activeProvider?.id ? claimError : null;

  useEffect(() => {
    function restorePage() {
      const next = readWorkspaceRoute(window.location);
      setRoute(next);
      setSelectedClaim((current) => current?.canonical_claim_id === next.claimId ? current : null);
      setError("");
      setClaimError(null);
    }
    window.addEventListener("popstate", restorePage);
    return () => window.removeEventListener("popstate", restorePage);
  }, []);

  function navigate(nextRoute, claim = null, replace = false) {
    const url = workspaceUrl({ providerId: activeProvider?.id, ...nextRoute });
    if (url === window.location.pathname + window.location.search + window.location.hash) return;
    if (replace) window.history.replaceState(null, "", url);
    else window.history.pushState(null, "", url);
    if (claim || nextRoute.page !== "claim") setSelectedClaim(claim);
    setClaimError(null);
    setRoute(readWorkspaceRoute(window.location));
  }

  useEffect(() => {
    if (!user || !claimId || !activeProvider || currentClaim || currentClaimError) return;
    const controller = new AbortController();
    const providerId = activeProvider.id;
    const query = new URLSearchParams({ canonical_claim_id: claimId, provider_organization_id: providerId, limit: 1 });
    fetch("/api/v1/provider-preidr/registered-claims?" + query, { signal: controller.signal, cache: "no-store" })
      .then(async (response) => {
        if (controller.signal.aborted) return;
        if (response.status === 401) return sessionExpired();
        if (!response.ok) throw new Error("Could not load this claim. Try again or return to the Claims Queue.");
        const { items } = await response.json();
        if (controller.signal.aborted) return;
        const claim = items.find((item) => item.canonical_claim_id === claimId && item.provider_organization_id === providerId);
        if (!claim) throw new Error("This claim is unavailable under the selected provider organization.");
        setSelectedClaim(claim);
      })
      .catch((failure) => {
        if (!controller.signal.aborted) setClaimError({ claimId, providerId, message: failure.message });
      });
    return () => controller.abort();
  }, [user, claimId, activeProvider, currentClaim, currentClaimError, sessionExpired]);

  useEffect(() => {
    if (!user) return;
    const controller = new AbortController();
    fetch("/api/v1/provider-preidr/provider-organizations", { signal: controller.signal, cache: "no-store" })
      .then(async (response) => {
        if (controller.signal.aborted) return;
        if (response.status === 401) return sessionExpired();
        if (!response.ok) throw new Error();
        const { items } = await response.json();
        if (!controller.signal.aborted) setProviderState({ user, items, selected: items.length === 1 ? items[0].id : "" });
      })
      .catch(() => {
        if (!controller.signal.aborted) setProviderState({ user, error: "Could not load your provider organizations." });
      });
    return () => controller.abort();
  }, [user, providerAttempt, sessionExpired]);

  useEffect(() => {
    if (!user) return;
    const title = stageTitle || pageTitles[page];
    document.title = title + " | " + productName;
    document.getElementById("workspace-title")?.focus();
    return () => { document.title = "Sign in | " + productName; };
  }, [user, page, stageTitle, currentClaim, chooseClaim]);

  useEffect(() => {
    const controller = new AbortController();
    fetch(auth + "/me", { signal: controller.signal, cache: "no-store" })
      .then(async (response) => {
        if (response.ok) {
          const account = await response.json();
          setUser((current) => current ?? account);
        }
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, []);

  async function signIn(event) {
    event.preventDefault();
    if (busy) return;
    const fields = new FormData(event.currentTarget);
    const email = String(fields.get("email")).trim().toLowerCase();
    const password = fields.get("password");
    setError("");
    setBusy(true);
    try {
      const bootstrap = await fetch(auth + "/csrf", { cache: "no-store" });
      if (!bootstrap.ok) throw new Error(unavailable);
      const response = await post("/login", {
        email,
        password,
      }, "preidr_login_csrf");
      if (!response.ok) {
        if (response.status >= 500) throw new Error(unavailable);
        if (response.status === 401) throw new Error("The work email or password is incorrect.");
        const problem = await response.json().catch(() => null);
        const detail = problem?.detail;
        throw new Error(typeof detail === "string" ? detail : detail?.message || "Unable to sign in. Check your work email and password.");
      }
      const session = await response.json();
      setUser(session.user);
    } catch (failure) {
      setError(failure instanceof TypeError || failure instanceof SyntaxError ? unavailable : failure.message);
    } finally {
      setBusy(false);
    }
  }

  async function signOut() {
    setBusy(true);
    setError("");
    try {
      const response = await post("/logout", {});
      if (!response.ok && response.status !== 401) throw new Error();
      setShowPassword(false);
      setSelectedClaim(null);
      navigate({ page: "dashboard", providerId: null }, null, true);
      setUser(null);
      setSelectedClaim(null);
    } catch {
      setError("Unable to sign out. Try again.");
    } finally {
      setBusy(false);
    }
  }

  async function importClaim(provider, body) {
    const response = await fetch("/api/v1/provider-preidr/organizations/" + provider + "/claim-imports", {
      method: "POST", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf("preidr_csrf") },
      body,
    });
    if (response.status === 401) sessionExpired();
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = data?.detail;
      const message = Array.isArray(detail) ? detail.map((issue) => issue.loc.slice(1).join(".") + ": " + issue.msg).join(" ")
        : typeof detail === "string" ? detail : detail?.message;
      throw new Error(message || "Claim import failed. Check the provider, source system, and FHIR file.");
    }
    return data;
  }

  function openClaim(claim, stage = page === "stage" ? claimStage : "intake", tab) {
    if (claim.provider_organization_id !== activeProvider?.id) return;
    setError("");
    navigate({ page: "claim", claimId: claim.canonical_claim_id, stage, tab }, claim);
  }

  function openImportedClaim(id) {
    setError("");
    navigate({ page: "claim", claimId: id });
  }

  if (user) return <div className="workspace">
    <aside className="workspace-sidebar">
      <div className="workspace-brand">{productName}</div>
      <nav aria-label="Workspace">
        <button type="button" aria-current={page === "dashboard" ? "page" : undefined} onClick={() => navigate({ page: "dashboard" })}>Dashboard</button>
        <button type="button" aria-current={page === "queue" || page === "intake" || (page === "claim" && claimStage === "intake") ? "page" : undefined} onClick={() => navigate({ page: "queue" })}>Claims Queue</button>
        {claimStages.filter(({ id }) => id !== "intake").map(({ id, title }) => <button key={id} type="button"
          aria-current={claimStage === id ? "page" : undefined}
          onClick={() => navigate(currentClaim ? { page: "claim", claimId, stage: id } : { page: "stage", stage: id })}>
          <span>{title}</span>
        </button>)}
      </nav>
    </aside>
    <div className="workspace-body">
      <header className="workspace-header">
        <div>
          {providers?.items?.length > 1 ? <select className="provider-switch" aria-label="Provider organization" value={activeProvider?.id || ""} onChange={(event) => {
            const providerId = event.target.value;
            setProviderState({ ...providers, selected: providerId });
            setError("");
            navigate(!activeProvider && !route.providerId ? { ...route, providerId } : { page: "dashboard", providerId });
          }}>
            <option value="" disabled>Select a provider organization</option>
            {providers.items.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
          </select> : activeProvider && <strong>{activeProvider.name}</strong>}
          <button type="button" onClick={signOut} disabled={busy}>Sign out</button>
        </div>
      </header>
      <main className="queue" aria-labelledby="workspace-title">
        {error && <p className="error" role="alert">{error}</p>}
        {page !== "queue" && page !== "stage" && <>
          {page !== "dashboard" && <button className="text-action workspace-back" type="button" onClick={() => navigate({ page: "queue" })}>Back to Claims Queue</button>}
          {(page !== "claim" || !currentClaim) && <h1 id="workspace-title" tabIndex={-1}>{pageTitles[page]}</h1>}
        </>}
        {page === "queue" && !activeProvider && <h1 id="workspace-title" tabIndex={-1}>Claims Queue</h1>}
        {page === "stage" && !chooseClaim && <StagePage stage={claimStage} title={stageTitle} canChooseClaim={Boolean(activeProvider)}
          onChooseClaim={() => navigate({ page: "stage", stage: claimStage, chooseClaim: true })} />}
        {page === "stage" && chooseClaim && <button type="button" className="text-action workspace-back" onClick={() => navigate({ page: "stage", stage: claimStage })}>Back to {stageTitle}</button>}
        {page === "stage" && chooseClaim && !activeProvider && <h1 id="workspace-title" tabIndex={-1}>{stageTitle}</h1>}
        {!providers && <p role="status">Loading provider organizations...</p>}
        {providers?.error && <p role="alert">{providers.error} <button type="button" onClick={() => { setProviderState(null); setProviderAttempt((value) => value + 1); }}>Retry</button></p>}
        {providers?.items?.length === 0 && <p role="status">Your account has no active provider organization.</p>}
        {route.providerId && providers?.items?.length > 0 && !activeProvider && <p role="alert">
          This provider organization is unavailable to your account.{" "}
          <button type="button" onClick={() => navigate({ page: "dashboard", providerId: providers.items[0].id })}>Return to dashboard</button>
        </p>}
        {providers?.items?.length > 1 && !route.providerId && !activeProvider && <p role="status">Select a provider organization to continue.</p>}
        {page === "claim" && activeProvider && !currentClaim && (currentClaimError
          ? <p role="alert">{currentClaimError.message} <button type="button" onClick={() => setClaimError(null)}>Retry</button></p>
          : <p role="status">Loading claim...</p>)}
        {page === "dashboard" && activeProvider && <Dashboard key={activeProvider.id} providerId={activeProvider.id}
          onSessionExpired={sessionExpired} onOpenQueue={() => navigate({ page: "queue" })} onOpenClaim={openClaim} />}
        {(page === "queue" || (page === "stage" && chooseClaim)) && activeProvider && <ClaimsQueue key={`${activeProvider.id}:${claimStage || "queue"}`} providerId={activeProvider.id} user={user} onSessionExpired={sessionExpired}
          title={stageTitle || undefined} onRegister={page === "queue" ? () => navigate({ page: "intake" }) : undefined} onOpen={openClaim} />}
        {page === "intake" && activeProvider && <ClaimIntake provider={activeProvider} onSubmitClaim={importClaim} onCancel={() => navigate({ page: "queue" })}
          onOpen={openImportedClaim} onSessionExpired={sessionExpired} />}
        {page === "claim" && currentClaim && <ClaimWorkspace key={claimId} claim={currentClaim} providerName={activeProvider.name}
          stage={route.stage} tab={route.tab} onNavigate={(stage, tab) => navigate({ page: "claim", claimId, stage, tab })}
          csrfToken={sessionCsrf} onSessionExpired={sessionExpired} />}
      </main>
    </div>
  </div>;

  return <div className="login">
    <aside className="login-story" aria-label={"About " + productName}>
      <div className="login-story-content">
        <p className="login-pill">Federal No Surprises Act · Provider Workspace</p>
        <p className="login-product">{productName}</p>
        <p className="login-lede">Underpayment recovery, negotiation and dispute readiness for providers.</p>
        <ul className="login-steps">
          {storySteps.map(([icon, title, description]) => <li key={icon}>
            <span className="login-step-icon"><Icon name={icon} /></span>
            <div><strong>{title}</strong><span>{description}</span></div>
          </li>)}
        </ul>
      </div>
      <svg className="login-rings" viewBox="0 0 400 400" aria-hidden="true">
        {[120, 200, 280, 360].map((radius) => <circle key={radius} cx="400" cy="400" r={radius} />)}
      </svg>
    </aside>
    <main className="login-access" aria-labelledby="access-title">
      <p className="login-help">Need access? <strong>Contact your administrator.</strong></p>
      <div className="login-card">
        <h1 id="access-title">Welcome back</h1>
        <p className="login-subtitle">Sign in to continue to {productName}.</p>
        <form onSubmit={signIn} aria-busy={busy}>
          <label htmlFor="email">Work email</label>
          <div className="login-field"><Icon name="email" /><input id="email" name="email" type="email" required maxLength={320} autoComplete="username" autoCapitalize="none" spellCheck={false} placeholder="name@hospital.org" /></div>
          <label htmlFor="password">Password</label>
          <div className="login-field"><Icon name="lock" /><input id="password" name="password" type={showPassword ? "text" : "password"} required maxLength={1024} autoComplete="current-password" />
            <button className="visibility" type="button" onClick={() => setShowPassword(!showPassword)} aria-label={showPassword ? "Hide password" : "Show password"}><Icon name={showPassword ? "hidden" : "eye"} /></button>
          </div>
          <button className="submit" type="submit" disabled={busy}>{busy ? "Signing in..." : "Continue"}</button>
          <div className="signin-status" role="alert">{error}</div>
        </form>
        <p className="login-fine">Pathway and eligibility results support analyst review. Seek legal advice when needed.</p>
      </div>
    </main>
  </div>;
}

createRoot(document.getElementById("root")).render(<StrictMode><App /></StrictMode>);
