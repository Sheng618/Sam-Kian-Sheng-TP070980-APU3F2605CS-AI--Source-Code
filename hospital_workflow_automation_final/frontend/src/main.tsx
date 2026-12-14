import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, NavLink, useLocation, useNavigate } from 'react-router-dom';
import { QueryClient, QueryClientProvider, useQuery, useQueryClient, type UseQueryResult } from '@tanstack/react-query';
import { Activity, Bell, BrainCircuit, Building2, CalendarDays, ChevronRight, ClipboardList, FlaskConical, HeartPulse, Layers3, LogOut, Pill, ShieldCheck, Users, RefreshCw, Menu, X } from 'lucide-react';
import { ApiError, request, localTime } from './api';
import { Panel, Status, useDraft } from './UI';
import { AccountAccess } from './AccountAccess';
import { PatientVisitPicker } from './PatientVisitPicker';
import { pages, type Snapshot, type WorkspaceAccess } from './types';
import { HospitalHome, type WorkloadDestination } from './HospitalHome';
import { Models } from './Models';
import { WorkerProcessingNotice } from './ForecastWorkerStatus';
import { Workspaces } from './Workspaces';
import './styles.css';
import './workspaces.css';
import './hospital-home.css';

const icons: Record<string, any> = { hospital: Building2, inbox: Bell, patients: Users, journey: ClipboardList, observations: HeartPulse, forecasts: Activity, labs: FlaskConical, scheduling: CalendarDays, handovers: Users, pharmacy: Pill, insurance: ShieldCheck, activity: Layers3, models: BrainCircuit };
function isAuthenticationError(error: unknown) { return error instanceof ApiError && error.status === 401; }
export function App() {
  const client = useQueryClient();
  const location = useLocation();
  const isAudit = location.pathname.split('/')[1] === 'activity';
  const key = isAudit ? 'activity-session' : 'snapshot';
  const [signedOut, setSignedOut] = useState(false);
  const snapshot = useQuery<Snapshot | null>({
    queryKey: [key],
    queryFn: async ({ signal }) => isAudit
      ? { ...(await request<Pick<Snapshot, 'actor' | 'workspaces'>>('/auth/session', undefined, { signal })),
        state: {}, workflow_summary: [] }
      : request<Snapshot>('/snapshot', undefined, { signal }),
    retry: false, staleTime: 1000,
    enabled: !signedOut,
    // A 401 is the signed-out state. Keep the form mounted until sign-in explicitly refetches.
    refetchInterval: query => signedOut || isAuthenticationError(query.state.error) ? false : 2000,
    refetchOnWindowFocus: query => !signedOut && !isAuthenticationError(query.state.error),
    refetchOnReconnect: query => !signedOut && !isAuthenticationError(query.state.error),
    refetchIntervalInBackground: false,
  });
  const expired = isAuthenticationError(snapshot.error);
  const clearSession = useCallback(() => {
    setSignedOut(true);
    sessionStorage.clear();
    void client.cancelQueries();
    client.removeQueries();
    client.setQueryData(['snapshot'], null);
  }, [client]);
  useEffect(() => {
    if (expired && isAuthenticationError(client.getQueryState([key])?.error)) clearSession();
  }, [client, clearSession, expired, key]);
  if (snapshot.isPending && !signedOut) return <div className="app-loading"><Building2 size={28} /><p>Opening the hospital workspace…</p></div>;
  if (expired || signedOut || !snapshot.data) {
    if (snapshot.isError && !expired && !signedOut) return <div className="app-loading"><p className="error">The local API could not be reached. {snapshot.error.message}</p><button className="button" onClick={() => void snapshot.refetch()}>Try again</button></div>;
    return <AccountAccess onLogin={async () => {
      const result = await snapshot.refetch();
      if (!result.isSuccess || !result.data) throw result.error || new Error('The workspace could not be loaded.');
      setSignedOut(false);
    }} />;
  }
  const { actor, workspaces } = snapshot.data;
  const allowed = Array.isArray(workspaces) ? workspaces : [];
  const sessionKey = JSON.stringify([actor.username, actor.role, 'main', ...allowed]);
  return <SessionWorkspace key={sessionKey} sessionKey={sessionKey} snapshot={snapshot} data={snapshot.data} allowed={allowed} onSignOut={async () => {
    try { await request('/auth/logout', {}); } catch (error) { if (!isAuthenticationError(error)) throw error; }
    clearSession();
  }} />;
}
function SessionWorkspace({ sessionKey, snapshot, data, allowed, onSignOut }: { sessionKey: string; snapshot: UseQueryResult<Snapshot | null>; data: Snapshot; allowed: string[]; onSignOut: () => Promise<void> }) {
  const client = useQueryClient(); const location = useLocation(); const navigate = useNavigate();
  const nurseLanding = data.actor.role === 'nurse' && allowed.includes('inbox');
  const hospitalPath = nurseLanding ? '/hospital' : '/';
  const insuranceLanding = allowed.length === 1 && allowed[0] === 'insurance';
  const page = location.pathname.split('/')[1] || (insuranceLanding ? 'insurance' : nurseLanding ? 'inbox' : 'hospital');
  const isAudit = page === 'activity';
  const auditRecord = new URLSearchParams(location.search).get('record') || '';
  useEffect(() => {
    if (nurseLanding && location.pathname === '/') navigate('/inbox', { replace: true });
  }, [nurseLanding, location.pathname, navigate]);
  const [selection, setSelection] = useDraft<string | null>(`encounter:${sessionKey}`, null);
  const [explicitSelection, setExplicitSelection] = useDraft(`explicit-encounter:${sessionKey}`, '');
  const encounters = data.state.encounters;
  const contextVisit = selection && selection === explicitSelection
    ? encounters?.find(visit => visit.encounter_id === selection) : undefined;
  const encounterId = contextVisit?.encounter_id ?? '';
  const selectionRevision = useRef(0);
  const setEncounterId = (id: string) => {
    selectionRevision.current += 1;
    setSelection(id);
    setExplicitSelection(id);
  };
  const revision = selectionRevision.current;
  const selectCreatedEncounter = async (id: string) => {
    const refreshed = await snapshot.refetch();
    if (revision === selectionRevision.current && refreshed.data?.state.encounters?.some(e => e.encounter_id === id)) {
      setEncounterId(id);
    }
  };
  const [mobileNav, setMobileNav] = useState(false);
  const [notice, setNotice] = useState('');
  const { actor, state, workflow_summary } = data;
  const config = useQuery({ queryKey: ['config', sessionKey], queryFn: () => request('/config'), staleTime: Infinity, enabled: !isAudit });
  useEffect(() => {
    if (!isAudit && selection && !contextVisit) {
      setSelection('');
      setExplicitSelection('');
    }
  }, [contextVisit, selection, isAudit, setSelection, setExplicitSelection]);
  const canOpenWorkspace: WorkspaceAccess = target => allowed.includes(target);
  const onNavigate = (target: string, record?: string) => {
    if (!canOpenWorkspace(target)) return;
    const search = record ? '?' + new URLSearchParams({ record }) : '';
    navigate(target === 'hospital' ? hospitalPath : `/${target}${search}`);
    setMobileNav(false);
  };
  const openManualInbox = () => {
    if (!canOpenWorkspace('inbox')) return;
    const prefix = `staff:${actor.username}:${actor.role}:main:inbox`;
    sessionStorage.removeItem(prefix + ':target');
    sessionStorage.setItem('hwa:draft:' + prefix + ':scope', JSON.stringify(actor.role === 'viewer' ? 'all' : 'mine'));
    sessionStorage.setItem('hwa:draft:' + prefix + ':origin', JSON.stringify('manual'));
    sessionStorage.setItem('hwa:draft:' + prefix + ':tab', JSON.stringify('work'));
    setEncounterId('');
    onNavigate('inbox');
  };
  const openWorkload = (target: WorkloadDestination) => {
    if (!canOpenWorkspace(target)) return;
    if (target === 'inbox') { openManualInbox(); return; }
    if (target === 'scheduling' || target === 'handovers') {
      const prefix = `hwa:draft:staff:${actor.username}:${actor.role}:main:`;
      sessionStorage.setItem(prefix + `all:${target}`, JSON.stringify(true));
      if (target === 'scheduling') {
        sessionStorage.setItem(prefix + 'tab:Scheduling', JSON.stringify('Appointments & decisions'));
      } else {
        sessionStorage.setItem(prefix + 'tab:Handovers', JSON.stringify('Handovers & progress'));
        sessionStorage.setItem(prefix + 'handover-queue', JSON.stringify('All handovers'));
      }
    }
    onNavigate(target);
  };
  const run = async (operation: string, args: Record<string, unknown>) => {
    try {
      const response = await request(`/commands/${encodeURIComponent(operation)}`, args);
      await Promise.all(['snapshot', 'trace', 'activity'].map(key => client.invalidateQueries({ queryKey: [key] })));
      setNotice('Saved.');
      window.setTimeout(() => setNotice(''), 5000);
      return response.result;
    } catch (error) {
      if (isAuthenticationError(error)) await client.invalidateQueries({ queryKey: [isAudit ? 'activity-session' : 'snapshot'] });
      throw error;
    }
  };
  const currentPage = pages.find(p => p.id === page);
  const available = Boolean(currentPage && canOpenWorkspace(page));
  const title = available ? currentPage?.title : undefined;
  const isHospital = available && page === 'hospital';
  const workerStatus = snapshot.isError ? undefined : data.worker_status ?? undefined;
  return <div className="app-shell">
    {mobileNav && <button className="nav-scrim" aria-label="Close navigation" onClick={() => setMobileNav(false)} />}
    <aside className={`sidebar ${mobileNav ? 'open' : ''}`}><button className="brand" onClick={() => onNavigate('hospital')}><Building2 size={28} /><span>Hospital<br /><small>WORKFLOW AUTOMATION</small></span></button><nav aria-label="Hospital workspaces">{pages.filter(p => canOpenWorkspace(p.id)).map(p => { const Icon = icons[p.id]; return <NavLink key={p.id} end className={p.id === 'models' ? 'system-link' : undefined} to={p.id === 'hospital' ? hospitalPath : `/${p.id}`} onClick={() => setMobileNav(false)}><Icon size={17} /><span>{p.short}</span></NavLink>; })}</nav><div className="sidebar-bottom"><span className="local-dot" />Local synthetic simulation<div className="staff"><span className="avatar">{actor.username.slice(0, 1).toUpperCase()}</span><span><strong>{actor.username}</strong><small>{actor.role}</small></span><button aria-label="Sign out" onClick={async () => { try { await onSignOut(); } catch { setNotice('Sign out could not be completed. Check the connection and try again.'); } }}><LogOut size={17} /></button></div></div></aside>
    <div className="app-body"><header className="topbar"><button className="mobile-menu icon-button" aria-label="Open navigation" onClick={() => setMobileNav(!mobileNav)}>{mobileNav ? <X size={20} /> : <Menu size={20} />}</button><div className="breadcrumb"><button onClick={() => onNavigate('hospital')}>Hospital</button><ChevronRight size={13} /><span>{title || 'Workspace'}</span></div>{!isHospital && <div className="topbar-right"><span className={`sync ${snapshot.isError ? 'sync-error' : ''}`} title={`Last successful read: ${localTime(snapshot.dataUpdatedAt)} MYT`}><span className="local-dot" />{snapshot.isError ? 'Connection interrupted' : 'Saved state'}</span><button className="icon-button" aria-label="Refresh saved state" onClick={() => { void snapshot.refetch(); if (isAudit) void client.invalidateQueries({ queryKey: ['activity'] }); }}><RefreshCw size={16} /></button></div>}</header>
      {available && !isAudit && !insuranceLanding && <div className="context-bar">
        <PatientVisitPicker key={page} visits={encounters || []} selectedId={encounterId} onSelect={setEncounterId}
          emptyLabel={['inbox', 'observations', 'forecasts', 'labs', 'scheduling', 'handovers', 'pharmacy'].includes(page)
            ? 'All visits' : 'Select a visit'} />
        {contextVisit && <><span className="context-status"><Status value={contextVisit.status} /></span>
          <details className="visit-details" key={encounterId}><summary>Visit details</summary>
            <span>Encounter ID {encounterId}</span>
          </details>
        </>}
      </div>}
      <main className="main-content">
        {snapshot.isError && !isHospital && <div className="error" role="alert">Live refresh is interrupted. Showing the last saved snapshot. {snapshot.error.message}</div>}
        {available && workerStatus && ['inbox', 'observations', 'forecasts'].includes(page) && <WorkerProcessingNotice status={workerStatus} />}
        {notice && <div role="status" className="toast">{notice}</div>}
        {!available ? <Panel title={currentPage ? 'Workspace unavailable' : 'Workspace not found'}>{currentPage && <p>Your role does not have access to this workspace.</p>}{canOpenWorkspace('hospital') && <button className="button" onClick={() => onNavigate('hospital')}>Return to hospital</button>}</Panel> : page === 'hospital' ? <HospitalHome state={state} agents={config.data?.agents} configError={config.isError} onRetryConfig={() => void config.refetch()}
          encounterId={encounterId} sessionKey={sessionKey} canOpenWorkspace={canOpenWorkspace} onNavigate={onNavigate} onOpenWorkload={openWorkload}
          status={{ stale: snapshot.isError, updatedAt: snapshot.dataUpdatedAt, onRefresh: () => snapshot.refetch() }} /> : page === 'models' ? <Models state={state} encounterId={encounterId} sessionKey={sessionKey} workerStatus={workerStatus} /> : <><div className="page-intro"><h1>{title}</h1></div><Workspaces simulationEnabled={data.simulation_enabled === true} key={page} page={page} activityRecord={auditRecord} insuranceRecord={page === 'insurance' ? auditRecord : ''} onActivityRecord={record => navigate({ pathname: '/activity', search: record ? '?' + new URLSearchParams({ record }) : '' }, { replace: true, preventScrollReset: true })} state={state} actor={actor} encounterId={encounterId} encounterExplicitlySelected={Boolean(encounterId && encounterId === explicitSelection)} onEncounter={setEncounterId} onCreatedEncounter={selectCreatedEncounter} run={run} canOpenWorkspace={canOpenWorkspace} onNavigate={onNavigate} workflowSummary={workflow_summary || []} config={config.data} /></>}
      </main><footer className="app-footer">Synthetic hospital workflow simulation · Advisory results · No diagnosis or treatment<span>MYT · UTC+08:00</span></footer>
    </div>
  </div>;
}
const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: true } } });
createRoot(document.getElementById('root')!).render(<React.StrictMode><QueryClientProvider client={queryClient}><BrowserRouter><App /></BrowserRouter></QueryClientProvider></React.StrictMode>);
