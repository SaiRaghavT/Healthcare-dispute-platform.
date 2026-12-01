import { BrowserRouter, Link, NavLink, Route, Routes, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useEffect, useMemo, useState } from 'react'
import './App.css'
import { navItems } from './config/navigation'
import { createMockIntakeDispute, exportDisputesCsv, getDisputes, resetDisputes, saveDisputes } from './services/disputeService'
import { getTasks, resetTasks, saveTasks } from './services/taskService'
import { acceptOffer, rejectOffer, submitOffer } from './services/negotiationService'
import { markProviderCounterofferReviewed, simulateMockProviderCounteroffer } from './services/providerNegotiationService'
import { closeDispute, prepareIdrSubmission, recordIdrDetermination, recordPayment, submitIdr } from './services/idrService'
import { getDocuments, resetDocuments, saveDocuments } from './services/documentService'
import { createAuditEntry, DISPUTE_STAGES, findDuplicateDisputes, getAmountInDispute, getDaysRemaining, getDisputeNextAction, getIdrReadiness, getMissingClaimReviewFields, getMissingIntakeFields } from './services/workflowService'
import ClaimLifecycleCRM from './pages/ClaimLifecycleCRM'
import PreIdrEngineApp from './pages/PreIdrEngineApp'

const currency = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
})

function formatMoney(value) {
  return currency.format(Number(value || 0))
}

function formatOptionalMoney(value) {
  return value === '' || value === null || value === undefined ? 'Missing' : formatMoney(value)
}

function formatDisputeAmount(dispute) {
  const amount = getAmountInDispute(dispute)
  return amount === null ? 'Missing' : formatMoney(amount)
}

function formatDateTime(value) {
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? 'Time not recorded'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

function getDateRange(days) {
  const now = new Date()
  return {
    today: now.toISOString().slice(0, 10),
    deadline: new Date(now.getTime() + days * 24 * 60 * 60 * 1000).toISOString().slice(0, 10),
  }
}

function getStatusTone(status) {
  const map = {
    Pending: 'status status-pending',
    'In Progress': 'status status-progress',
    'Needs More Info': 'status status-info',
    'Needs information': 'status status-info',
    'Not eligible': 'status status-danger',
    Resolved: 'status status-success',
    'Awaiting Determination': 'status status-warn',
    'Payment Pending': 'status status-warn',
    'Ready to Close': 'status status-progress',
    'Pending IDR': 'status status-pending',
    Closed: 'status status-neutral',
    'Not started': 'status status-neutral',
    'Agreement reached': 'status status-success',
    'Negotiation active': 'status status-progress',
    'Awaiting counteroffer': 'status status-warn',
  }
  return map[status] || 'status status-neutral'
}

function getDisputeActionHref(dispute) {
  if (getMissingIntakeFields(dispute).length) return `/disputes/${dispute.id}`
  if (dispute.status === 'Resolved') return `/crm?case=${dispute.id}`
  if (dispute.currentStage === 'Open Negotiation') return `/negotiation?case=${dispute.id}`
  if (['IDR Management', 'Payment & Closure'].includes(dispute.currentStage)) return `/idr?case=${dispute.id}`
  return `/disputes/${dispute.id}`
}

function getIdrStatusLabel(dispute) {
  if (dispute.status === 'Resolved') return 'Completed'
  if (dispute.negotiation?.status === 'Agreement reached') return 'Not required'
  if (dispute.idr?.determination === 'Determination recorded') return 'Determination received'
  if (dispute.idr?.submissionStatus === 'Submitted') return 'Awaiting determination'
  if (dispute.idr?.submissionStatus === 'Ready') return 'Ready to submit'
  if (dispute.idr?.submissionStatus === 'Not started') return 'Draft'
  return 'Validation required'
}

function WorkflowIndicator({ dispute }) {
  const missingIntake = getMissingIntakeFields(dispute).length > 0
  const currentIndex = dispute.status === 'Resolved'
    ? DISPUTE_STAGES.length
    : missingIntake || dispute.currentStage === 'Dispute Intake'
      ? 0
      : Math.max(0, DISPUTE_STAGES.indexOf(dispute.currentStage))
  const daysRemaining = getDaysRemaining(dispute.deadline)
  return (
    <div className="workflow-summary">
      <ol className="workflow-indicator" aria-label="Dispute workflow">
        {DISPUTE_STAGES.map((stage, index) => (
          <li key={stage} className={index < currentIndex ? 'complete' : index === currentIndex ? 'current' : 'upcoming'}>
            <span>{index < currentIndex ? '✓' : index + 1}</span>
            <small>{stage}</small>
          </li>
        ))}
      </ol>
      <div className="workflow-meta">
        <span><strong>Current stage:</strong> {dispute.status === 'Resolved' ? 'Completed' : (DISPUTE_STAGES[currentIndex] || dispute.currentStage)}</span>
        <span><strong>Status:</strong> {dispute.status}</span>
        <span><strong>Owner:</strong> {dispute.assignedUser || 'Unassigned'}</span>
        <span className={daysRemaining !== null && daysRemaining < 0 ? 'deadline-overdue' : ''}>
          <strong>Due:</strong> {dispute.deadline || 'Not set'}{daysRemaining !== null ? ` · ${daysRemaining < 0 ? `${Math.abs(daysRemaining)} days overdue` : daysRemaining === 0 ? 'Due today' : `${daysRemaining} days left`}` : ''}
        </span>
        <span><strong>Next action:</strong> {getDisputeNextAction(dispute)}</span>
      </div>
    </div>
  )
}

function CaseWorkspaceSummary({ dispute }) {
  return (
    <section className="case-workspace-summary">
      <div className="case-summary-heading">
        <div>
          <strong>{dispute.id}</strong>
          <span>{dispute.provider} · {dispute.member} · Claim {dispute.claimId || 'Missing'}</span>
        </div>
        <strong className="case-summary-amount">{formatDisputeAmount(dispute)}</strong>
      </div>
      <WorkflowIndicator dispute={dispute} />
    </section>
  )
}

export function LegacyApp() {
  const [disputes, setDisputes] = useState([])
  const [tasks, setTasks] = useState([])
  const [documents, setDocuments] = useState([])
  const [toast, setToast] = useState('')
  const [isLoaded, setIsLoaded] = useState(false)
  const [loadError, setLoadError] = useState('')

  useEffect(() => {
    let active = true
    const load = async () => {
      try {
        const [loadedDisputes, loadedTasks, loadedDocs] = await Promise.all([
          getDisputes(),
          getTasks(),
          getDocuments(),
        ])
        if (!active) return
        setDisputes(loadedDisputes)
        setTasks(loadedTasks)
        setDocuments(loadedDocs)
        setIsLoaded(true)
      } catch (error) {
        if (!active) return
        setLoadError(error instanceof Error ? error.message : 'Unable to load demo data.')
      }
    }

    load()
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (!isLoaded) return
    saveDisputes(disputes).catch((error) => {
      setToast(`Unable to save disputes: ${error.message}`)
    })
  }, [disputes, isLoaded])

  useEffect(() => {
    if (!isLoaded) return
    saveTasks(tasks).catch((error) => {
      setToast(`Unable to save tasks: ${error.message}`)
    })
  }, [tasks, isLoaded])

  useEffect(() => {
    if (!isLoaded) return
    saveDocuments(documents).catch((error) => {
      setToast(`Unable to save documents: ${error.message}`)
    })
  }, [documents, isLoaded])

  useEffect(() => {
    if (!toast) return undefined
    const timeout = setTimeout(() => setToast(''), 2200)
    return () => clearTimeout(timeout)
  }, [toast])

  const updateDispute = (disputeId, updater, successMessage) => {
    setDisputes((current) => current.map((item) => (item.id === disputeId ? updater(item) : item)))
    if (successMessage) setToast(successMessage)
  }

  const addTaskToState = (newTask) => {
    setTasks((current) => [newTask, ...current])
  }

  const resetDemoData = async () => {
    if (!window.confirm('Reset all demo changes to the original sample data?')) return
    try {
      const [refreshed, refreshedTasks, refreshedDocuments] = await Promise.all([
        resetDisputes(),
        resetTasks(),
        resetDocuments(),
      ])
      setDisputes(refreshed)
      setTasks(refreshedTasks)
      setDocuments(refreshedDocuments)
      setToast('Demo data reset to default mock dataset.')
    } catch (error) {
      setToast(`Unable to reset demo data: ${error.message}`)
    }
  }

  return (
    <BrowserRouter>
      <ScrollToTop />
      <div className="app-shell">
        <aside className="sidebar">
          <div className="brand-block">
            <div className="brand-mark">P</div>
            <div>
              <strong>Healthcare Dispute Platform</strong>
              <span>Payer operations</span>
            </div>
          </div>

          <nav className="nav-list" aria-label="Main navigation">
            {navItems.map((item) => (
              <NavLink
                key={item.path}
                to={item.path}
                end={item.path === '/'}
                className={({ isActive }) => (isActive ? 'nav-item active' : 'nav-item')}
              >
                <span>{item.label}</span>
              </NavLink>
            ))}
          </nav>
        </aside>

        <div className="main-pane">
          <AppHeader disputes={disputes} resetDemoData={resetDemoData} />
          <main className="content-area">
            {!isLoaded && !loadError ? <section className="panel empty-state"><h2>Loading payer workspace...</h2></section> : null}
            {loadError ? <section className="panel empty-state"><h2>Unable to load workspace</h2><p>{loadError}</p><button type="button" className="secondary-button" onClick={() => window.location.reload()}>Reload workspace</button></section> : null}
            {isLoaded ? <Routes>
              <Route path="/" element={<DashboardPage disputes={disputes} tasks={tasks} />} />
              <Route
                path="/disputes"
                element={<DisputeQueuePage disputes={disputes} setDisputes={setDisputes} />}
              />
              <Route
                path="/disputes/:id"
                element={<DisputeDetailsPage disputes={disputes} updateDispute={updateDispute} addTaskToState={addTaskToState} />}
              />
              <Route path="/pre-idr" element={<PreIdrPage disputes={disputes} />} />
              <Route path="/negotiation" element={<NegotiationPage disputes={disputes} updateDispute={updateDispute} />} />
              <Route path="/idr" element={<IdrPage disputes={disputes} updateDispute={updateDispute} />} />
              <Route path="/crm" element={<ClaimLifecycleCRM />} />
              <Route path="/documents" element={<DocumentsPage documents={documents} setDocuments={setDocuments} disputes={disputes} setDisputes={setDisputes} />} />
              <Route path="/tasks" element={<TasksPage tasks={tasks} setTasks={setTasks} setDisputes={setDisputes} />} />
              <Route path="/communications" element={<CommunicationsPage disputes={disputes} />} />
              <Route path="/reports" element={<ReportsPage disputes={disputes} />} />
              <Route path="/settings" element={<SettingsPage />} />
              <Route path="*" element={<NotFoundPage />} />
            </Routes> : null}
          </main>
        </div>
      </div>
      {toast ? <div className="toast">{toast}</div> : null}
    </BrowserRouter>
  )
}

function PortalRoutes() {
  const navigate = useNavigate()
  const [handoffAuth, setHandoffAuth] = useState(null)

  const handleNavigateApp = (targetApp, token) => {
    setHandoffAuth({ app: targetApp, token })
    navigate(targetApp === 'preidr' ? '/pre-idr' : '/crm')
  }

  const consumeInitialToken = () => setHandoffAuth(null)

  return (
    <Routes>
      <Route
        path="/pre-idr/*"
        element={
          <PreIdrEngineApp
            initialToken={handoffAuth?.app === 'preidr' ? handoffAuth.token : ''}
            onConsumeInitialToken={consumeInitialToken}
            onNavigateApp={handleNavigateApp}
          />
        }
      />
      <Route
        path="/crm/*"
        element={
          <ClaimLifecycleCRM
            initialToken={handoffAuth?.app === 'crm' ? handoffAuth.token : ''}
            onConsumeInitialToken={consumeInitialToken}
            onNavigateApp={handleNavigateApp}
          />
        }
      />
      <Route
        path="*"
        element={
          <PreIdrEngineApp
            initialToken={handoffAuth?.app === 'preidr' ? handoffAuth.token : ''}
            onConsumeInitialToken={consumeInitialToken}
            onNavigateApp={handleNavigateApp}
          />
        }
      />
    </Routes>
  )
}

function App() {
  return (
    <BrowserRouter>
      <PortalRoutes />
    </BrowserRouter>
  )
}

function ScrollToTop() {
  const { pathname } = useLocation()

  useEffect(() => {
    window.scrollTo(0, 0)
  }, [pathname])

  return null
}

function AppHeader({ disputes, resetDemoData }) {
  const location = useLocation()
  const navigate = useNavigate()
  const [search, setSearch] = useState('')
  const [profileOpen, setProfileOpen] = useState(false)
  const pageTitle = useMemo(() => {
    const mapping = {
      '/': 'Dashboard',
      '/disputes': 'Dispute Queue',
      '/pre-idr': 'Pre-IDR Review',
      '/negotiation': 'Open Negotiation',
      '/idr': 'IDR Management',
      '/crm': 'CRM Workspace',
      '/documents': 'Documents',
      '/tasks': 'Tasks',
      '/communications': 'Communications',
      '/reports': 'Reports',
      '/settings': 'Settings',
    }

    if (location.pathname.startsWith('/disputes/')) return 'Dispute Details'
    return mapping[location.pathname] || 'Dashboard'
  }, [location.pathname])

  const breadcrumbs = [
    'Payer organization',
    'BlueCross Payer Network',
    pageTitle,
  ]

  return (
    <header className="topbar">
      <div className="topbar__title-wrap">
        <p className="eyebrow">Payer organization</p>
        <div className="topbar__crumbs">
          {breadcrumbs.map((crumb, index) => (
            <span key={crumb + index}>{crumb}</span>
          ))}
        </div>
        <h1>{pageTitle}</h1>
      </div>

      <div className="topbar__controls">
        <div className="search-box">
          <span>⌕</span>
          <input
            type="search"
            placeholder="Search disputes"
            aria-label="Search disputes"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                navigate(`/disputes?q=${encodeURIComponent(search.trim())}`)
              }
            }}
          />
        </div>
        <button className="ghost-button" type="button" onClick={() => navigate('/disputes')}>
          🔔 {disputes.filter((item) => item.status === 'Pending').length}
        </button>
        <button className="ghost-button danger" type="button" onClick={resetDemoData}>
          Reset Demo Data
        </button>
        <div className="profile-menu-wrap">
          <button className="profile-pill" type="button" onClick={() => setProfileOpen((open) => !open)} aria-expanded={profileOpen}>
            <span className="avatar">BP</span>
            <span>
              <strong>Brendan Pierce</strong>
              <small>Payer Operations</small>
            </span>
          </button>
          {profileOpen ? <div className="profile-menu"><Link to="/settings" onClick={() => setProfileOpen(false)}>Profile and settings</Link><span>BlueCross Payer Network</span></div> : null}
        </div>
      </div>
    </header>
  )
}

function DashboardPage({ disputes, tasks }) {
  const metricCards = [
    { label: 'Total disputes', value: disputes.length, tone: 'blue' },
    { label: 'New disputes', value: disputes.filter((item) => ['Pending', 'Needs information'].includes(item.status)).length, tone: 'green' },
    { label: 'Pending Pre-IDR review', value: disputes.filter((item) => item.currentStage === 'Pre-IDR Review').length, tone: 'orange' },
    { label: 'Active negotiations', value: disputes.filter((item) => item.currentStage === 'Open Negotiation').length, tone: 'purple' },
    { label: 'IDR & payment', value: disputes.filter((item) => ['IDR Management', 'Payment & Closure'].includes(item.currentStage) && item.status !== 'Resolved').length, tone: 'red' },
    { label: 'Resolved disputes', value: disputes.filter((item) => item.status === 'Resolved').length, tone: 'teal' },
  ]

  const myTasks = tasks.filter((task) => task.assignee === 'Brendan Pierce' && !['Completed', 'Closed'].includes(task.status))
  const urgentDeadlines = disputes.filter((item) => item.status !== 'Resolved' && getDaysRemaining(item.deadline) !== null && getDaysRemaining(item.deadline) <= 7)
    .slice()
    .sort((a, b) => getDaysRemaining(a.deadline) - getDaysRemaining(b.deadline))
    .slice(0, 6)
  const newProviderOffers = disputes.filter((item) => item.negotiation?.providerOfferSubmission?.submittedAt && !item.negotiation.providerOfferSubmission.reviewedAt)
  const stageCounts = DISPUTE_STAGES.map((stage) => ({
    stage,
    count: disputes.filter((item) => item.status !== 'Resolved' && (getMissingIntakeFields(item).length ? stage === 'Dispute Intake' : item.currentStage === stage)).length,
  }))
  const recentlyUpdated = disputes
    .map((dispute) => ({ dispute, activity: dispute.auditHistory?.[0] }))
    .sort((a, b) => new Date(b.activity?.timestamp ?? b.activity?.date ?? 0) - new Date(a.activity?.timestamp ?? a.activity?.date ?? 0))
    .slice(0, 5)

  return (
    <div className="page-content">
      <section className="metric-grid">
        {metricCards.map((card) => (
          <article key={card.label} className={`metric-card ${card.tone}`}>
            <span>{card.label}</span>
            <strong>{card.value}</strong>
          </article>
        ))}
      </section>

      <section className="two-col-grid">
        <article className="panel panel-chart">
          <div className="panel-header">
            <h2>Disputes by stage</h2>
            <Link to="/disputes" className="small-button">Open queue</Link>
          </div>
          <ul className="stacked-list stage-list">{stageCounts.map(({ stage, count }) => <li key={stage}><Link to={`/disputes?stage=${encodeURIComponent(stage)}`}>{stage}</Link><strong>{count}</strong></li>)}</ul>
        </article>

        <article className="panel">
          <div className="panel-header">
            <h2>Recently updated disputes</h2>
          </div>
          <ul className="stacked-list">
            {recentlyUpdated.map(({ dispute, activity }) => (
              <li key={dispute.id}>
                <div><Link to={getDisputeActionHref(dispute)}><strong>{dispute.id}</strong></Link><small>{activity?.action ?? 'No recent activity'}</small></div>
                <span>{activity?.date ?? '—'}</span>
              </li>
            ))}
          </ul>
        </article>
      </section>

      <section className="three-col-grid">
        <article className="panel">
          <div className="panel-header">
            <h2>Urgent deadlines</h2>
          </div>
          <ul className="stacked-list">
            {urgentDeadlines.map((item) => (
              <li key={item.id}>
                <div><Link to={getDisputeActionHref(item)}><strong>{item.id}</strong></Link><small>{item.provider}</small></div>
                <span className={getDaysRemaining(item.deadline) < 0 ? 'deadline-overdue' : ''}>{getDaysRemaining(item.deadline) < 0 ? `${Math.abs(getDaysRemaining(item.deadline))}d overdue` : getDaysRemaining(item.deadline) === 0 ? 'Due today' : `${getDaysRemaining(item.deadline)}d left`}</span>
              </li>
            ))}
            {urgentDeadlines.length === 0 ? <li>No urgent deadlines in the next 7 days.</li> : null}
          </ul>
        </article>

        <article className="panel">
          <div className="panel-header">
            <h2>My Tasks</h2>
          </div>
          <ul className="stacked-list">
            {myTasks.slice(0, 5).map((task) => (
              <li key={task.id}>
                <div><Link to={task.caseId ? `/disputes/${task.caseId}` : '/crm'}><strong>{task.title}</strong></Link><small>{task.caseId ?? 'Unlinked case'}</small></div>
                <span>{task.dueDate || task.status}</span>
              </li>
            ))}
            {myTasks.length === 0 ? <li><span>No open tasks assigned to Brendan Pierce.</span></li> : null}
            <li><Link to="/crm">Open CRM workspace</Link></li>
          </ul>
        </article>

        <article className="panel">
          <div className="panel-header">
            <h2>New provider counteroffers</h2>
          </div>
          <ul className="stacked-list">
            {newProviderOffers.map((item) => (
              <li key={item.id}>
                <div><Link to={`/negotiation?case=${encodeURIComponent(item.id)}`}><strong>{item.id}</strong></Link><small>{formatMoney(item.negotiation.providerOffer)} · Submitted by provider</small></div>
                <span className="new-offer-badge">New</span>
              </li>
            ))}
            {newProviderOffers.length === 0 ? <li>No new provider counteroffers.</li> : null}
          </ul>
        </article>
      </section>
    </div>
  )
}

function DisputeQueuePage({ disputes, setDisputes }) {
  const [searchParams, setSearchParams] = useSearchParams()
  const search = searchParams.get('q') || ''
  const [statusFilter, setStatusFilter] = useState('All')
  const [stageFilter, setStageFilter] = useState(searchParams.get('stage') || 'All')
  const [ownerFilter, setOwnerFilter] = useState('All')
  const [priorityFilter, setPriorityFilter] = useState('All')
  const [dueDateFilter, setDueDateFilter] = useState('All')
  const [providerFilter, setProviderFilter] = useState('All')
  const [reasonFilter, setReasonFilter] = useState('All')
  const [serviceDateFrom, setServiceDateFrom] = useState('')
  const [serviceDateTo, setServiceDateTo] = useState('')
  const [sortKey, setSortKey] = useState('deadline')
  const [sortDirection, setSortDirection] = useState('asc')
  const [currentPage, setCurrentPage] = useState(1)
  const [intakeDraft, setIntakeDraft] = useState({
    claimId: '', provider: '', member: '', serviceDate: '', amount: '', billedAmount: '',
    allowedAmount: '', paidAmount: '', memberResponsibility: '', adjustments: '',
    receivedDate: '', assignedUser: 'R. Patel',
    deadline: '', priority: 'Medium', reason: '', claimType: 'Professional', placeOfService: '',
  })
  const [intakeMessage, setIntakeMessage] = useState('')

  const filteredDisputes = useMemo(() => {
    const term = search.trim().toLowerCase()
    let output = disputes.filter((dispute) => {
      const matchesSearch = !term || [dispute.id, dispute.claimId, dispute.provider, dispute.member, dispute.reason].join(' ').toLowerCase().includes(term)
      const matchesStatus = statusFilter === 'All' || dispute.status === statusFilter
      const actualStage = getMissingIntakeFields(dispute).length ? 'Dispute Intake' : dispute.currentStage
      const matchesStage = stageFilter === 'All' || actualStage === stageFilter || dispute.currentStage === stageFilter
      const matchesOwner = ownerFilter === 'All' || dispute.assignedUser === ownerFilter
      const matchesPriority = priorityFilter === 'All' || dispute.priority === priorityFilter
      const daysRemaining = getDaysRemaining(dispute.deadline)
      const matchesDueDate = dueDateFilter === 'All' ||
        (dueDateFilter === 'Overdue' && daysRemaining !== null && daysRemaining < 0) ||
        (dueDateFilter === 'Next 7 days' && daysRemaining !== null && daysRemaining >= 0 && daysRemaining <= 7) ||
        (dueDateFilter === 'Next 30 days' && daysRemaining !== null && daysRemaining >= 0 && daysRemaining <= 30)
      const matchesProvider = providerFilter === 'All' || dispute.provider === providerFilter
      const matchesReason = reasonFilter === 'All' || dispute.reason === reasonFilter
      const matchesDateFrom = !serviceDateFrom || dispute.serviceDate >= serviceDateFrom
      const matchesDateTo = !serviceDateTo || dispute.serviceDate <= serviceDateTo
      return matchesSearch && matchesStatus && matchesStage && matchesOwner && matchesPriority && matchesDueDate && matchesProvider && matchesReason && matchesDateFrom && matchesDateTo
    })

    output = [...output].sort((a, b) => {
      const left = (sortKey === 'amount' ? getAmountInDispute(a) : a[sortKey]) ?? ''
      const right = (sortKey === 'amount' ? getAmountInDispute(b) : b[sortKey]) ?? ''
      if (typeof left === 'number' && typeof right === 'number') {
        return sortDirection === 'asc' ? left - right : right - left
      }
      return sortDirection === 'asc'
        ? String(left).localeCompare(String(right))
        : String(right).localeCompare(String(left))
    })

    return output
  }, [disputes, search, statusFilter, stageFilter, ownerFilter, priorityFilter, dueDateFilter, providerFilter, reasonFilter, serviceDateFrom, serviceDateTo, sortKey, sortDirection])

  const pageCount = Math.max(1, Math.ceil(filteredDisputes.length / 5))
  const safePage = Math.min(currentPage, pageCount)
  const visibleRows = filteredDisputes.slice((safePage - 1) * 5, safePage * 5)
  const intakeCases = disputes.filter((item) => item.currentStage === 'Dispute Intake' || getMissingIntakeFields(item).length || item.status === 'Needs information')

  const updateAssignment = (disputeId, assignee) => {
    setDisputes((current) => current.map((item) => (item.id === disputeId ? {
      ...item,
      assignedUser: assignee,
      auditHistory: [createAuditEntry(`Case assigned to ${assignee}`), ...(item.auditHistory ?? [])],
    } : item)))
  }

  const clearFilters = () => {
    setSearchParams({})
    setStatusFilter('All')
    setStageFilter('All')
    setOwnerFilter('All')
    setPriorityFilter('All')
    setDueDateFilter('All')
    setProviderFilter('All')
    setReasonFilter('All')
    setServiceDateFrom('')
    setServiceDateTo('')
  }

  const submitIntake = (event) => {
    event.preventDefault()
    const invalidAmount = ['amount', 'billedAmount', 'allowedAmount', 'paidAmount', 'memberResponsibility', 'adjustments']
      .some((field) => intakeDraft[field] !== '' && (!Number.isFinite(Number(intakeDraft[field])) || Number(intakeDraft[field]) < 0))
    if (invalidAmount) {
      setIntakeMessage('All supplied claim amounts must be valid non-negative numbers.')
      return
    }
    const result = createMockIntakeDispute(intakeDraft, disputes)
    if (result.duplicates.length) {
      setIntakeMessage(`Possible duplicate: ${result.duplicates.map((item) => `${item.id} (${item.claimId})`).join(', ')}. Review the existing dispute before creating another.`)
      return
    }
    setDisputes((current) => [result.dispute, ...current])
    const missing = getMissingIntakeFields(result.dispute)
    setIntakeMessage(missing.length
      ? `Intake saved as ${result.dispute.id}. Needs information: ${missing.join(', ')}.`
      : `Intake saved as ${result.dispute.id}.`)
    setIntakeDraft((current) => ({ ...current, claimId: '', provider: '', member: '', serviceDate: '', amount: '', billedAmount: '', allowedAmount: '', paidAmount: '', memberResponsibility: '', adjustments: '', deadline: '', reason: '', placeOfService: '' }))
    setCurrentPage(1)
  }

  const downloadCsv = () => {
    const csv = exportDisputesCsv(filteredDisputes)
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = 'payer-dispute-queue.csv'
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
  }

  const sortColumn = (key) => {
    if (sortKey === key) {
      setSortDirection((current) => (current === 'asc' ? 'desc' : 'asc'))
    } else {
      setSortKey(key)
      setSortDirection('asc')
    }
  }

  const handleSearchChange = (value) => {
    setSearchParams((current) => {
      if (value) current.set('q', value)
      else current.delete('q')
      return current
    }, { replace: true })
    setCurrentPage(1)
  }

  return (
    <div className="page-content">
      <section className="panel">
        <div className="panel-header">
          <div>
            <h2>Dispute queue</h2>
            <p className="helper-text">Search, filter, assign, and review mock disputes from intake through closure.</p>
          </div>
        </div>
        <section className="intake-summary">
          <div className="panel-header">
            <div><h3>Intake review</h3><p className="helper-text">Review completeness and possible duplicates before opening each case.</p></div>
          </div>
          {intakeCases.map((dispute) => {
            const missing = getMissingIntakeFields(dispute)
            const duplicates = findDuplicateDisputes(dispute, disputes)
            return (
              <article key={dispute.id} className="intake-summary-card">
                <div className="case-summary-heading">
                  <div><strong>{dispute.id}</strong><span>{dispute.provider || 'Provider missing'} · {dispute.member || 'Member missing'}</span></div>
                  <span className={getStatusTone(missing.length ? 'Needs information' : dispute.status)}>{missing.length ? 'Needs information' : dispute.status}</span>
                </div>
                <div className="intake-facts">
                  <span><strong>Claim:</strong> {dispute.claimId || 'Missing'}</span>
                  <span><strong>Service date:</strong> {dispute.serviceDate || 'Missing'}</span>
                  <span><strong>Amount in dispute:</strong> {formatDisputeAmount(dispute)}</span>
                  <span><strong>Received:</strong> {dispute.receivedDate || 'Missing'}</span>
                  <span><strong>Owner:</strong> {dispute.assignedUser || 'Unassigned'}</span>
                  <span><strong>Deadline:</strong> {dispute.deadline || 'Missing'}</span>
                </div>
                {missing.length ? <p className="intake-warning"><strong>Missing required information:</strong> {missing.join(', ')}</p> : null}
                <p className={duplicates.length ? 'intake-warning' : 'helper-text'}>
                  {duplicates.length
                    ? `Possible duplicate of ${duplicates.map((item) => item.id).join(', ')} (claim, provider, member, and service date).`
                    : 'Duplicate check: no matching claim, provider, member, and service date found.'}
                </p>
                <Link className="primary-button" to={`/disputes/${dispute.id}`}>Review dispute</Link>
              </article>
            )
          })}
          {intakeCases.length === 0 ? <p className="empty-message">No incomplete intakes need review.</p> : null}
        </section>
        <details className="intake-create">
          <summary>Start new dispute intake</summary>
          <p className="helper-text">Incomplete intakes can be saved as Needs information. Duplicate matches are blocked.</p>
          <form className="intake-form-grid" onSubmit={submitIntake}>
            <label>Claim ID<input value={intakeDraft.claimId} onChange={(event) => setIntakeDraft((current) => ({ ...current, claimId: event.target.value }))} /></label>
            <label>Provider<input value={intakeDraft.provider} onChange={(event) => setIntakeDraft((current) => ({ ...current, provider: event.target.value }))} /></label>
            <label>Member<input value={intakeDraft.member} onChange={(event) => setIntakeDraft((current) => ({ ...current, member: event.target.value }))} /></label>
            <label>Service date<input type="date" value={intakeDraft.serviceDate} onChange={(event) => setIntakeDraft((current) => ({ ...current, serviceDate: event.target.value }))} /></label>
            <label>Amount in dispute<input type="number" min="0" step="0.01" value={intakeDraft.amount} onChange={(event) => setIntakeDraft((current) => ({ ...current, amount: event.target.value }))} /></label>
            <label>Billed amount<input type="number" min="0" step="0.01" value={intakeDraft.billedAmount} onChange={(event) => setIntakeDraft((current) => ({ ...current, billedAmount: event.target.value }))} /></label>
            <label>Allowed amount<input type="number" min="0" step="0.01" value={intakeDraft.allowedAmount} onChange={(event) => setIntakeDraft((current) => ({ ...current, allowedAmount: event.target.value }))} /></label>
            <label>Payer-paid amount<input type="number" min="0" step="0.01" value={intakeDraft.paidAmount} onChange={(event) => setIntakeDraft((current) => ({ ...current, paidAmount: event.target.value }))} /></label>
            <label>Member responsibility<input type="number" min="0" step="0.01" value={intakeDraft.memberResponsibility} onChange={(event) => setIntakeDraft((current) => ({ ...current, memberResponsibility: event.target.value }))} /></label>
            <label>Adjustments<input type="number" min="0" step="0.01" value={intakeDraft.adjustments} onChange={(event) => setIntakeDraft((current) => ({ ...current, adjustments: event.target.value }))} /></label>
            <label>Received date<input type="date" value={intakeDraft.receivedDate} onChange={(event) => setIntakeDraft((current) => ({ ...current, receivedDate: event.target.value }))} /></label>
            <label>Assigned owner<select value={intakeDraft.assignedUser} onChange={(event) => setIntakeDraft((current) => ({ ...current, assignedUser: event.target.value }))}>{['R. Patel', 'K. White', 'M. Cruz', 'J. Nguyen', 'T. Ross', 'Brendan Pierce'].map((user) => <option key={user}>{user}</option>)}</select></label>
            <label>Due date<input type="date" value={intakeDraft.deadline} onChange={(event) => setIntakeDraft((current) => ({ ...current, deadline: event.target.value }))} /></label>
            <label>Priority<select value={intakeDraft.priority} onChange={(event) => setIntakeDraft((current) => ({ ...current, priority: event.target.value }))}>{['High', 'Medium', 'Low'].map((priority) => <option key={priority}>{priority}</option>)}</select></label>
            <label>Claim type<input value={intakeDraft.claimType} onChange={(event) => setIntakeDraft((current) => ({ ...current, claimType: event.target.value }))} /></label>
            <label>Place of service<input value={intakeDraft.placeOfService} onChange={(event) => setIntakeDraft((current) => ({ ...current, placeOfService: event.target.value }))} /></label>
            <label>Reason<input value={intakeDraft.reason} onChange={(event) => setIntakeDraft((current) => ({ ...current, reason: event.target.value }))} /></label>
            <button type="submit" className="primary-button">Save intake</button>
          </form>
          {intakeMessage ? <p role="status" className="helper-text">{intakeMessage}</p> : null}
        </details>
        <div className="panel-header panel-header-actions">
          <div className="filter-row">
            <input
              type="text"
              value={search}
              onChange={(event) => handleSearchChange(event.target.value)}
              placeholder="Search case, provider, member..."
            />
            <select value={statusFilter} onChange={(event) => { setStatusFilter(event.target.value); setCurrentPage(1) }}>
              <option value="All">All statuses</option>
              {['Pending', 'In Progress', 'Needs information', 'Not eligible', 'Pending IDR', 'Awaiting Determination', 'Payment Pending', 'Ready to Close', 'Resolved', 'Closed'].map((status) => (
                <option key={status} value={status}>{status}</option>
              ))}
            </select>
            <select value={stageFilter} onChange={(event) => { setStageFilter(event.target.value); setCurrentPage(1) }}>
              <option value="All">All stages</option>
              {[...DISPUTE_STAGES, 'CRM Follow-up'].map((stage) => (
                <option key={stage} value={stage}>{stage}</option>
              ))}
            </select>
            <select value={ownerFilter} onChange={(event) => { setOwnerFilter(event.target.value); setCurrentPage(1) }}>
              <option value="All">All owners</option>
              {[...new Set(disputes.map((item) => item.assignedUser).filter(Boolean))].map((owner) => <option key={owner}>{owner}</option>)}
            </select>
            <select value={priorityFilter} onChange={(event) => { setPriorityFilter(event.target.value); setCurrentPage(1) }}>
              <option value="All">All priorities</option>
              {['High', 'Medium', 'Low'].map((priority) => <option key={priority}>{priority}</option>)}
            </select>
            <select value={dueDateFilter} onChange={(event) => { setDueDateFilter(event.target.value); setCurrentPage(1) }}>
              <option value="All">All due dates</option>
              {['Overdue', 'Next 7 days', 'Next 30 days'].map((due) => <option key={due}>{due}</option>)}
            </select>
            <select value={providerFilter} onChange={(event) => { setProviderFilter(event.target.value); setCurrentPage(1) }}>
              <option value="All">All providers</option>
              {[...new Set(disputes.map((item) => item.provider))].map((provider) => (
                <option key={provider} value={provider}>{provider}</option>
              ))}
            </select>
            <select value={reasonFilter} onChange={(event) => { setReasonFilter(event.target.value); setCurrentPage(1) }}>
              <option value="All">All reasons</option>
              {[...new Set(disputes.map((item) => item.reason))].map((reason) => (
                <option key={reason} value={reason}>{reason}</option>
              ))}
            </select>
            <label className="compact-label">Service date from<input type="date" value={serviceDateFrom} onChange={(event) => { setServiceDateFrom(event.target.value); setCurrentPage(1) }} /></label>
            <label className="compact-label">Service date to<input type="date" value={serviceDateTo} onChange={(event) => { setServiceDateTo(event.target.value); setCurrentPage(1) }} /></label>
            <button type="button" className="secondary-button" onClick={clearFilters}>Clear filters</button>
            <button type="button" className="primary-button" onClick={downloadCsv}>Export CSV</button>
          </div>
        </div>

        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                {['id', 'claimId', 'provider', 'member', 'serviceDate', 'receivedDate', 'amount', 'reason', 'currentStage', 'status', 'deadline', 'assignedUser'].map((key) => (
                  <th key={key}>
                    <button type="button" className="sort-button" onClick={() => sortColumn(key)}>{key === 'id' ? 'Case ID' : key === 'claimId' ? 'Claim ID' : key === 'provider' ? 'Provider' : key === 'member' ? 'Member' : key === 'serviceDate' ? 'Service date' : key === 'receivedDate' ? 'Received' : key === 'amount' ? 'Amount in dispute' : key === 'reason' ? 'Reason' : key === 'currentStage' ? 'Current stage' : key === 'status' ? 'Status' : key === 'deadline' ? 'Deadline' : 'Assigned user'}</button>
                  </th>
                ))}
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {visibleRows.map((dispute) => (
                <tr key={dispute.id} className="clickable-row">
                  <td>{dispute.id}</td>
                  <td>{dispute.claimId}</td>
                  <td>{dispute.provider}</td>
                  <td>{dispute.member}</td>
                  <td>{dispute.serviceDate}</td>
                  <td>{dispute.receivedDate || '—'}</td>
                  <td>{formatDisputeAmount(dispute)}</td>
                  <td>{dispute.reason}</td>
                  <td>{getMissingIntakeFields(dispute).length ? 'Dispute Intake' : dispute.currentStage}</td>
                  <td><span className={getStatusTone(dispute.status)}>{dispute.status}</span></td>
                  <td><span className={getDaysRemaining(dispute.deadline) < 0 && dispute.status !== 'Resolved' ? 'deadline-overdue' : ''}>{dispute.deadline || '—'}</span></td>
                  <td>
                    <select
                      value={dispute.assignedUser}
                      onChange={(event) => {
                        event.stopPropagation()
                        updateAssignment(dispute.id, event.target.value)
                      }}
                      onClick={(event) => event.stopPropagation()}
                    >
                      {['R. Patel', 'K. White', 'M. Cruz', 'J. Nguyen', 'T. Ross', 'Brendan Pierce'].map((user) => (
                        <option key={user} value={user}>{user}</option>
                      ))}
                    </select>
                  </td>
                  <td>
                    <Link className="small-button" to={`/disputes/${dispute.id}`}>Review dispute</Link>
                  </td>
                </tr>
              ))}
              {visibleRows.length === 0 ? <tr><td colSpan="13" className="empty-table-cell">No disputes match the current filters.</td></tr> : null}
            </tbody>
          </table>
        </div>

        <div className="pagination-row">
          <button type="button" className="secondary-button" onClick={() => setCurrentPage((page) => Math.max(1, page - 1))} disabled={currentPage === 1}>Previous</button>
          <span>Page {safePage} / {pageCount}</span>
          <button type="button" className="secondary-button" onClick={() => setCurrentPage((page) => Math.min(pageCount, page + 1))} disabled={safePage === pageCount}>Next</button>
        </div>
      </section>
    </div>
  )
}

function DisputeDetailsPage({ disputes, updateDispute, addTaskToState }) {
  const { id } = useParams()
  const navigate = useNavigate()
  const [detailParams] = useSearchParams()
  const dispute = disputes.find((item) => item.id === id)
  const initialSection = { claim: 'Claim', eligibility: 'Eligibility & QPA', documents: 'Documents' }[detailParams.get('section')] || 'Overview'
  const [activeTab, setActiveTab] = useState(initialSection)
  const [reviewNotes, setReviewNotes] = useState(dispute?.eligibility?.reviewNotes ?? '')
  const [intakeUpdates, setIntakeUpdates] = useState({})

  if (!dispute) {
    return <div className="page-content"><section className="panel empty-state"><h2>Case not found</h2><p>Open a valid dispute from the queue.</p></section></div>
  }

  const handleAddNote = () => {
    const note = window.prompt('Add an internal note for this dispute:')?.trim()
    if (!note) return
    updateDispute(
      dispute.id,
      (item) => ({
        ...item,
        auditHistory: [createAuditEntry(`Internal note: ${note}`), ...(item.auditHistory ?? [])],
      }),
      'Internal note added.'
    )
  }

  const handleCreateTask = () => {
    const title = window.prompt('Task title:')?.trim()
    if (!title) return
    const newTask = {
      id: `T-${crypto.randomUUID()}`,
      title,
      caseId: dispute.id,
      status: 'Open',
      assignee: 'Brendan Pierce',
      dueDate: '',
    }
    addTaskToState(newTask)
    updateDispute(dispute.id, (item) => ({
      ...item,
      tasks: [...(item.tasks ?? []), { ...newTask, id: newTask.id }],
      auditHistory: [createAuditEntry(`Task created: ${title}`), ...(item.auditHistory ?? [])],
    }), 'Task created.')
  }

  const handleReturnForInfo = () => {
    const reason = window.prompt('Reason for requesting more information:')
    if (!reason?.trim()) return
    updateDispute(dispute.id, (item) => ({
      ...item,
      status: 'Needs information',
      currentStage: 'Pre-IDR Review',
      eligibility: { ...item.eligibility, status: 'Pending', decision: 'Needs more information', reviewNotes: reason.trim() },
      auditHistory: [createAuditEntry(`More information requested: ${reason.trim()}`), ...(item.auditHistory ?? [])],
    }), 'Case returned for additional information.')
  }

  const updateEligibilityItem = (label, changes) => {
    updateDispute(dispute.id, (item) => ({
      ...item,
      eligibility: {
        ...item.eligibility,
        checklist: (item.eligibility.checklist ?? []).map((entry) => entry.label === label ? { ...entry, ...changes } : entry),
      },
    }))
  }

  const recordEligibilityDecision = (decision) => {
    const checklist = dispute.eligibility.checklist ?? []
    const results = checklist.map((item) => item.result || (item.done ? 'Pass' : 'Needs review'))
    const incompleteIntake = getMissingIntakeFields(dispute).length > 0
    const reviewComplete = results.every((result) => ['Pass', 'Fail'].includes(result))
    if (decision === 'Eligible' && (incompleteIntake || getMissingClaimReviewFields(dispute).length || !dispute.claimReviewComplete || results.some((result) => result !== 'Pass'))) {
      window.alert('Complete the intake, claim review, and every eligibility criterion as Pass before starting negotiation.')
      return
    }
    if (decision === 'Not eligible' && (!dispute.claimReviewComplete || !reviewComplete || !results.includes('Fail'))) {
      window.alert('Complete the claim review, evaluate every criterion as Pass or Fail, and record at least one failing criterion before choosing Not eligible.')
      return
    }
    if (decision !== 'Eligible' && !reviewNotes.trim()) {
      window.alert('Enter a reason for Not eligible or Needs more information.')
      return
    }
    const { today, deadline: negotiationDeadline } = getDateRange(10)
    const startsNegotiation = decision === 'Eligible'
    const status = decision === 'Needs more information' ? 'Needs information' : decision
    updateDispute(dispute.id, (item) => ({
      ...item,
      status: startsNegotiation ? 'In Progress' : status,
      currentStage: startsNegotiation ? 'Open Negotiation' : 'Pre-IDR Review',
      eligibility: {
        ...item.eligibility,
        status: decision,
        decision,
        reviewNotes: reviewNotes.trim(),
      },
      negotiation: startsNegotiation ? {
        ...item.negotiation,
        startDate: today,
        endDate: negotiationDeadline,
        deadline: negotiationDeadline,
        status: 'Negotiation active',
      } : item.negotiation,
      auditHistory: [createAuditEntry(
        decision === 'Eligible' ? 'Eligibility decision: Eligible' : `Eligibility decision: ${decision} — ${reviewNotes.trim()}`
      ), ...(item.auditHistory ?? [])],
    }), startsNegotiation ? 'Eligible decision recorded. Case moved to negotiation.' : `${decision} decision recorded.`)
    if (startsNegotiation) navigate(`/negotiation?case=${encodeURIComponent(dispute.id)}`)
  }

  const saveIntakeUpdates = () => {
    const numericFields = ['amount', 'billedAmount', 'allowedAmount', 'paidAmount', 'memberResponsibility', 'adjustments']
    const updates = { ...intakeUpdates }
    for (const field of numericFields) {
      if (updates[field] !== undefined) updates[field] = updates[field] === '' ? '' : Number(updates[field])
    }
    const candidate = { ...dispute, ...updates }
    const duplicates = findDuplicateDisputes(candidate, disputes)
    if (duplicates.length) {
      window.alert(`Possible duplicate of ${duplicates.map((item) => item.id).join(', ')}. Resolve the duplicate before saving these intake details.`)
      return
    }
    const missing = getMissingIntakeFields(candidate)
    updateDispute(dispute.id, (item) => ({
      ...item,
      ...updates,
      currentStage: missing.length ? 'Dispute Intake' : item.currentStage === 'Dispute Intake' ? 'Pre-IDR Review' : item.currentStage,
      status: missing.length ? 'Needs information' : item.currentStage === 'Dispute Intake' ? 'Pending' : item.status,
      claimType: updates.claimType ?? item.claimType,
      pos: updates.pos ?? item.pos,
      providerInfo: { ...item.providerInfo, name: updates.provider ?? item.providerInfo.name },
      memberInfo: { ...item.memberInfo, name: updates.member ?? item.memberInfo.name },
      claim: {
        ...item.claim,
        claimType: updates.claimType ?? item.claim.claimType,
        serviceDate: updates.serviceDate ?? item.claim.serviceDate,
        placeOfService: updates.pos ?? item.claim.placeOfService,
        billedAmount: updates.billedAmount ?? item.claim.billedAmount,
        allowedAmount: updates.allowedAmount ?? item.claim.allowedAmount,
        paidAmount: updates.paidAmount ?? item.claim.paidAmount,
        adjustments: updates.adjustments ?? item.claim.adjustments,
        memberResponsibility: updates.memberResponsibility ?? item.claim.memberResponsibility,
      },
      eligibility: {
        ...item.eligibility,
        amountInDispute: updates.amount ?? item.eligibility.amountInDispute,
        billedAmount: updates.billedAmount ?? item.eligibility.billedAmount,
        paidAmount: updates.paidAmount ?? item.eligibility.paidAmount,
        qpaAmount: updates.allowedAmount ?? item.eligibility.qpaAmount,
      },
      auditHistory: [createAuditEntry(missing.length ? 'Intake information updated; more information still required' : 'Intake information completed'), ...(item.auditHistory ?? [])],
    }), missing.length ? 'Intake saved. Required information is still missing.' : 'Intake information saved.')
    setIntakeUpdates({})
  }

  const primaryAction = () => {
    if (getMissingIntakeFields(dispute).length || getMissingClaimReviewFields(dispute).length) {
      setActiveTab('Overview')
      return
    }
    if (dispute.currentStage === 'Pre-IDR Review') {
      setActiveTab(dispute.claimReviewComplete ? 'Eligibility & QPA' : 'Claim')
      return
    }
    if (dispute.currentStage === 'Open Negotiation') {
      navigate('/negotiation')
      return
    }
    if (dispute.currentStage === 'IDR Management') {
      navigate('/idr')
      return
    }
    if (dispute.status === 'Resolved') {
      navigate('/crm')
      return
    }
    navigate('/idr')
  }

  const primaryActionLabel = getDisputeNextAction(dispute)

  const renderTabContent = () => {
    switch (activeTab) {
      case 'Overview':
        return (
          <>
          <div className="detail-grid">
            <div className="detail-card">
              <h3>Case overview</h3>
              <p><strong>Case ID:</strong> {dispute.id}</p>
              <p><strong>Member:</strong> {dispute.member}</p>
              <p><strong>Provider:</strong> {dispute.provider}</p>
              <p><strong>Amount in dispute:</strong> {formatDisputeAmount(dispute)}</p>
              <p><strong>Received date:</strong> {dispute.receivedDate || 'Missing'}</p>
              <p><strong>Deadline:</strong> {dispute.deadline}</p>
              <p><strong>Claim:</strong> {dispute.claimId} · {dispute.claimType}</p>
              <p><strong>Service date:</strong> {dispute.serviceDate} · {dispute.pos}</p>
            </div>
            <div className="detail-card">
              <h3>Workflow status</h3>
              <p><strong>Stage:</strong> {dispute.currentStage}</p>
              <p><strong>Status:</strong> <span className={getStatusTone(dispute.status)}>{dispute.status}</span></p>
              <p><strong>Assigned:</strong> {dispute.assignedUser}</p>
              <p><strong>Priority:</strong> {dispute.priority}</p>
              <p><strong>Provider:</strong> {dispute.providerInfo.name} · {dispute.providerInfo.specialty}</p>
              <p><strong>Member:</strong> {dispute.memberInfo.name} · {dispute.memberInfo.memberId}</p>
              <p><strong>Coverage:</strong> {dispute.memberInfo.plan} · {dispute.memberInfo.coveragePeriod}</p>
              <p><strong>Payer:</strong> {dispute.memberInfo.payer}</p>
              <p><strong>Next action:</strong> {primaryActionLabel}</p>
              <div className="financial-summary">
                <span>Billed <strong>{formatOptionalMoney(dispute.billedAmount)}</strong></span>
                <span>Allowed <strong>{formatOptionalMoney(dispute.allowedAmount)}</strong></span>
                <span>Paid <strong>{formatOptionalMoney(dispute.paidAmount)}</strong></span>
                <span>Member responsibility <strong>{formatOptionalMoney(dispute.memberResponsibility)}</strong></span>
                <span>Adjustments <strong>{formatOptionalMoney(dispute.adjustments)}</strong></span>
                <span>Amount in dispute <strong>{formatDisputeAmount(dispute)}</strong></span>
              </div>
            </div>
          </div>
          {getMissingIntakeFields(dispute).length || getMissingClaimReviewFields(dispute).length || !dispute.claimReviewComplete ? (
            <section className="detail-card intake-edit-panel">
              <h3>Complete intake and claim details</h3>
              <p>Required intake and adjudication values must be present before eligibility can advance to negotiation.</p>
              <form className="intake-form-grid" onSubmit={(event) => { event.preventDefault(); saveIntakeUpdates() }}>
                <label>Claim ID<input value={intakeUpdates.claimId ?? dispute.claimId ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, claimId: event.target.value }))} /></label>
                <label>Provider<input value={intakeUpdates.provider ?? dispute.provider ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, provider: event.target.value }))} /></label>
                <label>Member<input value={intakeUpdates.member ?? dispute.member ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, member: event.target.value }))} /></label>
                <label>Service date<input type="date" value={intakeUpdates.serviceDate ?? dispute.serviceDate ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, serviceDate: event.target.value }))} /></label>
                <label>Received date<input type="date" value={intakeUpdates.receivedDate ?? dispute.receivedDate ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, receivedDate: event.target.value }))} /></label>
                <label>Amount in dispute<input type="number" min="0" step="0.01" value={intakeUpdates.amount ?? getAmountInDispute(dispute) ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, amount: event.target.value }))} /></label>
                <label>Assigned owner<select value={intakeUpdates.assignedUser ?? dispute.assignedUser ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, assignedUser: event.target.value }))}>{['R. Patel', 'K. White', 'M. Cruz', 'J. Nguyen', 'T. Ross', 'Brendan Pierce'].map((user) => <option key={user}>{user}</option>)}</select></label>
                <label>Due date<input type="date" value={intakeUpdates.deadline ?? dispute.deadline ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, deadline: event.target.value }))} /></label>
                <label>Priority<select value={intakeUpdates.priority ?? dispute.priority ?? 'Medium'} onChange={(event) => setIntakeUpdates((current) => ({ ...current, priority: event.target.value }))}>{['High', 'Medium', 'Low'].map((priority) => <option key={priority}>{priority}</option>)}</select></label>
                <label>Claim type<input value={intakeUpdates.claimType ?? dispute.claim?.claimType ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, claimType: event.target.value }))} /></label>
                <label>Place of service<input value={intakeUpdates.pos ?? dispute.claim?.placeOfService ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, pos: event.target.value }))} /></label>
                <label>Billed amount<input type="number" min="0" step="0.01" value={intakeUpdates.billedAmount ?? dispute.claim?.billedAmount ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, billedAmount: event.target.value }))} /></label>
                <label>Allowed amount<input type="number" min="0" step="0.01" value={intakeUpdates.allowedAmount ?? dispute.claim?.allowedAmount ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, allowedAmount: event.target.value }))} /></label>
                <label>Payer-paid amount<input type="number" min="0" step="0.01" value={intakeUpdates.paidAmount ?? dispute.claim?.paidAmount ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, paidAmount: event.target.value }))} /></label>
                <label>Member responsibility<input type="number" min="0" step="0.01" value={intakeUpdates.memberResponsibility ?? dispute.claim?.memberResponsibility ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, memberResponsibility: event.target.value }))} /></label>
                <label>Adjustments<input type="number" min="0" step="0.01" value={intakeUpdates.adjustments ?? dispute.claim?.adjustments ?? ''} onChange={(event) => setIntakeUpdates((current) => ({ ...current, adjustments: event.target.value }))} /></label>
                <button type="submit" className="primary-button">Save intake and claim details</button>
              </form>
            </section>
          ) : null}
          </>
        )
      case 'Provider':
        return <div className="detail-card"><h3>Provider information</h3>{Object.entries(dispute.providerInfo).map(([key, value]) => (<p key={key}><strong>{key}:</strong> {value}</p>))}</div>
      case 'Member and Coverage':
        return <div className="detail-card"><h3>Member & coverage</h3>{Object.entries(dispute.memberInfo).map(([key, value]) => (<p key={key}><strong>{key}:</strong> {value}</p>))}</div>
      case 'Claim':
        return (
          <div className="detail-card">
            <h3>Claim review</h3>
            <div className="detail-grid financial-grid">
              <p><strong>Claim type:</strong> {dispute.claim.claimType}</p>
              <p><strong>Service date:</strong> {dispute.claim.serviceDate}</p>
              <p><strong>Place of service:</strong> {dispute.claim.placeOfService}</p>
              <p><strong>Payer:</strong> {dispute.payerOrganization}</p>
              <p><strong>Provider:</strong> {dispute.provider}</p>
              <p><strong>Diagnosis codes:</strong> {(dispute.claim.diagnosisCodes ?? []).join(', ') || 'Not provided'}</p>
              <p><strong>Billed:</strong> {formatOptionalMoney(dispute.claim.billedAmount)}</p>
              <p><strong>Allowed:</strong> {formatOptionalMoney(dispute.claim.allowedAmount)}</p>
              <p><strong>Paid:</strong> {formatOptionalMoney(dispute.claim.paidAmount)}</p>
              <p><strong>Member responsibility:</strong> {formatOptionalMoney(dispute.claim.memberResponsibility ?? dispute.memberResponsibility)}</p>
              <p><strong>Adjustments:</strong> {formatOptionalMoney(dispute.claim.adjustments)}</p>
              <p><strong>Amount in dispute:</strong> {formatDisputeAmount(dispute)}</p>
            </div>
            <h4>Service lines</h4>
            <div className="table-wrap">
              <table className="data-table small-table"><thead><tr><th>ID</th><th>Description</th><th>Qty</th><th>Billed</th><th>Allowed</th><th>Paid</th></tr></thead><tbody>{(dispute.serviceLines ?? []).map((line) => <tr key={line.id}><td>{line.id}</td><td>{line.description}</td><td>{line.quantity}</td><td>{formatMoney(line.billed)}</td><td>{formatMoney(line.allowed)}</td><td>{formatMoney(line.paid)}</td></tr>)}{!dispute.serviceLines?.length ? <tr><td colSpan="6">No service lines provided.</td></tr> : null}</tbody></table>
            </div>
            <button type="button" className="primary-button" disabled={dispute.claimReviewComplete} onClick={() => {
              const missingReviewFields = [...getMissingIntakeFields(dispute), ...getMissingClaimReviewFields(dispute)]
              if (missingReviewFields.length) {
                window.alert(`Complete required intake and claim fields before marking review complete: ${missingReviewFields.join(', ')}.`)
                return
              }
              updateDispute(dispute.id, (item) => ({ ...item, claimReviewComplete: true, auditHistory: [createAuditEntry('Claim review completed'), ...(item.auditHistory ?? [])] }), 'Claim review marked complete.')
              setActiveTab('Eligibility & QPA')
            }}>{dispute.claimReviewComplete ? 'Claim review complete' : 'Mark claim review complete'}</button>
          </div>
        )
      case 'Eligibility & QPA':
        return (
          <div className="detail-card">
            <h3>Eligibility review</h3>
            <p className="synthetic-note">Illustrative synthetic values for demonstration only. Not a legal or regulatory determination.</p>
            <h4>Eligibility criteria and evidence</h4>
            <ul className="checklist">
              {(dispute.eligibility.checklist ?? []).map((item) => {
                const result = item.result || (item.done ? 'Pass' : 'Needs review')
                return (
                  <li key={item.label} className="eligibility-criterion">
                    <strong>{item.label}</strong>
                    <label>Result<select value={result} onChange={(event) => updateEligibilityItem(item.label, { result: event.target.value, done: event.target.value === 'Pass' })}>
                      {['Pass', 'Fail', 'Needs review', 'Missing information'].map((status) => <option key={status}>{status}</option>)}
                    </select></label>
                    <label>Supporting evidence / reason<input value={item.evidence ?? (item.done ? 'Reviewed against the mock claim and coverage record.' : 'Required evidence is not yet documented.')} onChange={(event) => updateEligibilityItem(item.label, { evidence: event.target.value })} /></label>
                  </li>
                )
              })}
            </ul>
            <h4>QPA review</h4>
            <div className="detail-grid financial-grid">
              <p><strong>QPA amount:</strong> {formatOptionalMoney(dispute.eligibility.qpaAmount)}</p>
              <p><strong>Billed amount:</strong> {formatOptionalMoney(dispute.eligibility.billedAmount)}</p>
              <p><strong>Paid amount:</strong> {formatOptionalMoney(dispute.eligibility.paidAmount)}</p>
              <p><strong>Amount in dispute:</strong> {formatOptionalMoney(dispute.eligibility.amountInDispute)}</p>
            </div>
            <p><strong>Findings:</strong> {dispute.eligibility.reviewFindings}</p>
            <h4>Decision</h4>
            <p><strong>Current decision:</strong> {dispute.eligibility.decision || 'Not recorded'}</p>
            <label>Reason (required for Not eligible or Needs more information)<textarea value={reviewNotes} onChange={(event) => setReviewNotes(event.target.value)} rows="3" /></label>
            <div className="inline-actions decision-actions">
              <button type="button" className="primary-button" onClick={() => recordEligibilityDecision('Eligible')}>Confirm eligibility &amp; start negotiation</button>
              <button type="button" className="secondary-button" onClick={() => recordEligibilityDecision('Not eligible')}>Not eligible</button>
              <button type="button" className="secondary-button" onClick={() => recordEligibilityDecision('Needs more information')}>Needs more information</button>
            </div>
          </div>
        )
      case 'Negotiation':
        return <div className="detail-card"><h3>Negotiation</h3><p><strong>Status:</strong> {dispute.negotiation.status}</p><p><strong>Initial offer:</strong> {formatMoney(dispute.negotiation.initialOffer)}</p><p><strong>Payer offer:</strong> {formatMoney(dispute.negotiation.payerOffer)}</p><p><strong>Provider offer:</strong> {formatMoney(dispute.negotiation.providerOffer)}</p><p><strong>Deadline:</strong> {dispute.negotiation.deadline || 'Not started'}</p><ul>{dispute.negotiation.notes.map((note, index) => <li key={`${note}-${index}`}>{note}</li>)}</ul><Link className="primary-button" to="/negotiation">Open negotiation workspace</Link></div>
      case 'IDR':
        return <div className="detail-card"><h3>IDR details</h3><p><strong>Status:</strong> {getIdrStatusLabel(dispute)}</p><p><strong>Submission status:</strong> {dispute.idr.submissionStatus}</p><p><strong>Payment status:</strong> {dispute.idr.paymentStatus}</p><p><strong>Selected entity:</strong> {dispute.idr.selectedEntity}</p><p><strong>Determination:</strong> {dispute.idr.determination}</p></div>
      case 'Documents':
        return <div className="detail-card"><h3>Supporting documents</h3><p>Required for IDR submission: {(dispute.idr.requiredDocuments ?? []).join(', ') || 'No document checklist configured.'}</p><ul>{(dispute.documents ?? []).map((document) => <li key={document.name}>{document.name} — {document.type} · {document.status}</li>)}</ul>{!dispute.documents?.length ? <p>No supporting documents have been added to this mock dispute.</p> : null}</div>
      case 'CRM Activity':
        return <div className="detail-card"><h3>CRM activity</h3><h4>Tasks</h4>{dispute.tasks.map((task) => <p key={task.id}>{task.title} — {task.status} · {task.assignee}</p>)}<h4>Communications</h4>{dispute.communications.map((item) => <p key={item.subject}><strong>{item.subject}</strong> {item.summary}</p>)}<h4>Audit history</h4>{dispute.auditHistory.map((entry, index) => <p key={`${entry.date}-${index}`}>{entry.date}: {entry.action} ({entry.user})</p>)}</div>
      case 'Audit History':
        return <div className="detail-card"><h3>Audit history</h3>{dispute.auditHistory.map((entry, index) => <p key={`${entry.date}-${index}`}>{entry.date}: {entry.action} ({entry.user})</p>)}</div>
      default:
        return null
    }
  }

  return (
    <div className="page-content">
      <section className="panel detail-panel">
        <div className="detail-header">
          <div>
            <p className="eyebrow">Case workspace</p>
            <h2>{dispute.id} · {dispute.provider}</h2>
            <p>{dispute.claimId} · {dispute.member} · {dispute.deadline}</p>
          </div>
          <div className="detail-actions">
            <button type="button" className="primary-button" onClick={handleAddNote}>Add note</button>
            <button type="button" className="secondary-button" onClick={handleCreateTask}>Create task</button>
            {dispute.currentStage === 'Pre-IDR Review' ? <button type="button" className="secondary-button" onClick={handleReturnForInfo}>Return for info</button> : null}
            <button type="button" className="primary-button" onClick={primaryAction}>{primaryActionLabel}</button>
          </div>
        </div>

        <CaseWorkspaceSummary dispute={dispute} />
        <div className="next-action-banner">
          <div>
            <p className="eyebrow">Next recommended step</p>
            <strong>{primaryActionLabel}</strong>
            <span>{getMissingIntakeFields(dispute).length ? `Complete required intake information: ${getMissingIntakeFields(dispute).join(', ')}.` : dispute.currentStage === 'Pre-IDR Review' ? 'Review claim details, then evaluate the eligibility criteria and record one of the three decisions.' : dispute.currentStage === 'Open Negotiation' ? `Compare offers and record an agreement or no agreement. Negotiation deadline: ${dispute.negotiation.deadline || dispute.deadline}.` : ['IDR Management', 'Payment & Closure'].includes(dispute.currentStage) ? 'Validate and submit IDR where needed, record the determination, then payment; closure requires a separate confirmation.' : 'CRM tasks and notes do not change the dispute stage.'}</span>
          </div>
          <button type="button" className="primary-button" onClick={primaryAction}>{primaryActionLabel}</button>
        </div>

        <div className="tab-list" role="tablist" aria-label="Dispute sections">
          {['Overview', 'Claim', 'Eligibility & QPA', 'Negotiation', 'IDR', 'Documents', 'CRM Activity'].map((tab) => (
            <button key={tab} type="button" className={activeTab === tab ? 'tab tab-active' : 'tab'} onClick={() => setActiveTab(tab)}>
              {tab}
            </button>
          ))}
        </div>

        {renderTabContent()}
      </section>
    </div>
  )
}

function PreIdrPage({ disputes }) {
  const cases = disputes.filter((item) => item.currentStage === 'Pre-IDR Review' || item.status === 'Needs information' || item.currentStage === 'Dispute Intake')

  return (
    <div className="page-content">
      <section className="panel">
        <div className="panel-header">
          <h2>Pre-IDR review queue</h2>
          <p>Review overview, claim/adjudication, eligibility, QPA, documents, and decision in each case workspace. Incomplete eligibility blocks negotiation.</p>
        </div>
        <div className="case-list">
          {cases.map((dispute) => (
            <article key={dispute.id} className="case-card">
              <div>
                <strong>{dispute.id}</strong>
                <p>{dispute.provider} · {dispute.member}</p>
                <small>Claim {dispute.claimId || 'Missing'} · Service {dispute.serviceDate || 'Missing'} · Received {dispute.receivedDate || 'Missing'}</small>
              </div>
              <span className={getStatusTone(dispute.status)}>{dispute.status}</span>
              <p><strong>Amount in dispute:</strong> {formatDisputeAmount(dispute)} · <strong>Owner:</strong> {dispute.assignedUser} · <strong>Due:</strong> {dispute.deadline}</p>
              <p>{dispute.reason}</p>
              <CaseWorkspaceSummary dispute={dispute} />
              <Link className="primary-button" to={`/disputes/${dispute.id}`}>Review dispute</Link>
            </article>
          ))}
          {cases.length === 0 ? <p className="empty-message">No disputes currently need Pre-IDR review.</p> : null}
        </div>
      </section>
    </div>
  )
}

function NegotiationPage({ disputes, updateDispute }) {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const selectedCase = searchParams.get('case')
  const cases = disputes.filter((item) => item.currentStage === 'Open Negotiation' && (!selectedCase || item.id === selectedCase))
  const [offerValues, setOfferValues] = useState({})
  const [notes, setNotes] = useState({})

  const submitPayerOffer = async (disputeId) => {
    const dispute = disputes.find((item) => item.id === disputeId)
    const rawAmount = offerValues[disputeId]
    const amount = Number(rawAmount)
    if (rawAmount === undefined || rawAmount === '') {
      window.alert('Enter an offer amount before submitting.')
      return
    }
    if (!Number.isFinite(amount) || amount < 0) {
      window.alert('Offer amount must be a valid non-negative number.')
      return
    }

    try {
      const result = await submitOffer(dispute, amount, 'payer')
      updateDispute(disputeId, () => result, 'Payer offer submitted.')
    } catch (error) {
      window.alert(error instanceof Error ? error.message : 'Unable to submit payer offer.')
    }
  }

  const simulateProviderSubmission = async (dispute) => {
    try {
      const updated = await simulateMockProviderCounteroffer(dispute)
      updateDispute(dispute.id, () => updated, 'Mock provider counteroffer received.')
    } catch (error) {
      window.alert(error instanceof Error ? error.message : 'Unable to receive mock provider counteroffer.')
    }
  }

  const markProviderOfferReviewed = (dispute) => {
    updateDispute(
      dispute.id,
      (item) => markProviderCounterofferReviewed(item),
      'Provider counteroffer marked as reviewed.'
    )
  }

  const handleUnsuccessful = (dispute) => {
    if (!(Number(dispute.negotiation.payerOffer) > 0) || !(Number(dispute.negotiation.providerOffer) > 0)) {
      window.alert('Record both a payer offer and a provider offer before closing negotiation without agreement.')
      return
    }
    if (!window.confirm(`End negotiation for ${dispute.id} without agreement and move it to IDR?`)) return
    const { deadline: initiationDeadline } = getDateRange(10)
    updateDispute(dispute.id, (item) => ({
      ...item,
      currentStage: 'IDR Management',
      status: 'Pending IDR',
      idr: { ...item.idr, status: 'Validation required', submissionStatus: 'Validation required', initiationDeadline },
      negotiation: {
        ...item.negotiation,
        status: 'No agreement reached',
        notes: [...(item.negotiation.notes ?? []), 'Negotiation closed without agreement.'],
      },
      auditHistory: [createAuditEntry('No agreement reached; negotiation ended and IDR readiness started'), ...(item.auditHistory ?? [])],
    }), 'Negotiation closed. Case moved to IDR.')
    navigate(`/idr?case=${encodeURIComponent(dispute.id)}`)
  }

  const addNegotiationNote = (dispute) => {
    const note = notes[dispute.id]?.trim()
    if (!note) {
      window.alert('Enter a negotiation note first.')
      return
    }
    updateDispute(dispute.id, (item) => ({
      ...item,
      negotiation: { ...item.negotiation, notes: [...item.negotiation.notes, note] },
      auditHistory: [createAuditEntry(`Negotiation note added: ${note}`), ...(item.auditHistory ?? [])],
    }), 'Negotiation note added.')
    setNotes((current) => ({ ...current, [dispute.id]: '' }))
  }

  return (
    <div className="page-content">
      <section className="panel">
        <div className="panel-header">
          <h2>Open negotiation</h2>
        </div>
        <div className="case-list">
          {cases.map((dispute) => (
            <article key={dispute.id} className="case-card negotiation-card">
              {(() => {
                const providerSubmission = dispute.negotiation.providerOfferSubmission
                const hasNewProviderOffer = Boolean(providerSubmission?.submittedAt && !providerSubmission.reviewedAt)
                return (
                  <section className={`provider-offer-panel${hasNewProviderOffer ? ' provider-offer-panel-new' : ''}`} aria-label="Provider counteroffer">
                    <div className="provider-offer-topline">
                      <strong>Provider counteroffer</strong>
                      {hasNewProviderOffer ? <span className="new-offer-badge">New provider counteroffer</span> : null}
                    </div>
                    <strong className="provider-offer-amount">{formatMoney(dispute.negotiation.providerOffer)}</strong>
                    {providerSubmission?.submittedAt
                      ? <p className="provider-offer-submission">Submitted by provider · {formatDateTime(providerSubmission.submittedAt)}</p>
                      : <p className="provider-offer-submission">Latest provider-submitted amount</p>}
                    {hasNewProviderOffer
                      ? <button type="button" className="small-button" onClick={() => markProviderOfferReviewed(dispute)}>Mark reviewed</button>
                      : null}
                  </section>
                )
              })()}
              <div className="case-header">
                <div>
                  <strong>{dispute.id}</strong>
                  <p>{dispute.provider}</p>
                </div>
                <span className={getStatusTone(dispute.status)}>{dispute.status}</span>
              </div>
              <CaseWorkspaceSummary dispute={dispute} />
              <p><strong>Current negotiation status:</strong> {dispute.negotiation.status}</p>
              <div className="offer-grid">
                <p>Initial offer: {formatMoney(dispute.negotiation.initialOffer)}</p>
                <p>Payer offer: {formatMoney(dispute.negotiation.payerOffer)}</p>
                <p>Starts: {dispute.negotiation.startDate || 'Not started'}</p>
                <p>Ends: {dispute.negotiation.endDate || 'Not set'}</p>
                <p>Deadline: {dispute.negotiation.deadline || dispute.deadline}</p>
                <p>Days remaining: {getDaysRemaining(dispute.negotiation.deadline || dispute.deadline) === null ? 'Not set' : getDaysRemaining(dispute.negotiation.deadline || dispute.deadline) < 0 ? `${Math.abs(getDaysRemaining(dispute.negotiation.deadline || dispute.deadline))} days overdue` : `${getDaysRemaining(dispute.negotiation.deadline || dispute.deadline)} days`}</p>
              </div>
              {getDaysRemaining(dispute.negotiation.deadline || dispute.deadline) !== null && getDaysRemaining(dispute.negotiation.deadline || dispute.deadline) <= 3 ? <p className="intake-warning" role="status">Negotiation deadline warning: {getDaysRemaining(dispute.negotiation.deadline || dispute.deadline) < 0 ? 'deadline has passed.' : 'deadline is within 3 days.'}</p> : null}
              <label>
                New payer offer
                <input
                  type="number"
                  min="0"
                  step="0.01"
                  value={offerValues[dispute.id] ?? ''}
                  onChange={(event) => setOfferValues((current) => ({ ...current, [dispute.id]: event.target.value }))}
                />
              </label>
              <div className="inline-actions">
                <button type="button" className="primary-button" onClick={() => submitPayerOffer(dispute.id)}>Submit payer offer</button>
                <button type="button" className="secondary-button" disabled={!(Number(dispute.negotiation.providerOffer) > 0)} onClick={async () => {
                  if (!window.confirm(`Accept the provider offer of ${formatMoney(dispute.negotiation.providerOffer)} for ${dispute.id} and move the case to payment & closure?`)) return
                  const updated = await acceptOffer(dispute)
                  updateDispute(dispute.id, () => updated, 'Offer accepted. Settlement payment is pending.')
                  navigate(`/idr?case=${encodeURIComponent(dispute.id)}`)
                }}>Accept offer</button>
                <button type="button" className="secondary-button" disabled={!(Number(dispute.negotiation.providerOffer) > 0)} onClick={async () => { const updated = await rejectOffer(dispute); updateDispute(dispute.id, () => updated, 'Offer rejected.') }}>Reject provider offer</button>
                <button type="button" className="secondary-button" disabled={!(Number(dispute.negotiation.providerOffer) > 0) || !(Number(dispute.negotiation.payerOffer) > 0)} onClick={() => handleUnsuccessful(dispute)}>No agreement · Continue to IDR</button>
              </div>
              <div className="offer-history">
                <h4>Offer history</h4>
                {[...(dispute.negotiation.counterOffers ?? [])]
                  .sort((left, right) => String(left.submittedAt ?? left.date).localeCompare(String(right.submittedAt ?? right.date)))
                  .map((offer, index) => <p key={offer.id ?? `${offer.submittedAt ?? offer.date}-${offer.by}-${index}`}>{offer.submittedAt ? formatDateTime(offer.submittedAt) : `${offer.date} · time unavailable`} · {offer.by}: {formatMoney(offer.amount)}{offer.status ? ` · ${offer.status}` : ''}</p>)}
              </div>
              <details className="mock-provider-event">
                <summary>Demo: simulate a provider-side counteroffer</summary>
                <p>This emits a preset mock provider event; no provider amount can be edited in the payer workspace.</p>
                <button type="button" className="secondary-button" onClick={() => simulateProviderSubmission(dispute)}>Simulate provider submission</button>
              </details>
              <label>Negotiation note<textarea rows="2" value={notes[dispute.id] ?? ''} onChange={(event) => setNotes((current) => ({ ...current, [dispute.id]: event.target.value }))} /></label>
              <button type="button" className="small-button" onClick={() => addNegotiationNote(dispute)}>Add note</button>
              {dispute.negotiation.notes.map((note, index) => <p key={`${note}-${index}`} className="helper-text">{note}</p>)}
            </article>
          ))}
          {cases.length === 0 ? <p className="empty-message">No disputes are currently in open negotiation{selectedCase ? ` for ${selectedCase}` : ''}.</p> : null}
        </div>
      </section>
    </div>
  )
}

function IdrPage({ disputes, updateDispute }) {
  const [searchParams] = useSearchParams()
  const selectedCase = searchParams.get('case')
  const cases = disputes.filter((item) => ['IDR Management', 'Payment & Closure'].includes(item.currentStage) && item.status !== 'Resolved' && (!selectedCase || item.id === selectedCase))
  const [determinationForms, setDeterminationForms] = useState({})

  const updateDeterminationField = (disputeId, field, value) => {
    setDeterminationForms((current) => ({ ...current, [disputeId]: { ...current[disputeId], [field]: value } }))
  }

  const handlePreparation = async (disputeId) => {
    const dispute = disputes.find((item) => item.id === disputeId)
    try {
      const updated = await prepareIdrSubmission(dispute)
      updateDispute(disputeId, () => updated, 'IDR submission prepared.')
    } catch (error) {
      window.alert(error.message)
    }
  }

  const handleSubmit = async (disputeId) => {
    const dispute = disputes.find((item) => item.id === disputeId)
    if (dispute.idr.submissionStatus !== 'Ready') {
      window.alert('Complete the submission checklist and prepare the IDR packet before submitting.')
      return
    }
    if (!window.confirm(`Simulate submission for ${dispute.id}? No external IDR service will be contacted.`)) return
    try {
      const updated = await submitIdr(dispute)
      updateDispute(disputeId, () => updated, 'IDR submission sent.')
    } catch (error) {
      window.alert(error instanceof Error ? error.message : 'Unable to submit the mock IDR packet.')
    }
  }

  const handleDetermination = (disputeId) => {
    const dispute = disputes.find((item) => item.id === disputeId)
    recordIdrDetermination(dispute, determinationForms[disputeId] ?? {})
      .then((updated) => updateDispute(disputeId, () => updated, 'IDR determination recorded.'))
      .catch((error) => window.alert(error instanceof Error ? error.message : 'Unable to record the determination.'))
  }

  const toggleChecklistItem = (dispute, label) => {
    updateDispute(dispute.id, (item) => ({
      ...item,
      idr: {
        ...item.idr,
        submissionStatus: item.idr.submissionStatus === 'Ready' ? 'Pending' : item.idr.submissionStatus,
        checklist: (item.idr.checklist ?? []).map((check) => check.label === label ? { ...check, done: !check.done } : check),
      },
    }))
  }

  const markPayment = (dispute) => {
    try {
      const updated = recordPayment(dispute)
      updateDispute(dispute.id, () => updated, 'Payment recorded. Complete the closure checklist separately.')
    } catch (error) {
      window.alert(error instanceof Error ? error.message : 'Unable to record payment.')
    }
  }

  const handleClose = (dispute) => {
    const outcome = dispute.negotiation?.status === 'Agreement reached'
      ? `Negotiated settlement ${formatMoney(dispute.settlementAmount)}`
      : `IDR determination ${formatMoney(dispute.idr.finalAmount)}`
    if (!window.confirm(`Close ${dispute.id}?\n\n${outcome}\nPayment: Paid\nOwner: ${dispute.assignedUser}\n\nThis explicit action marks the dispute Resolved.`)) return
    try {
      const updated = closeDispute(dispute)
      updateDispute(dispute.id, () => updated, 'Dispute closed after closure validation.')
    } catch (error) {
      window.alert(error instanceof Error ? error.message : 'Unable to close this dispute.')
    }
  }

  return (
    <div className="page-content">
      <section className="panel">
        <div className="panel-header">
          <h2>IDR management</h2>
        </div>
        <p className="synthetic-note">All IDR entities, events, determinations, and payment values are synthetic. No external IDR portal is contacted.</p>
        <div className="case-list">
          {cases.map((dispute) => (
            <article key={dispute.id} className="case-card">
              <div className="case-header">
                <div>
                  <strong>{dispute.id}</strong>
                  <p>{dispute.provider}</p>
                </div>
                <span className={getStatusTone(dispute.status)}>{dispute.status}</span>
              </div>
              <CaseWorkspaceSummary dispute={dispute} />
              <p><strong>IDR status:</strong> {getIdrStatusLabel(dispute)}</p>
              <p><strong>Selected entity:</strong> {dispute.idr.selectedEntity}</p>
              <p><strong>Initiation deadline:</strong> {dispute.idr.initiationDeadline || 'Not set'}</p>
              <p><strong>Submission:</strong> {dispute.idr.submissionStatus}</p>
              <p><strong>Determination:</strong> {dispute.idr.determination} {dispute.idr.determination === 'Determination recorded' ? `· ${formatMoney(dispute.idr.finalAmount)}` : ''}</p>
              {dispute.idr.determinationDate ? <p><strong>Determination date:</strong> {formatDateTime(dispute.idr.determinationDate)}</p> : null}
              {dispute.idr.determinationDetails ? <p><strong>Decision details:</strong> {dispute.idr.determinationDetails}</p> : null}
              {dispute.idr.determinationDocument ? <p><strong>Supporting document:</strong> {dispute.idr.determinationDocument}</p> : null}
              {dispute.idr.paymentDueDate ? <p><strong>Payment due date:</strong> {dispute.idr.paymentDueDate}</p> : null}
              <p><strong>Payment:</strong> {dispute.idr.paymentStatus}</p>
              {dispute.idr.submissionStatus !== 'Submitted' && dispute.currentStage === 'IDR Management' ? (
                <section className="readiness-panel">
                  <h4>{getIdrReadiness(dispute).ready ? 'Ready to submit' : 'Submission incomplete'}</h4>
                  {getIdrReadiness(dispute).ready
                    ? <p>Required claim, eligibility, negotiation, offer, checklist, and document information is present.</p>
                    : <ul>{getIdrReadiness(dispute).missing.map((item) => <li key={item.label}><Link to={item.path}>{item.label}</Link></li>)}</ul>}
                </section>
              ) : null}
              <ul id="idr-checklist" className="checklist">
                {(dispute.idr.checklist ?? []).map((item) => <li key={item.label}><label className="checklist-item"><input type="checkbox" checked={item.done} disabled={dispute.idr.submissionStatus === 'Submitted'} onChange={() => toggleChecklistItem(dispute, item.label)} /> {item.label}</label></li>)}
              </ul>
              <h4>Required supporting documents</h4>
              <ul>{(dispute.idr.requiredDocuments ?? []).map((document) => <li key={document}>{document}</li>)}</ul>
              <p><Link to={`/disputes/${dispute.id}?section=documents`}>Review case documents</Link></p>
              {(dispute.idr.submissionHistory ?? []).map((entry, index) => <p key={`${entry.date}-${index}`} className="helper-text">{entry.date} · {entry.event}</p>)}
              <div className="inline-actions">
                <button type="button" className="primary-button" onClick={() => handlePreparation(dispute.id)} disabled={['Ready', 'Submitted'].includes(dispute.idr.submissionStatus) || !getIdrReadiness(dispute).ready}>Prepare IDR</button>
                <button type="button" className="secondary-button" onClick={() => handleSubmit(dispute.id)} disabled={dispute.idr.submissionStatus !== 'Ready'}>Submit mock packet</button>
              </div>
              {dispute.idr.submissionStatus === 'Submitted' && dispute.idr.determination !== 'Determination recorded' ? (
                <div className="determination-form">
                  <h4>Record determination</h4>
                  <label>Determined amount<input type="number" min="0" step="0.01" value={determinationForms[dispute.id]?.amount ?? ''} onChange={(event) => updateDeterminationField(dispute.id, 'amount', event.target.value)} /></label>
                  <label>Decision details<textarea rows="2" value={determinationForms[dispute.id]?.details ?? ''} onChange={(event) => updateDeterminationField(dispute.id, 'details', event.target.value)} /></label>
                  <label>Supporting document name<input value={determinationForms[dispute.id]?.documentName ?? ''} onChange={(event) => updateDeterminationField(dispute.id, 'documentName', event.target.value)} placeholder="mock-idr-determination.pdf" /></label>
                  <label>Payment due date<input type="date" value={determinationForms[dispute.id]?.paymentDueDate ?? ''} onChange={(event) => updateDeterminationField(dispute.id, 'paymentDueDate', event.target.value)} /></label>
                  <button type="button" className="primary-button" onClick={() => handleDetermination(dispute.id)}>Record determination</button>
                </div>
              ) : null}
              {dispute.currentStage === 'Payment & Closure' ? (
                <section className="closure-panel">
                  <h4>Payment & closure</h4>
                  <ul className="closure-checklist">
                    <li>{dispute.negotiation.status === 'Agreement reached' || dispute.idr.determination === 'Determination recorded' ? '✓' : '○'} Documented settlement or IDR determination</li>
                    <li>{dispute.idr.paymentStatus === 'Paid' ? '✓' : '○'} Payment recorded</li>
                    <li>{dispute.negotiation.status === 'Agreement reached' ? (dispute.settlementDocument ? '✓' : '○') : (dispute.idr.determinationDocument ? '✓' : '○')} Supporting settlement/determination document</li>
                  </ul>
                  <p><strong>Confirmation summary:</strong> {dispute.negotiation.status === 'Agreement reached' ? `Settlement ${formatMoney(dispute.settlementAmount)}` : `Determination ${formatMoney(dispute.idr.finalAmount)}`} · Payment {dispute.idr.paymentStatus} · Owner {dispute.assignedUser}</p>
                  <div className="inline-actions">
                    <button type="button" className="secondary-button" onClick={() => markPayment(dispute)} disabled={dispute.idr.paymentStatus === 'Paid'}>Record payment</button>
                    <button type="button" className="primary-button" onClick={() => handleClose(dispute)} disabled={dispute.idr.paymentStatus !== 'Paid' || !(dispute.settlementDocument || dispute.idr.determinationDocument)}>Confirm and close dispute</button>
                  </div>
                </section>
              ) : null}
              <h4>Activity history</h4>
              {(dispute.auditHistory ?? []).slice(0, 5).map((entry, index) => <p key={`${entry.timestamp ?? entry.date}-${index}`}>{entry.timestamp ? formatDateTime(entry.timestamp) : entry.date} · {entry.action} · {entry.user}</p>)}
            </article>
          ))}
          {cases.length === 0 ? <p className="empty-message">No disputes are currently in IDR management or payment &amp; closure{selectedCase ? ` for ${selectedCase}` : ''}.</p> : null}
        </div>
      </section>
    </div>
  )
}

export function CrmWorkspacePage({ disputes, tasks, setTasks, setDisputes }) {
  const [crmParams] = useSearchParams()
  const requestedCase = crmParams.get('case')
  const defaultCase = disputes.some((item) => item.id === requestedCase) ? requestedCase : (disputes[0]?.id ?? '')
  const [taskTitle, setTaskTitle] = useState('')
  const [assignee, setAssignee] = useState('Brendan Pierce')
  const [dueDate, setDueDate] = useState('')
  const [caseId, setCaseId] = useState(defaultCase)
  const [communicationCase, setCommunicationCase] = useState(defaultCase)
  const [communicationSubject, setCommunicationSubject] = useState('')
  const [communicationSummary, setCommunicationSummary] = useState('')
  const [internalNote, setInternalNote] = useState('')

  const updateCaseTask = (task, changes, action) => {
    setTasks((current) => current.map((item) => item.id === task.id ? { ...item, ...changes } : item))
    if (!task.caseId) return
    setDisputes((current) => current.map((item) => item.id === task.caseId ? {
      ...item,
      tasks: (item.tasks ?? []).map((caseTask) => caseTask.id === task.id ? { ...caseTask, ...changes } : caseTask),
      auditHistory: [createAuditEntry(action), ...(item.auditHistory ?? [])],
    } : item))
  }

  const handleSubmit = () => {
    if (!taskTitle.trim()) {
      window.alert('Task title is required.')
      return
    }

    const newTask = {
      id: `T-${crypto.randomUUID()}`,
      title: taskTitle,
      caseId,
      status: 'Open',
      assignee,
      dueDate: dueDate || new Date().toISOString().slice(0, 10),
    }
    setTasks((current) => [newTask, ...current])
    setDisputes((current) => current.map((item) => item.id === caseId ? {
      ...item,
      tasks: [...(item.tasks ?? []), newTask],
      auditHistory: [createAuditEntry(`CRM task created: ${taskTitle.trim()}`), ...(item.auditHistory ?? [])],
    } : item))
    setTaskTitle('')
    setAssignee('Brendan Pierce')
  }

  const addCommunication = () => {
    if (!communicationSubject.trim() || !communicationSummary.trim()) {
      window.alert('Enter both a subject and communication summary.')
      return
    }
    const newEntry = {
      from: 'Payer Operations',
      subject: communicationSubject.trim(),
      summary: communicationSummary.trim(),
      date: new Date().toISOString().slice(0, 10),
    }
    setDisputes((current) => current.map((item) => item.id === communicationCase ? {
      ...item,
      communications: [newEntry, ...(item.communications ?? [])],
      auditHistory: [createAuditEntry(`Communication logged: ${newEntry.subject}`), ...(item.auditHistory ?? [])],
    } : item))
    setCommunicationSubject('')
    setCommunicationSummary('')
  }

  const addInternalNote = () => {
    const note = internalNote.trim()
    if (!note) {
      window.alert('Enter an internal note first.')
      return
    }
    setDisputes((current) => current.map((item) => item.id === caseId ? {
      ...item,
      auditHistory: [createAuditEntry(`Internal note: ${note}`), ...(item.auditHistory ?? [])],
    } : item))
    setInternalNote('')
  }

  const communicationFeed = disputes.flatMap((dispute) => dispute.communications.map((item) => ({ ...item, caseId: dispute.id })))
  const activityFeed = disputes.flatMap((dispute) => (dispute.auditHistory ?? []).map((entry, index) => ({ ...entry, caseId: dispute.id, key: `${dispute.id}-${entry.timestamp ?? entry.date}-${index}` })))
    .sort((a, b) => new Date(b.timestamp ?? b.date) - new Date(a.timestamp ?? a.date))
  const openTaskCount = tasks.filter((task) => !['Completed', 'Closed'].includes(task.status)).length
  const completedTaskCount = tasks.filter((task) => task.status === 'Completed').length

  return (
    <div className="page-content">
      <section className="panel">
        <div className="panel-header">
          <h2>CRM workspace</h2>
          <span>{openTaskCount} open · {completedTaskCount} completed tasks</span>
        </div>
        <div className="field-grid">
          <label>
            Task title
            <input type="text" value={taskTitle} onChange={(event) => setTaskTitle(event.target.value)} />
          </label>
          <label>
            Assigned to
            <select value={assignee} onChange={(event) => setAssignee(event.target.value)}>
              {['Brendan Pierce', 'R. Patel', 'K. White', 'M. Cruz', 'J. Nguyen'].map((user) => (
                <option key={user} value={user}>{user}</option>
              ))}
            </select>
          </label>
          <label>
            Due date
            <input type="date" value={dueDate} onChange={(event) => setDueDate(event.target.value)} />
          </label>
          <label>
            Dispute case
            <select value={caseId} onChange={(event) => setCaseId(event.target.value)}>
              {disputes.map((dispute) => <option key={dispute.id} value={dispute.id}>{dispute.id} · {dispute.provider}</option>)}
            </select>
          </label>
          <button type="button" className="primary-button" onClick={handleSubmit}>Create task</button>
        </div>
      </section>

      <section className="two-col-grid">
        <article className="panel">
          <div className="panel-header">
            <h2>Tasks</h2>
          </div>
          <ul className="stacked-list">
            {tasks.map((task) => (
              <li key={task.id}>
                <div><strong>{task.title}</strong><small>{task.caseId} · due {task.dueDate || 'not set'}</small></div>
                <div className="task-controls">
                  <select aria-label={`Assign ${task.title}`} value={task.assignee} onChange={(event) => {
                    const assigneeValue = event.target.value
                    updateCaseTask(task, { assignee: assigneeValue }, `CRM task assigned to ${assigneeValue}: ${task.title}`)
                  }}>
                    {['Brendan Pierce', 'R. Patel', 'K. White', 'M. Cruz', 'J. Nguyen', 'T. Ross'].map((name) => <option key={name}>{name}</option>)}
                  </select>
                  <input aria-label={`Due date for ${task.title}`} type="date" value={task.dueDate || ''} onChange={(event) => {
                    const taskDueDate = event.target.value
                    updateCaseTask(task, { dueDate: taskDueDate }, `CRM task due date updated: ${task.title}`)
                  }} />
                  <button type="button" className="small-button" onClick={() => {
                    const title = window.prompt('Edit task title:', task.title)?.trim()
                    if (!title) return
                    updateCaseTask(task, { title }, `CRM task renamed: ${title}`)
                  }}>Edit</button>
                  <button type="button" className="small-button" onClick={() => {
                    const status = task.status === 'Completed' ? 'Open' : 'Completed'
                    updateCaseTask(task, { status }, status === 'Completed' ? `CRM task completed: ${task.title}` : `CRM task reopened: ${task.title}`)
                  }}>{task.status === 'Completed' ? 'Reopen' : 'Complete'}</button>
                </div>
              </li>
            ))}
          </ul>
        </article>

        <article className="panel">
          <div className="panel-header">
            <h2>Communication log</h2>
          </div>
          <ul className="stacked-list">
            {communicationFeed.map((item) => (
              <li key={`${item.caseId}-${item.subject}`}>
                <div>
                  <strong>{item.caseId}</strong>
                  <small>{item.subject}</small>
                </div>
                <span>{item.date}</span>
              </li>
            ))}
          </ul>
        </article>
      </section>

      <section className="panel">
        <div className="panel-header"><h2>Internal notes</h2></div>
        <div className="field-grid">
          <label>Dispute case<select value={caseId} onChange={(event) => setCaseId(event.target.value)}>{disputes.map((dispute) => <option key={dispute.id} value={dispute.id}>{dispute.id} · {dispute.provider}</option>)}</select></label>
          <label>Note<textarea rows="2" value={internalNote} onChange={(event) => setInternalNote(event.target.value)} /></label>
          <button type="button" className="primary-button" onClick={addInternalNote}>Add internal note</button>
        </div>
      </section>

      <section className="panel">
        <div className="panel-header"><h2>Log communication</h2></div>
        <div className="field-grid">
          <label>Dispute case<select value={communicationCase} onChange={(event) => setCommunicationCase(event.target.value)}>{disputes.map((dispute) => <option key={dispute.id} value={dispute.id}>{dispute.id} · {dispute.provider}</option>)}</select></label>
          <label>Subject<input value={communicationSubject} onChange={(event) => setCommunicationSubject(event.target.value)} /></label>
          <label>Summary<textarea rows="2" value={communicationSummary} onChange={(event) => setCommunicationSummary(event.target.value)} /></label>
          <button type="button" className="primary-button" onClick={addCommunication}>Add communication</button>
        </div>
      </section>

      <section className="panel">
        <div className="panel-header"><h2>Activity history</h2></div>
        <ul className="stacked-list">
          {activityFeed.map((entry) => <li key={entry.key}><div><strong>{entry.caseId} · {entry.action}</strong><small>{entry.user}</small></div><span>{entry.date}</span></li>)}
        </ul>
      </section>
    </div>
  )
}

function DocumentsPage({ documents, setDocuments, disputes, setDisputes }) {
  const [documentParams] = useSearchParams()
  const requestedCase = documentParams.get('case')
  const initialCase = disputes.some((item) => item.id === requestedCase) ? requestedCase : (disputes[0]?.id ?? '')
  const [selectedFileName, setSelectedFileName] = useState('No file selected')
  const [selectedFile, setSelectedFile] = useState(null)
  const [caseId, setCaseId] = useState(initialCase)
  const [documentType, setDocumentType] = useState('Supporting document')
  const selectedDispute = disputes.find((item) => item.id === caseId)
  const documentTypes = [...new Set([
    'Claim', 'Eligibility', 'Negotiation', 'IDR', 'Supporting document', 'Determination', 'Settlement',
    ...(selectedDispute?.idr?.requiredDocuments ?? []),
  ])]

  const onFileChange = (event) => {
    const file = event.target.files?.[0]
    if (!file) {
      setSelectedFileName('No file selected')
      setSelectedFile(null)
      return
    }

    setSelectedFileName(file.name)
    setSelectedFile(file)
  }

  const addDocument = () => {
    if (!selectedFile) {
      window.alert('Select a local file before adding a document.')
      return
    }
    const timestamp = new Date().toISOString()
    const nextDoc = {
      name: selectedFile.name,
      type: documentType,
      caseId,
      uploadedDate: timestamp.slice(0, 10),
      uploadedBy: 'Brendan Pierce',
      status: 'Ready',
    }
    setDocuments((current) => [nextDoc, ...current])
    setDisputes((current) => current.map((item) => item.id === caseId ? {
      ...item,
      documents: [...(item.documents ?? []).filter((document) => document.name !== nextDoc.name), nextDoc],
      auditHistory: [createAuditEntry(`Supporting document added: ${nextDoc.name}`, 'Brendan Pierce', timestamp), ...(item.auditHistory ?? [])],
    } : item))
    setSelectedFile(null)
    setSelectedFileName('No file selected')
  }

  return (
    <div className="page-content">
      <section className="panel">
        <div className="panel-header">
          <h2>Document management</h2>
        </div>
        <p className="helper-text">Temporary local file selection only. Files are not sent to a server and remain in this browser session.</p>
        <div className="field-grid">
          <label>Dispute case<select value={caseId} onChange={(event) => { setCaseId(event.target.value); setDocumentType('Supporting document') }}>{disputes.map((dispute) => <option key={dispute.id} value={dispute.id}>{dispute.id} · {dispute.provider}</option>)}</select></label>
          <label>Document type<select value={documentTypes.includes(documentType) ? documentType : 'Supporting document'} onChange={(event) => setDocumentType(event.target.value)}>{documentTypes.map((type) => <option key={type}>{type}</option>)}</select></label>
          <label className="file-picker">
            <span>Select a local file</span>
            <input type="file" onChange={onFileChange} />
          </label>
          <button type="button" className="primary-button" onClick={addDocument}>Add document to case</button>
        </div>
        <p><strong>Selected file:</strong> {selectedFileName}</p>
        <table className="data-table">
          <thead>
            <tr>
              <th>Name</th>
              <th>Type</th>
              <th>Case ID</th>
              <th>Uploaded date</th>
              <th>Uploaded by</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {documents.map((doc) => (
              <tr key={`${doc.caseId}-${doc.name}`}>
                <td>{doc.name}</td>
                <td>{doc.type}</td>
                <td>{doc.caseId}</td>
                <td>{doc.uploadedDate}</td>
                <td>{doc.uploadedBy}</td>
                <td>{doc.status}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  )
}

function TasksPage({ tasks, setTasks, setDisputes }) {
  const toggleTask = (taskId) => {
    const task = tasks.find((item) => item.id === taskId)
    if (!task) return
    const status = task.status === 'Completed' ? 'Open' : 'Completed'
    setTasks((current) => current.map((item) => (item.id === taskId ? { ...item, status } : item)))
    if (!task.caseId) return
    setDisputes((current) => current.map((dispute) => dispute.id === task.caseId ? {
      ...dispute,
      tasks: (dispute.tasks ?? []).map((item) => item.id === taskId ? { ...item, status } : item),
      auditHistory: [createAuditEntry(status === 'Completed' ? `CRM task completed: ${task.title}` : `CRM task reopened: ${task.title}`), ...(dispute.auditHistory ?? [])],
    } : dispute))
  }

  return (
    <div className="page-content">
      <section className="panel">
        <div className="panel-header">
          <h2>Tasks</h2>
        </div>
        <ul className="stacked-list">
          {tasks.map((task) => (
            <li key={task.id}>
              <div>
                <strong>{task.title}</strong>
                <small>{task.caseId} • {task.assignee}</small>
              </div>
              <div className="task-controls">
                <span>{task.status}</span>
                <button type="button" className="small-button" onClick={() => toggleTask(task.id)}>Toggle</button>
              </div>
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}

function CommunicationsPage({ disputes }) {
  const allMessages = disputes.flatMap((dispute) => dispute.communications.map((item) => ({ ...item, caseId: dispute.id })))

  return (
    <div className="page-content">
      <section className="panel">
        <div className="panel-header">
          <h2>Communications</h2>
        </div>
        <ul className="stacked-list">
          {allMessages.map((message) => (
            <li key={`${message.caseId}-${message.subject}`}>
              <div>
                <strong>{message.caseId}</strong>
                <small>{message.subject}</small>
              </div>
              <p>{message.summary}</p>
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}

function ReportsPage({ disputes }) {
  const totalDisputed = disputes.reduce((sum, dispute) => sum + Number(getAmountInDispute(dispute) || 0), 0)
  const byStatus = ['Pending', 'In Progress', 'Needs information', 'Not eligible', 'Pending IDR', 'Awaiting Determination', 'Payment Pending', 'Ready to Close', 'Resolved'].map((status) => ({
    label: status,
    value: disputes.filter((dispute) => dispute.status === status).reduce((sum, dispute) => sum + Number(getAmountInDispute(dispute) || 0), 0),
  }))
  const byStage = [...DISPUTE_STAGES, 'CRM Follow-up'].map((stage) => ({
    label: stage,
    value: disputes.filter((dispute) => dispute.currentStage === stage).length,
  }))
  const negotiationOutcomes = [
    { label: 'Agreement reached', value: disputes.filter((item) => item.negotiation.status === 'Agreement reached').length },
    { label: 'No agreement', value: disputes.filter((item) => item.negotiation.status === 'No agreement reached').length },
    { label: 'Still negotiating', value: disputes.filter((item) => item.currentStage === 'Open Negotiation').length },
  ]
  const idrOutcomes = [
    { label: 'Determination recorded', value: disputes.filter((item) => item.idr.determination === 'Determination recorded').length },
    { label: 'Awaiting determination', value: disputes.filter((item) => item.currentStage === 'IDR Management' && item.idr.determination !== 'Determination recorded').length },
  ]
  const resolvedAuditSpans = disputes.filter((item) => item.status === 'Resolved' && item.auditHistory.length > 1).map((item) => {
    const auditDates = item.auditHistory.map((entry) => Date.parse(entry.date)).filter(Number.isFinite)
    if (auditDates.length < 2) return null
    return Math.max(0, Math.round((Math.max(...auditDates) - Math.min(...auditDates)) / 86400000))
  }).filter((days) => days !== null)
  const averageResolutionDays = resolvedAuditSpans.length
    ? (resolvedAuditSpans.reduce((sum, days) => sum + days, 0) / resolvedAuditSpans.length).toFixed(1)
    : 'N/A'

  return (
    <div className="page-content">
      <section className="report-grid">
        <article className="panel">
          <h3>Disputed amount by status</h3>
          <div className="chart-bars thin-bar">
            {byStatus.map((item) => (
              <div key={item.label} className="bar-row">
                <label>{item.label}</label>
                <div className="bar-track">
                  <div className="bar-fill teal" style={{ width: `${(item.value / Math.max(...byStatus.map((entry) => entry.value), 1)) * 100}%` }} />
                </div>
                <span>{formatMoney(item.value)}</span>
              </div>
            ))}
          </div>
        </article>

        <article className="panel">
          <h3>Disputes by stage</h3>
          <div className="chart-bars thin-bar">
            {byStage.map((item) => (
              <div key={item.label} className="bar-row">
                <label>{item.label}</label>
                <div className="bar-track">
                  <div className="bar-fill blue" style={{ width: `${(item.value / Math.max(...byStage.map((entry) => entry.value), 1)) * 100}%` }} />
                </div>
                <span>{item.value}</span>
              </div>
            ))}
          </div>
        </article>
      </section>

      <section className="metric-grid single-row">
        <article className="metric-card blue"><span>Total disputed</span><strong>{formatMoney(totalDisputed)}</strong></article>
        <article className="metric-card green"><span>Resolved</span><strong>{disputes.filter((dispute) => dispute.status === 'Resolved').length}</strong></article>
        <article className="metric-card orange"><span>Pending negotiation</span><strong>{disputes.filter((dispute) => dispute.currentStage === 'Open Negotiation').length}</strong></article>
        <article className="metric-card"><span>Avg. recorded resolution span</span><strong>{averageResolutionDays}{averageResolutionDays === 'N/A' ? '' : ' days'}</strong></article>
      </section>
      <section className="report-grid">
        <article className="panel">
          <h3>Negotiation outcomes</h3>
          <ul className="stacked-list">{negotiationOutcomes.map((item) => <li key={item.label}><strong>{item.label}</strong><span>{item.value}</span></li>)}</ul>
        </article>
        <article className="panel">
          <h3>IDR outcomes</h3>
          <ul className="stacked-list">{idrOutcomes.map((item) => <li key={item.label}><strong>{item.label}</strong><span>{item.value}</span></li>)}</ul>
        </article>
      </section>
    </div>
  )
}

function SettingsPage() {
  const [organizationName, setOrganizationName] = useState('BlueCross Payer Network')
  const [notifications, setNotifications] = useState(true)
  const [workflow, setWorkflow] = useState('Standard Payer Review')
  const [savedMessage, setSavedMessage] = useState('')

  const saveSettings = () => {
    setSavedMessage('Mock settings applied for this session.')
  }

  return (
    <div className="page-content">
      <section className="panel">
        <div className="panel-header">
          <h2>Settings</h2>
        </div>
        <div className="settings-grid">
          <label>
            Organization profile
            <input type="text" value={organizationName} onChange={(event) => setOrganizationName(event.target.value)} />
          </label>
          <label>
            Workflow configuration
            <select value={workflow} onChange={(event) => setWorkflow(event.target.value)}>
              <option>Standard Payer Review</option>
              <option>Fast Track Escalation</option>
              <option>High-Risk Review</option>
            </select>
          </label>
          <label className="toggle-row">
            <span>Notification preferences</span>
            <input type="checkbox" checked={notifications} onChange={() => setNotifications((value) => !value)} />
          </label>
          <button type="button" className="primary-button" onClick={saveSettings}>Save settings</button>
        </div>
        {savedMessage ? <p className="helper-text" role="status">{savedMessage}</p> : null}
      </section>
      <section className="panel">
        <div className="panel-header"><h2>Users and roles</h2></div>
        <div className="table-wrap">
          <table className="data-table">
            <thead><tr><th>User</th><th>Role</th><th>Workspace</th></tr></thead>
            <tbody>
              <tr><td>Brendan Pierce</td><td>Payer Operations Lead</td><td>Active demo user</td></tr>
              <tr><td>R. Patel</td><td>Pre-IDR Reviewer</td><td>Mock user</td></tr>
              <tr><td>K. White</td><td>Negotiation Specialist</td><td>Mock user</td></tr>
              <tr><td>M. Cruz</td><td>IDR Coordinator</td><td>Mock user</td></tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>
  )
}

function NotFoundPage() {
  return (
    <section className="panel empty-state">
      <h2>Page not found</h2>
      <p>The requested payer workspace page is not available.</p>
      <Link to="/" className="primary-button">Return to dashboard</Link>
    </section>
  )
}

export default App
