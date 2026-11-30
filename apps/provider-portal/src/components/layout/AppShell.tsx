import { useEffect, useState } from 'react';
import { ClipboardList, FileCheck2, LayoutDashboard, LogOut, Shield } from 'lucide-react';
import { request, type PortalUser } from '../../services/api';
import { DashboardView } from '../../features/dashboard/DashboardView';
import { ClaimScreen, WorkQueue, portalApi, queueOptions, type ClaimTarget, type QueueKind } from '../../features/claims/AnalystFlow';
import { DeadlineReview } from '../../features/deadlines/DeadlineReview';

export type NavTab = 'dashboard' | 'claims' | 'eligibility-batching';
type Screen = 'queue' | 'claim' | 'case' | 'dashboard';
type Organization = { id: string; name: string };
type Location = {
  screen: Screen; org: string; queue: QueueKind; search: string; offset: number; claim?: ClaimTarget;
};

const linkStyle = 'inline-flex items-center gap-2 rounded-lg px-3 py-2 text-sm font-semibold';

function readLocation(): Location {
  const query = new URLSearchParams(window.location.search);
  const view = query.get('view');
  const screen = view === 'claim' || view === 'dashboard' || view === 'case' ? view : 'queue';
  const queue = queueOptions.find(option => option.id === query.get('queue'))?.id ?? 'all';
  const id = query.get('claim');
  const offset = Number(query.get('offset'));
  return {
    screen, queue, org: query.get('org') ?? '', search: (query.get('search') ?? '').slice(0, 255),
    offset: Number.isSafeInteger(offset) && offset >= 0 && offset <= 2147483600 ? offset : 0,
    claim: id ? { id, kind: query.get('record') === 'registered' ? 'registered' : 'inventory' } : undefined,
  };
}

function locationUrl(route: Location) {
  const query = new URLSearchParams({ view: route.screen });
  if (route.org) query.set('org', route.org);
  if (route.queue !== 'all') query.set('queue', route.queue);
  if (route.search) query.set('search', route.search);
  if (route.offset) query.set('offset', String(route.offset));
  if (route.claim) {
    query.set('claim', route.claim.id);
    query.set('record', route.claim.kind);
  }
  return '?' + query.toString();
}

export function AppShell({ user, onLogout }: { user: PortalUser; onLogout: () => void }) {
  const [route, setRoute] = useState(readLocation);
  const [organizations, setOrganizations] = useState<Organization[]>();
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    void request<{ items: Organization[] }>(portalApi + '/provider-organizations', { signal: controller.signal, cache: 'no-store' }).then(
      result => { if (!controller.signal.aborted) { setOrganizations(result.items); setError(''); } },
      failure => { if (!controller.signal.aborted) setError(failure.message); },
    );
    return () => controller.abort();
  }, [attempt]);

  useEffect(() => {
    const update = () => setRoute(readLocation());
    window.addEventListener('popstate', update);
    return () => window.removeEventListener('popstate', update);
  }, []);

  function go(next: Partial<Location>) {
    const destination = { ...route, org: organization?.id ?? '', ...next };
    const url = locationUrl(destination);
    if (window.location.search !== url) window.history.pushState(null, '', url);
    setRoute(destination);
  }

  const organization = organizations?.find(org => org.id === route.org) ??
    (!route.org && organizations?.length === 1 ? organizations[0] : undefined);
  const switchOrganization = (id: string) => go({ screen: 'queue', org: id, claim: undefined, queue: 'all', search: '', offset: 0 });
  const reviewIntake = user.permissions.includes('claim:import');

  function openDashboardTarget(tab: NavTab, claimId?: string) {
    if (claimId) go({ screen: 'claim', queue: 'disputes', search: '', offset: 0, claim: { kind: 'inventory', id: claimId } });
    else if (tab === 'eligibility-batching') go({ screen: 'case', claim: undefined });
    else go({ screen: tab === 'dashboard' ? 'dashboard' : 'queue', claim: undefined });
  }

  return <div className="min-h-screen bg-slate-50 text-slate-900">
    <a href="#workspace-content" className="sr-only focus:not-sr-only focus:block focus:p-3">Skip to workspace</a>
    <header className="border-b border-slate-200 bg-white">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-4 py-4 sm:px-8">
        <div className="flex items-center gap-3">
          <div className="rounded-xl bg-[#0c2340] p-2 text-white"><Shield size={20} aria-hidden="true" /></div>
          <div><p className="font-bold text-[#0c2340]">Provider Pre-IDR</p>
            <p className="text-xs text-slate-600">{user.display_name || user.email}</p></div>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {organization && organizations && organizations.length > 1 && <label className="text-sm font-semibold">
            <span className="sr-only">Provider organization</span>
            <select value={organization.id} onChange={event => switchOrganization(event.target.value)} className="max-w-full rounded-lg border border-slate-300 bg-white px-3 py-2">
              {organizations.map(org => <option key={org.id} value={org.id}>{org.name}</option>)}
            </select>
          </label>}
          {organization && organizations?.length === 1 && <p className="text-sm font-semibold">{organization.name}</p>}
          <button type="button" className={linkStyle + ' text-slate-700 hover:bg-slate-100'} onClick={onLogout}><LogOut size={16} aria-hidden="true" /> Sign out</button>
        </div>
      </div>
      {organization && <nav aria-label="Workspace" className="mx-auto flex max-w-7xl flex-wrap gap-2 px-4 pb-3 sm:px-8">
        {([{ screen: 'queue', label: 'Work Queue', Icon: ClipboardList },
          { screen: 'case', label: 'Case Review', Icon: FileCheck2 },
          { screen: 'dashboard', label: 'Dashboard', Icon: LayoutDashboard }] as const).map(({ screen, label, Icon }) => {
          const active = route.screen === screen || (screen === 'queue' && route.screen === 'claim');
          return <a key={screen} href={locationUrl({ ...route, org: organization.id, screen, claim: undefined })}
            aria-current={active ? 'page' : undefined}
            onClick={event => {
              if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
              event.preventDefault();
              go({ screen, claim: undefined });
            }}
            className={linkStyle + (active ? ' bg-blue-50 text-[#003883]' : ' text-slate-600 hover:bg-slate-100')}>
            <Icon size={17} aria-hidden="true" /> {label}
          </a>;
        })}
      </nav>}
    </header>
    <main id="workspace-content" className="mx-auto max-w-7xl p-4 sm:p-8" tabIndex={-1}>
      {error && <div role="alert"><p>{error}</p><button className={linkStyle} onClick={() => { setError(''); setAttempt(value => value + 1); }}>Retry loading organizations</button></div>}
      {!organizations && !error && <p role="status">Loading your provider organizations…</p>}
      {organizations?.length === 0 && <p role="status">Your account has no active provider organization. Contact your administrator.</p>}
      {!organization && Boolean(organizations?.length) && <section className="mx-auto max-w-xl rounded-xl border border-slate-200 bg-white p-5">
        <h1 className="text-xl font-bold">Choose a provider organization</h1>
        {route.org && <p role="alert" className="mt-2 text-sm text-rose-800">The organization in this link is unavailable to your account.</p>}
        <ul className="mt-3 space-y-2">{organizations?.map(org => <li key={org.id}>
          <button className={linkStyle + ' w-full border border-slate-200 text-[#003883] hover:bg-blue-50'} onClick={() => switchOrganization(org.id)}>{org.name}</button>
        </li>)}</ul>
      </section>}
      {organization && <>
        {(route.screen === 'queue' || (route.screen === 'claim' && !route.claim)) &&
          <WorkQueue key={organization.id} orgId={organization.id} kind={route.queue} search={route.search} offset={route.offset}
            canImport={reviewIntake} onFilter={(queue, search, offset) => go({ screen: 'queue', queue, search, offset, claim: undefined })}
            onOpen={claim => go({ screen: 'claim', claim })} />}
        {route.screen === 'claim' && route.claim &&
          <ClaimScreen key={organization.id + ':' + route.claim.kind + ':' + route.claim.id}
            orgId={organization.id} target={route.claim} canReview={reviewIntake} permissions={user.permissions}
            onBack={() => go({ screen: 'queue', claim: undefined })}
            onRegistered={id => go({ screen: 'claim', claim: { id, kind: 'registered' } })}
            onCase={() => go({ screen: 'case' })} />}
        {route.screen === 'dashboard' && <DashboardView key={organization.id} selectedHospitalId={organization.id} onNavigate={openDashboardTarget} />}
        {route.screen === 'case' && <section className="mx-auto max-w-6xl space-y-4">
          <h1 className="text-3xl font-bold text-[#0c2340]">Case Review &amp; CRM Handoff</h1>
          {route.claim && <div className="flex flex-wrap gap-2">
            <button className={linkStyle + ' border border-slate-300'} onClick={() => go({ screen: 'claim' })}>Open claim and evidence</button>
            <button className={linkStyle + ' border border-slate-300'} onClick={() => go({ claim: undefined })}>Choose another claim</button>
          </div>}
          <DeadlineReview key={organization.id + ':' + (route.claim?.id ?? '')} organizationId={organization.id}
            claimId={route.claim?.kind === 'registered' ? route.claim.id : undefined}
            onSelect={id => go({ screen: 'case', claim: { id, kind: 'registered' } })} />
          <section className="rounded-xl border border-slate-200 bg-white p-5">
            <h2 className="font-semibold">Package and CRM handoff</h2>
            <p className="mt-1 text-sm text-slate-600">Unavailable in this environment. Package approval and CRM delivery are not connected.</p>
          </section>
        </section>}
      </>}
    </main>
  </div>;
}
