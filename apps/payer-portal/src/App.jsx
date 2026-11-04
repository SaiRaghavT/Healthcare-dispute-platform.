import { BrowserRouter, Link, NavLink, Route, Routes, useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useEffect, useMemo, useState } from 'react'
import './App.css'
import { navItems } from './config/navigation'
import { exportDisputesCsv, getDisputes, resetDisputes, saveDisputes } from './services/disputeService'
import { getTasks, resetTasks, saveTasks } from './services/taskService'
import { acceptOffer, rejectOffer, submitOffer } from './services/negotiationService'
import { markProviderCounterofferReviewed, simulateMockProviderCounteroffer } from './services/providerNegotiationService'
import { prepareIdrSubmission, recordIdrDetermination, submitIdr } from './services/idrService'
import { getDocuments, resetDocuments } from './services/documentService'

const currency = new Intl.NumberFormat('en-US', {
  style: 'currency',
  currency: 'USD',
})

function formatMoney(value) {
  return currency.format(Number(value || 0))
}

function formatDateTime(value) {
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? 'Time not recorded'
    : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short' }).format(date)
}

function isUpcomingDeadline(dateValue) {
  if (!dateValue) return false
  const today = new Date().toISOString().slice(0, 10)
  const cutoff = new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString().slice(0, 10)
  return dateValue >= today && dateValue <= cutoff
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
    Resolved: 'status status-success',
    'Awaiting Determination': 'status status-warn',
    'Pending IDR': 'status status-pending',
    Closed: 'status status-neutral',
    'Not started': 'status status-neutral',
    'Agreement reached': 'status status-success',
    'Negotiation active': 'status status-progress',
    'Awaiting counteroffer': 'status status-warn',
  }
  return map[status] || 'status status-neutral'
}

function App() {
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
              <Route path="/pre-idr" element={<PreIdrPage disputes={disputes} updateDispute={updateDispute} />} />
              <Route path="/negotiation" element={<NegotiationPage disputes={disputes} updateDispute={updateDispute} />} />
              <Route path="/idr" element={<IdrPage disputes={disputes} updateDispute={updateDispute} />} />
              <Route path="/crm" element={<CrmWorkspacePage disputes={disputes} tasks={tasks} setTasks={setTasks} setDisputes={setDisputes} />} />
              <Route path="/documents" element={<DocumentsPage documents={documents} setDocuments={setDocuments} />} />
              <Route path="/tasks" element={<TasksPage tasks={tasks} setTasks={setTasks} />} />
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
    { label: 'New disputes', value: disputes.filter((item) => item.status === 'Pending').length, tone: 'green' },
    { label: 'Pending Pre-IDR review', value: disputes.filter((item) => item.currentStage === 'Pre-IDR Review').length, tone: 'orange' },
    { label: 'Active negotiations', value: disputes.filter((item) => item.currentStage === 'Open Negotiation').length, tone: 'purple' },
    { label: 'Pending IDR cases', value: disputes.filter((item) => item.currentStage === 'IDR Management').length, tone: 'red' },
    { label: 'Resolved disputes', value: disputes.filter((item) => item.status === 'Resolved').length, tone: 'teal' },
    { label: 'Upcoming deadlines', value: disputes.filter((item) => item.status !== 'Resolved' && isUpcomingDeadline(item.deadline)).length, tone: 'slate' },
  ]

  const statusCounts = ['Pending', 'In Progress', 'Needs More Info', 'Pending IDR', 'Resolved', 'Awaiting Determination', 'Closed'].map((status) => ({
    label: status,
    value: disputes.filter((item) => item.status === status).length,
  }))

  const recentActivity = disputes
    .flatMap((dispute) => dispute.auditHistory.map((entry) => ({ ...entry, caseId: dispute.id })))
    .sort((a, b) => new Date(b.date) - new Date(a.date))
    .slice(0, 5)

  const upcomingDeadlines = disputes.filter((item) => item.status !== 'Resolved' && isUpcomingDeadline(item.deadline))
    .slice()
    .sort((a, b) => new Date(a.deadline) - new Date(b.deadline))
    .slice(0, 5)

  const maxValue = Math.max(...statusCounts.map((item) => item.value), 1)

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
            <h2>Dispute status</h2>
            <Link to="/reports" className="small-button">View reports</Link>
          </div>
          <div className="chart-bars">
            {statusCounts.map((item) => (
              <div key={item.label} className="bar-row">
                <label>{item.label}</label>
                <div className="bar-track">
                  <div className="bar-fill" style={{ width: `${(item.value / maxValue) * 100}%` }} />
                </div>
                <span>{item.value}</span>
              </div>
            ))}
          </div>
        </article>

        <article className="panel">
          <div className="panel-header">
            <h2>Recent activity</h2>
          </div>
          <ul className="activity-list">
            {recentActivity.map((entry, index) => (
              <li key={`${entry.caseId}-${index}`}>
                <span className="activity-dot" />
                <div>
                  <strong>{entry.caseId}</strong>
                  <p>{entry.action}</p>
                </div>
                <small>{entry.date}</small>
              </li>
            ))}
          </ul>
        </article>
      </section>

      <section className="three-col-grid">
        <article className="panel">
          <div className="panel-header">
            <h2>Upcoming deadlines</h2>
          </div>
          <ul className="stacked-list">
            {upcomingDeadlines.map((item) => (
              <li key={item.id}>
                <div>
                  <strong>{item.id}</strong>
                  <small>{item.provider}</small>
                </div>
                <span>{item.deadline}</span>
              </li>
            ))}
          </ul>
        </article>

        <article className="panel">
          <div className="panel-header">
            <h2>Pending tasks</h2>
          </div>
          <ul className="stacked-list">
            {tasks.slice(0, 5).map((task) => (
              <li key={task.id}>
                <div>
                  <strong>{task.title}</strong>
                  <small>{task.assignee}</small>
                </div>
                <span>{task.status}</span>
              </li>
            ))}
          </ul>
        </article>

        <article className="panel">
          <div className="panel-header">
            <h2>Quick actions</h2>
          </div>
          <div className="quick-actions">
            <Link className="primary-button" to="/disputes">
              Review queue
            </Link>
            <Link className="secondary-button" to="/pre-idr">
              Pre-IDR review
            </Link>
            <Link className="secondary-button" to="/negotiation">
              Open negotiation
            </Link>
          </div>
        </article>
      </section>
    </div>
  )
}

function DisputeQueuePage({ disputes, setDisputes }) {
  const [searchParams, setSearchParams] = useSearchParams()
  const search = searchParams.get('q') || ''
  const [statusFilter, setStatusFilter] = useState('All')
  const [stageFilter, setStageFilter] = useState('All')
  const [providerFilter, setProviderFilter] = useState('All')
  const [reasonFilter, setReasonFilter] = useState('All')
  const [serviceDateFrom, setServiceDateFrom] = useState('')
  const [serviceDateTo, setServiceDateTo] = useState('')
  const [sortKey, setSortKey] = useState('deadline')
  const [sortDirection, setSortDirection] = useState('asc')
  const [currentPage, setCurrentPage] = useState(1)

  const filteredDisputes = useMemo(() => {
    const term = search.trim().toLowerCase()
    let output = disputes.filter((dispute) => {
      const matchesSearch = !term || [dispute.id, dispute.claimId, dispute.provider, dispute.member, dispute.reason].join(' ').toLowerCase().includes(term)
      const matchesStatus = statusFilter === 'All' || dispute.status === statusFilter
      const matchesStage = stageFilter === 'All' || dispute.currentStage === stageFilter
      const matchesProvider = providerFilter === 'All' || dispute.provider === providerFilter
      const matchesReason = reasonFilter === 'All' || dispute.reason === reasonFilter
      const matchesDateFrom = !serviceDateFrom || dispute.serviceDate >= serviceDateFrom
      const matchesDateTo = !serviceDateTo || dispute.serviceDate <= serviceDateTo
      return matchesSearch && matchesStatus && matchesStage && matchesProvider && matchesReason && matchesDateFrom && matchesDateTo
    })

    output = [...output].sort((a, b) => {
      const left = a[sortKey] ?? ''
      const right = b[sortKey] ?? ''
      if (typeof left === 'number' && typeof right === 'number') {
        return sortDirection === 'asc' ? left - right : right - left
      }
      return sortDirection === 'asc'
        ? String(left).localeCompare(String(right))
        : String(right).localeCompare(String(left))
    })

    return output
  }, [disputes, search, statusFilter, stageFilter, providerFilter, reasonFilter, serviceDateFrom, serviceDateTo, sortKey, sortDirection])

  const pageCount = Math.max(1, Math.ceil(filteredDisputes.length / 5))
  const safePage = Math.min(currentPage, pageCount)
  const visibleRows = filteredDisputes.slice((safePage - 1) * 5, safePage * 5)

  const updateAssignment = (disputeId, assignee) => {
    setDisputes((current) => current.map((item) => (item.id === disputeId ? { ...item, assignedUser: assignee } : item)))
  }

  const clearFilters = () => {
    setSearchParams({})
    setStatusFilter('All')
    setStageFilter('All')
    setProviderFilter('All')
    setReasonFilter('All')
    setServiceDateFrom('')
    setServiceDateTo('')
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
              {['Pending', 'In Progress', 'Needs More Info', 'Pending IDR', 'Resolved', 'Awaiting Determination', 'Closed'].map((status) => (
                <option key={status} value={status}>{status}</option>
              ))}
            </select>
            <select value={stageFilter} onChange={(event) => { setStageFilter(event.target.value); setCurrentPage(1) }}>
              <option value="All">All stages</option>
              {['Pre-IDR Review', 'Open Negotiation', 'IDR Management', 'CRM Follow-up'].map((stage) => (
                <option key={stage} value={stage}>{stage}</option>
              ))}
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
                {['id', 'claimId', 'provider', 'member', 'serviceDate', 'amount', 'reason', 'currentStage', 'status', 'deadline', 'assignedUser'].map((key) => (
                  <th key={key}>
                    <button type="button" className="sort-button" onClick={() => sortColumn(key)}>{key === 'id' ? 'Case ID' : key === 'claimId' ? 'Claim ID' : key === 'provider' ? 'Provider' : key === 'member' ? 'Member' : key === 'serviceDate' ? 'Service date' : key === 'amount' ? 'Amount' : key === 'reason' ? 'Reason' : key === 'currentStage' ? 'Current stage' : key === 'status' ? 'Status' : key === 'deadline' ? 'Deadline' : 'Assigned user'}</button>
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
                  <td>{formatMoney(dispute.amount)}</td>
                  <td>{dispute.reason}</td>
                  <td>{dispute.currentStage}</td>
                  <td><span className={getStatusTone(dispute.status)}>{dispute.status}</span></td>
                  <td>{dispute.deadline}</td>
                  <td>
                    <select
                      value={dispute.assignedUser}
                      onChange={(event) => {
                        event.stopPropagation()
                        updateAssignment(dispute.id, event.target.value)
                      }}
                      onClick={(event) => event.stopPropagation()}
                    >
                      {['R. Patel', 'K. White', 'M. Cruz', 'J. Nguyen', 'T. Ross'].map((user) => (
                        <option key={user} value={user}>{user}</option>
                      ))}
                    </select>
                  </td>
                  <td>
                    <Link className="small-button" to={`/disputes/${dispute.id}`}>Open</Link>
                  </td>
                </tr>
              ))}
              {visibleRows.length === 0 ? <tr><td colSpan="12" className="empty-table-cell">No disputes match the current filters.</td></tr> : null}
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
  const dispute = disputes.find((item) => item.id === id)
  const [activeTab, setActiveTab] = useState('Overview')
  const [reviewNotes, setReviewNotes] = useState(dispute?.eligibility?.reviewNotes ?? '')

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
        auditHistory: [{ date: new Date().toISOString().slice(0, 10), action: `Internal note: ${note}`, user: 'Brendan Pierce' }, ...item.auditHistory],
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
    updateDispute(dispute.id, (item) => ({ ...item, tasks: [...item.tasks, { ...newTask, id: newTask.id }] }), 'Task created.')
  }

  const handleReturnForInfo = () => {
    const reason = window.prompt('Reason for requesting more information:')
    if (!reason?.trim()) return
    updateDispute(dispute.id, (item) => ({
      ...item,
      status: 'Needs More Info',
      currentStage: 'Pre-IDR Review',
      eligibility: { ...item.eligibility, status: 'Pending', decision: 'Needs more information', reviewNotes: reason.trim() },
      auditHistory: [{ date: new Date().toISOString().slice(0, 10), action: `More information requested: ${reason.trim()}`, user: 'Brendan Pierce' }, ...item.auditHistory],
    }), 'Case returned for additional information.')
  }

  const toggleEligibilityItem = (label) => {
    updateDispute(dispute.id, (item) => ({
      ...item,
      eligibility: {
        ...item.eligibility,
        checklist: item.eligibility.checklist.map((entry) => entry.label === label ? { ...entry, done: !entry.done } : entry),
      },
    }))
  }

  const recordEligibilityDecision = (eligible) => {
    const incomplete = dispute.eligibility.checklist.some((item) => !item.done)
    if (eligible && incomplete) {
      window.alert('Complete all eligibility checklist items before approving this case.')
      return
    }
    if (!eligible && !reviewNotes.trim()) {
      window.alert('Add a review reason before marking this case not eligible.')
      return
    }
    const { today, deadline: negotiationDeadline } = getDateRange(10)
    updateDispute(dispute.id, (item) => ({
      ...item,
      status: eligible ? 'In Progress' : 'Needs More Info',
      currentStage: eligible ? 'Open Negotiation' : 'Pre-IDR Review',
      eligibility: {
        ...item.eligibility,
        status: eligible ? 'Eligible' : 'Not eligible',
        decision: eligible ? 'Eligible' : 'Not eligible',
        reviewNotes: reviewNotes.trim(),
      },
      negotiation: eligible ? {
        ...item.negotiation,
        startDate: today,
        endDate: negotiationDeadline,
        deadline: negotiationDeadline,
        status: 'Negotiation active',
      } : item.negotiation,
      auditHistory: [{ date: new Date().toISOString().slice(0, 10), action: eligible ? 'Pre-IDR eligibility approved' : `Pre-IDR marked not eligible: ${reviewNotes.trim()}`, user: 'Brendan Pierce' }, ...item.auditHistory],
    }), eligible ? 'Eligible decision recorded. Case moved to negotiation.' : 'Not eligible decision recorded.')
    if (eligible) navigate('/negotiation')
  }

  const primaryAction = () => {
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

  const workflowSteps = [
    { label: 'Claim review', complete: Boolean(dispute.claimReviewComplete) },
    { label: 'Eligibility & QPA', complete: ['Eligible', 'Not eligible'].includes(dispute.eligibility.decision) },
    { label: 'Negotiation', complete: ['Agreement reached', 'No agreement reached'].includes(dispute.negotiation.status) },
    { label: 'IDR & payment', complete: dispute.idr.paymentStatus === 'Paid' || dispute.idr.status === 'Not required' },
    { label: 'Resolution', complete: dispute.status === 'Resolved' },
  ]
  const currentWorkflowStep = dispute.currentStage === 'Pre-IDR Review'
    ? (dispute.claimReviewComplete ? 1 : 0)
    : dispute.currentStage === 'Open Negotiation'
      ? 2
      : dispute.currentStage === 'IDR Management'
        ? 3
        : 4
  const primaryActionLabel = dispute.currentStage === 'Pre-IDR Review'
    ? (dispute.claimReviewComplete ? 'Continue eligibility review' : 'Start claim review')
    : dispute.currentStage === 'Open Negotiation'
      ? 'Continue negotiation'
      : dispute.currentStage === 'IDR Management'
        ? 'Continue IDR and payment'
        : dispute.status === 'Resolved'
          ? 'View CRM follow-up'
          : 'Continue IDR and payment'

  const renderTabContent = () => {
    switch (activeTab) {
      case 'Overview':
        return (
          <div className="detail-grid">
            <div className="detail-card">
              <h3>Case overview</h3>
              <p><strong>Case ID:</strong> {dispute.id}</p>
              <p><strong>Member:</strong> {dispute.member}</p>
              <p><strong>Provider:</strong> {dispute.provider}</p>
              <p><strong>Amount in dispute:</strong> {formatMoney(dispute.amount)}</p>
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
                <span>Billed <strong>{formatMoney(dispute.billedAmount)}</strong></span>
                <span>Allowed <strong>{formatMoney(dispute.allowedAmount)}</strong></span>
                <span>Paid <strong>{formatMoney(dispute.paidAmount)}</strong></span>
              </div>
            </div>
          </div>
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
              <p><strong>Diagnosis codes:</strong> {dispute.claim.diagnosisCodes.join(', ')}</p>
              <p><strong>Billed:</strong> {formatMoney(dispute.claim.billedAmount)}</p>
              <p><strong>Allowed:</strong> {formatMoney(dispute.claim.allowedAmount)}</p>
              <p><strong>Paid:</strong> {formatMoney(dispute.claim.paidAmount)}</p>
              <p><strong>Adjustments:</strong> {formatMoney(dispute.claim.adjustments)}</p>
            </div>
            <h4>Service lines</h4>
            <div className="table-wrap">
              <table className="data-table small-table"><thead><tr><th>ID</th><th>Description</th><th>Qty</th><th>Billed</th><th>Allowed</th><th>Paid</th></tr></thead><tbody>{dispute.serviceLines.map((line) => <tr key={line.id}><td>{line.id}</td><td>{line.description}</td><td>{line.quantity}</td><td>{formatMoney(line.billed)}</td><td>{formatMoney(line.allowed)}</td><td>{formatMoney(line.paid)}</td></tr>)}</tbody></table>
            </div>
            <button type="button" className="primary-button" disabled={dispute.claimReviewComplete} onClick={() => {
              updateDispute(dispute.id, (item) => ({ ...item, claimReviewComplete: true, auditHistory: [{ date: new Date().toISOString().slice(0, 10), action: 'Claim review completed', user: 'Brendan Pierce' }, ...item.auditHistory] }), 'Claim review marked complete.')
              setActiveTab('Eligibility & QPA')
            }}>{dispute.claimReviewComplete ? 'Claim review complete' : 'Mark claim review complete'}</button>
          </div>
        )
      case 'Eligibility & QPA':
        return (
          <div className="detail-card">
            <h3>Eligibility & QPA review</h3>
            <p className="synthetic-note">Illustrative synthetic values for demonstration only. Not a legal or regulatory determination.</p>
            <ul className="checklist">
              {dispute.eligibility.checklist.map((item) => (
                <li key={item.label}><label className="checklist-item"><input type="checkbox" checked={item.done} onChange={() => toggleEligibilityItem(item.label)} /> {item.label}</label></li>
              ))}
            </ul>
            <div className="detail-grid financial-grid">
              <p><strong>QPA amount:</strong> {formatMoney(dispute.eligibility.qpaAmount)}</p>
              <p><strong>Billed amount:</strong> {formatMoney(dispute.eligibility.billedAmount)}</p>
              <p><strong>Paid amount:</strong> {formatMoney(dispute.eligibility.paidAmount)}</p>
              <p><strong>Amount in dispute:</strong> {formatMoney(dispute.eligibility.amountInDispute)}</p>
            </div>
            <p><strong>Findings:</strong> {dispute.eligibility.reviewFindings}</p>
            <label>Review notes / reason<textarea value={reviewNotes} onChange={(event) => setReviewNotes(event.target.value)} rows="3" /></label>
            <div className="inline-actions decision-actions">
              <button type="button" className="primary-button" onClick={() => recordEligibilityDecision(true)}>Mark eligible</button>
              <button type="button" className="secondary-button" onClick={() => recordEligibilityDecision(false)}>Mark not eligible</button>
            </div>
          </div>
        )
      case 'Negotiation':
        return <div className="detail-card"><h3>Negotiation</h3><p><strong>Status:</strong> {dispute.negotiation.status}</p><p><strong>Initial offer:</strong> {formatMoney(dispute.negotiation.initialOffer)}</p><p><strong>Payer offer:</strong> {formatMoney(dispute.negotiation.payerOffer)}</p><p><strong>Provider offer:</strong> {formatMoney(dispute.negotiation.providerOffer)}</p><p><strong>Deadline:</strong> {dispute.negotiation.deadline || 'Not started'}</p><ul>{dispute.negotiation.notes.map((note, index) => <li key={`${note}-${index}`}>{note}</li>)}</ul><Link className="primary-button" to="/negotiation">Open negotiation workspace</Link></div>
      case 'IDR':
        return <div className="detail-card"><h3>IDR details</h3><p><strong>Status:</strong> {dispute.idr.status}</p><p><strong>Submission status:</strong> {dispute.idr.submissionStatus}</p><p><strong>Selected entity:</strong> {dispute.idr.selectedEntity}</p><p><strong>Determination:</strong> {dispute.idr.determination}</p></div>
      case 'Documents':
        return <div className="detail-card"><h3>Documents</h3><ul>{dispute.documents.map((document) => <li key={document.name}>{document.name} — {document.type}</li>)}</ul></div>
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
            <button type="button" className="secondary-button" onClick={handleReturnForInfo}>Return for info</button>
            <button type="button" className="primary-button" onClick={primaryAction}>{primaryActionLabel}</button>
          </div>
        </div>

        <ol className="workflow-steps" aria-label="Dispute workflow progress">
          {workflowSteps.map((step, index) => (
            <li key={step.label} className={`${step.complete ? 'complete' : ''} ${!step.complete && index === currentWorkflowStep ? 'current' : ''}`}>
              <span>{step.complete ? '✓' : index + 1}</span>{step.label}
            </li>
          ))}
        </ol>
        <div className="next-action-banner">
          <div>
            <p className="eyebrow">Next recommended step</p>
            <strong>{primaryActionLabel}</strong>
            <span>{dispute.currentStage === 'Pre-IDR Review' ? 'Review claim details, then finish the eligibility checklist and record a decision.' : dispute.currentStage === 'Open Negotiation' ? `Compare offers and record an agreement or move to IDR. Deadline: ${dispute.negotiation.deadline || dispute.deadline}.` : dispute.currentStage === 'IDR Management' ? 'Complete the submission, record a synthetic determination, then record payment to resolve the case.' : 'Review the case activity and close any remaining follow-up tasks.'}</span>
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

function PreIdrPage({ disputes, updateDispute }) {
  const navigate = useNavigate()
  const cases = disputes.filter((item) => item.currentStage === 'Pre-IDR Review' || item.status === 'Needs More Info')

  const handleDecision = (disputeId, eligible) => {
    const dispute = disputes.find((item) => item.id === disputeId)
    if (eligible && dispute.eligibility.checklist.some((item) => !item.done)) {
      window.alert('Complete the eligibility checklist in case details before marking this case eligible.')
      return
    }
    const reason = eligible ? '' : window.prompt('Reason this case is not eligible:')
    if (!eligible && !reason?.trim()) return
    const { today, deadline: negotiationDeadline } = getDateRange(10)
    updateDispute(disputeId, (item) => ({
      ...item,
      currentStage: eligible ? 'Open Negotiation' : 'Pre-IDR Review',
      status: eligible ? 'In Progress' : 'Needs More Info',
      eligibility: {
        ...item.eligibility,
        status: eligible ? 'Eligible' : 'Not eligible',
        decision: eligible ? 'Eligible' : 'Not eligible',
        reviewNotes: eligible ? item.eligibility.reviewNotes : reason.trim(),
      },
      negotiation: eligible ? {
        ...item.negotiation,
        startDate: today,
        endDate: negotiationDeadline,
        deadline: negotiationDeadline,
        status: 'Negotiation active',
      } : item.negotiation,
      auditHistory: [{ date: today, action: eligible ? 'Pre-IDR eligibility approved' : `Pre-IDR marked not eligible: ${reason.trim()}`, user: 'Brendan Pierce' }, ...item.auditHistory],
    }), eligible ? 'Case marked eligible and moved to negotiation.' : 'Case marked not eligible and returned for review.')
    if (eligible) navigate('/negotiation')
  }

  return (
    <div className="page-content">
      <section className="panel">
        <div className="panel-header">
          <h2>Pre-IDR review queue</h2>
        </div>
        <div className="case-list">
          {cases.map((dispute) => (
            <article key={dispute.id} className="case-card">
              <div>
                <strong>{dispute.id}</strong>
                <p>{dispute.provider}</p>
                <small>{dispute.claimId} · {dispute.deadline}</small>
              </div>
              <span className={getStatusTone(dispute.status)}>{dispute.status}</span>
              <p>{dispute.reason}</p>
              <p>{formatMoney(dispute.amount)}</p>
              <p>{dispute.eligibility.checklist.filter((item) => item.done).length} / {dispute.eligibility.checklist.length} checklist items complete</p>
              <div className="inline-actions">
                <Link className="secondary-button" to={`/disputes/${dispute.id}`}>Open case review</Link>
                <button type="button" className="primary-button" onClick={() => handleDecision(dispute.id, true)}>Approve eligibility</button>
                <button type="button" className="secondary-button" onClick={() => handleDecision(dispute.id, false)}>Not eligible</button>
              </div>
            </article>
          ))}
        </div>
      </section>
    </div>
  )
}

function NegotiationPage({ disputes, updateDispute }) {
  const navigate = useNavigate()
  const cases = disputes.filter((item) => item.currentStage === 'Open Negotiation')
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

    const result = await submitOffer(dispute, amount, 'payer')
    updateDispute(disputeId, () => result, 'Payer offer submitted.')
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
    if (!window.confirm(`End negotiation for ${dispute.id} without agreement and move it to IDR?`)) return
    const { deadline: initiationDeadline } = getDateRange(10)
    updateDispute(dispute.id, (item) => ({
      ...item,
      currentStage: 'IDR Management',
      status: 'Pending IDR',
      idr: { ...item.idr, status: 'In progress', initiationDeadline },
      negotiation: {
        ...item.negotiation,
        status: 'No agreement reached',
        notes: [...(item.negotiation.notes ?? []), 'Negotiation closed without agreement.'],
      },
      auditHistory: [{ date: new Date().toISOString().slice(0, 10), action: 'Negotiation unsuccessful; case moved to IDR', user: 'Brendan Pierce' }, ...item.auditHistory],
    }), 'Negotiation closed. Case moved to IDR.')
    navigate('/idr')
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
      auditHistory: [{ date: new Date().toISOString().slice(0, 10), action: `Negotiation note added: ${note}`, user: 'Brendan Pierce' }, ...item.auditHistory],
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
              <div className="offer-grid">
                <p>Initial offer: {formatMoney(dispute.negotiation.initialOffer)}</p>
                <p>Payer offer: {formatMoney(dispute.negotiation.payerOffer)}</p>
                <p>Starts: {dispute.negotiation.startDate || 'Not started'}</p>
                <p>Ends: {dispute.negotiation.endDate || 'Not set'}</p>
                <p>Deadline: {dispute.negotiation.deadline || dispute.deadline}</p>
              </div>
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
                <button type="button" className="secondary-button" onClick={async () => {
                  if (!window.confirm(`Accept the provider offer of ${formatMoney(dispute.negotiation.providerOffer)} for ${dispute.id} and resolve this dispute?`)) return
                  const updated = await acceptOffer(dispute)
                  updateDispute(dispute.id, () => updated, 'Offer accepted and settlement recorded.')
                  navigate('/crm')
                }}>Accept offer</button>
                <button type="button" className="secondary-button" onClick={async () => { const updated = await rejectOffer(dispute); updateDispute(dispute.id, () => updated, 'Offer rejected.') }}>Reject offer</button>
                <button type="button" className="secondary-button" onClick={() => handleUnsuccessful(dispute)}>No agreement · Continue to IDR</button>
              </div>
              <div className="offer-history">
                <h4>Offer history</h4>
                {[...(dispute.negotiation.counterOffers ?? [])]
                  .sort((left, right) => String(left.submittedAt ?? left.date).localeCompare(String(right.submittedAt ?? right.date)))
                  .map((offer, index) => <p key={offer.id ?? `${offer.submittedAt ?? offer.date}-${offer.by}-${index}`}>{offer.submittedAt ? formatDateTime(offer.submittedAt) : offer.date} · {offer.by}: {formatMoney(offer.amount)}</p>)}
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
          {cases.length === 0 ? <p className="empty-message">No disputes are currently in open negotiation.</p> : null}
        </div>
      </section>
    </div>
  )
}

function IdrPage({ disputes, updateDispute }) {
  const navigate = useNavigate()
  const cases = disputes.filter((item) => item.currentStage === 'IDR Management')
  const [determinationAmounts, setDeterminationAmounts] = useState({})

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
    const updated = await submitIdr(dispute)
    updateDispute(disputeId, () => updated, 'IDR submission sent.')
  }

  const handleDetermination = (disputeId, amount) => {
    const dispute = disputes.find((item) => item.id === disputeId)
    if (amount === undefined || amount === '') {
      window.alert('Enter a determination amount first.')
      return
    }
    const value = Number(amount)
    if (!Number.isFinite(value) || value < 0) {
      window.alert('Determination amount must be a valid non-negative number.')
      return
    }

    recordIdrDetermination(dispute, value)
      .then((updated) => updateDispute(disputeId, () => updated, 'IDR determination recorded.'))
      .catch((error) => window.alert(error.message))
  }

  const toggleChecklistItem = (dispute, label) => {
    updateDispute(dispute.id, (item) => ({
      ...item,
      idr: {
        ...item.idr,
        submissionStatus: item.idr.submissionStatus === 'Ready' ? 'Pending' : item.idr.submissionStatus,
        checklist: item.idr.checklist.map((check) => check.label === label ? { ...check, done: !check.done } : check),
      },
    }))
  }

  const markPayment = (dispute) => {
    if (dispute.idr.determination !== 'Determination recorded') {
      window.alert('Record a determination before updating payment.')
      return
    }
    if (dispute.idr.paymentStatus === 'Paid') return
    updateDispute(dispute.id, (item) => ({
      ...item,
      status: 'Resolved',
      currentStage: 'CRM Follow-up',
      idr: { ...item.idr, paymentStatus: 'Paid', status: 'Resolved' },
      auditHistory: [{ date: new Date().toISOString().slice(0, 10), action: 'Synthetic IDR payment recorded; dispute resolved', user: 'Brendan Pierce' }, ...item.auditHistory],
    }), 'Payment recorded and dispute resolved.')
    navigate('/crm')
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
              <p><strong>IDR status:</strong> {dispute.idr.status}</p>
              <p><strong>Selected entity:</strong> {dispute.idr.selectedEntity}</p>
              <p><strong>Initiation deadline:</strong> {dispute.idr.initiationDeadline || 'Not set'}</p>
              <p><strong>Submission:</strong> {dispute.idr.submissionStatus}</p>
              <p><strong>Determination:</strong> {dispute.idr.determination} {dispute.idr.finalAmount > 0 ? `· ${formatMoney(dispute.idr.finalAmount)}` : ''}</p>
              <p><strong>Payment:</strong> {dispute.idr.paymentStatus}</p>
              <ul className="checklist">
                {(dispute.idr.checklist ?? []).map((item) => <li key={item.label}><label className="checklist-item"><input type="checkbox" checked={item.done} disabled={dispute.idr.submissionStatus === 'Submitted'} onChange={() => toggleChecklistItem(dispute, item.label)} /> {item.label}</label></li>)}
              </ul>
              <h4>Required documents</h4>
              <ul>{(dispute.idr.requiredDocuments ?? []).map((document) => <li key={document}>{document}</li>)}</ul>
              {(dispute.idr.submissionHistory ?? []).map((entry, index) => <p key={`${entry.date}-${index}`} className="helper-text">{entry.date} · {entry.event}</p>)}
              <div className="inline-actions">
                <button type="button" className="primary-button" onClick={() => handlePreparation(dispute.id)} disabled={['Ready', 'Submitted'].includes(dispute.idr.submissionStatus)}>Prepare IDR</button>
                <button type="button" className="secondary-button" onClick={() => handleSubmit(dispute.id)} disabled={dispute.idr.submissionStatus !== 'Ready'}>Submit mock packet</button>
              </div>
              <label>Mock determination amount
                <input type="number" min="0" step="0.01" value={determinationAmounts[dispute.id] ?? ''} onChange={(event) => setDeterminationAmounts((current) => ({ ...current, [dispute.id]: event.target.value }))} />
              </label>
              <div className="inline-actions">
                <button type="button" className="secondary-button" onClick={() => handleDetermination(dispute.id, determinationAmounts[dispute.id])} disabled={dispute.idr.submissionStatus !== 'Submitted' || dispute.idr.determination === 'Determination recorded'}>Record determination</button>
                <button type="button" className="secondary-button" onClick={() => markPayment(dispute)} disabled={dispute.idr.determination !== 'Determination recorded' || dispute.idr.paymentStatus === 'Paid'}>Record payment and close</button>
              </div>
            </article>
          ))}
          {cases.length === 0 ? <p className="empty-message">No disputes are currently in IDR management.</p> : null}
        </div>
      </section>
    </div>
  )
}

function CrmWorkspacePage({ disputes, tasks, setTasks, setDisputes }) {
  const [taskTitle, setTaskTitle] = useState('')
  const [assignee, setAssignee] = useState('Brendan Pierce')
  const [dueDate, setDueDate] = useState('')
  const [caseId, setCaseId] = useState(disputes[0]?.id ?? '')
  const [communicationCase, setCommunicationCase] = useState(disputes[0]?.id ?? '')
  const [communicationSubject, setCommunicationSubject] = useState('')
  const [communicationSummary, setCommunicationSummary] = useState('')
  const [internalNote, setInternalNote] = useState('')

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
      tasks: [...item.tasks, newTask],
      auditHistory: [{ date: new Date().toISOString().slice(0, 10), action: `Task created: ${taskTitle.trim()}`, user: 'Brendan Pierce' }, ...item.auditHistory],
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
      communications: [newEntry, ...item.communications],
      auditHistory: [{ date: newEntry.date, action: `Communication logged: ${newEntry.subject}`, user: 'Brendan Pierce' }, ...item.auditHistory],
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
    const today = new Date().toISOString().slice(0, 10)
    setDisputes((current) => current.map((item) => item.id === caseId ? {
      ...item,
      auditHistory: [{ date: today, action: `Internal note: ${note}`, user: 'Brendan Pierce' }, ...item.auditHistory],
    } : item))
    setInternalNote('')
  }

  const communicationFeed = disputes.flatMap((dispute) => dispute.communications.map((item) => ({ ...item, caseId: dispute.id })))
  const activityFeed = disputes.flatMap((dispute) => dispute.auditHistory.map((entry, index) => ({ ...entry, caseId: dispute.id, key: `${dispute.id}-${entry.date}-${index}` })))
    .sort((a, b) => b.date.localeCompare(a.date))

  return (
    <div className="page-content">
      <section className="panel">
        <div className="panel-header">
          <h2>CRM workspace</h2>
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
                    setTasks((current) => current.map((item) => item.id === task.id ? { ...item, assignee: assigneeValue } : item))
                    setDisputes((current) => current.map((item) => item.id === task.caseId ? { ...item, tasks: item.tasks.map((caseTask) => caseTask.id === task.id ? { ...caseTask, assignee: assigneeValue } : caseTask) } : item))
                  }}>
                    {['Brendan Pierce', 'R. Patel', 'K. White', 'M. Cruz', 'J. Nguyen', 'T. Ross'].map((name) => <option key={name}>{name}</option>)}
                  </select>
                  <input aria-label={`Due date for ${task.title}`} type="date" value={task.dueDate || ''} onChange={(event) => {
                    const taskDueDate = event.target.value
                    setTasks((current) => current.map((item) => item.id === task.id ? { ...item, dueDate: taskDueDate } : item))
                    setDisputes((current) => current.map((item) => item.id === task.caseId ? { ...item, tasks: item.tasks.map((caseTask) => caseTask.id === task.id ? { ...caseTask, dueDate: taskDueDate } : caseTask) } : item))
                  }} />
                  <button type="button" className="small-button" onClick={() => {
                    const title = window.prompt('Edit task title:', task.title)?.trim()
                    if (!title) return
                    setTasks((current) => current.map((item) => item.id === task.id ? { ...item, title } : item))
                    setDisputes((current) => current.map((item) => item.id === task.caseId ? { ...item, tasks: item.tasks.map((caseTask) => caseTask.id === task.id ? { ...caseTask, title } : caseTask) } : item))
                  }}>Edit</button>
                  <button type="button" className="small-button" onClick={() => {
                    const status = task.status === 'Completed' ? 'Open' : 'Completed'
                    setTasks((current) => current.map((item) => item.id === task.id ? { ...item, status } : item))
                    setDisputes((current) => current.map((item) => item.id === task.caseId ? { ...item, tasks: item.tasks.map((caseTask) => caseTask.id === task.id ? { ...caseTask, status } : caseTask) } : item))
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

function DocumentsPage({ documents, setDocuments }) {
  const [selectedFileName, setSelectedFileName] = useState('No file selected')

  const onFileChange = (event) => {
    const file = event.target.files?.[0]
    if (!file) {
      setSelectedFileName('No file selected')
      return
    }

    setSelectedFileName(file.name)
    const nextDoc = {
      name: file.name,
      type: 'Local Upload',
      caseId: 'PD-2048',
      uploadedDate: new Date().toISOString().slice(0, 10),
      uploadedBy: 'Current user',
      status: 'Local session',
    }
    setDocuments((current) => [nextDoc, ...current])
  }

  return (
    <div className="page-content">
      <section className="panel">
        <div className="panel-header">
          <h2>Document management</h2>
        </div>
        <p className="helper-text">Temporary local file selection only. Files are not sent to a server and remain in this browser session.</p>
        <label className="file-picker">
          <span>Select a local file</span>
          <input type="file" onChange={onFileChange} />
        </label>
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

function TasksPage({ tasks, setTasks }) {
  const toggleTask = (taskId) => {
    setTasks((current) => current.map((task) => (task.id === taskId ? { ...task, status: task.status === 'Open' ? 'Completed' : 'Open' } : task)))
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
  const totalDisputed = disputes.reduce((sum, dispute) => sum + Number(dispute.amount || 0), 0)
  const byStatus = ['Pending', 'In Progress', 'Pending IDR', 'Resolved', 'Awaiting Determination', 'Needs More Info'].map((status) => ({
    label: status,
    value: disputes.filter((dispute) => dispute.status === status).reduce((sum, dispute) => sum + Number(dispute.amount || 0), 0),
  }))
  const byStage = ['Pre-IDR Review', 'Open Negotiation', 'IDR Management', 'CRM Follow-up'].map((stage) => ({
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
