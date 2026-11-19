import { useMemo, useState } from "react";
import { CalendarDays, ChevronLeft, ChevronRight, ClipboardCheck, Clock3, ListFilter, Search } from "lucide-react";
import { DEMO_DEADLINE_RECORDS, DEADLINE_DEMO_AS_OF, DEADLINE_DEMO_CURRENT_USER, DEMO_DEADLINE_TASKS, type DeadlineCenterDeadline, type DeadlineCenterTask, type TaskCategory, type TaskPriority, type TaskStatus } from "../../data/deadlineTaskDemo";
import { DemoDataBanner, OperationalPanel, OperationalPill, OperationalTimeline } from "../../components/common/OperationalUI";
import type { EvidenceNavigationContext } from "../../types/evidence";

const categories: TaskCategory[] = ["Claim Review", "Evidence Review", "Remittance Review", "Underpayment Review", "Eligibility Review", "Dispute Preparation", "Negotiation", "General Follow-up"];
const statuses: TaskStatus[] = ["Not Started", "In Progress", "Pending Review", "Completed", "Blocked"];
const priorities: TaskPriority[] = ["High", "Normal", "Low"];
const taskDate = (value: string) => new Date(`${value}T12:00:00`);
const dateKey = (date: Date) => `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
const dateLabel = (value: string, options: Intl.DateTimeFormatOptions = { month: "short", day: "numeric", year: "numeric" }) => taskDate(value).toLocaleDateString(undefined, options);
const toneForStatus = (status: TaskStatus) => status === "Completed" ? "green" : status === "Blocked" ? "rose" : status === "Pending Review" ? "amber" : "blue";

interface DeadlineCenterProps {
  onOpenDispute?: (disputeId: string) => void;
  onOpenReadiness?: (disputeId: string) => void;
  onOpenEvidence?: (context: EvidenceNavigationContext) => void;
  onOpenClaims?: () => void;
}

export function DeadlineCenterView({ onOpenDispute, onOpenReadiness, onOpenEvidence, onOpenClaims }: DeadlineCenterProps) {
  const [tasks, setTasks] = useState(DEMO_DEADLINE_TASKS);
  const [selectedTaskId, setSelectedTaskId] = useState(DEMO_DEADLINE_TASKS[0].id);
  const [search, setSearch] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("All categories");
  const [statusFilter, setStatusFilter] = useState("All statuses");
  const [priorityFilter, setPriorityFilter] = useState("All priorities");
  const [ownerFilter, setOwnerFilter] = useState("All owners");
  const [sortBy, setSortBy] = useState<"dueDate" | "priority" | "title" | "status">("dueDate");
  const [sortDirection, setSortDirection] = useState<"asc" | "desc">("asc");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(6);
  const [calendarMode, setCalendarMode] = useState<"Month" | "Week" | "Day">("Month");
  const [calendarMonth, setCalendarMonth] = useState(() => taskDate(DEADLINE_DEMO_AS_OF));
  const [selectedDate, setSelectedDate] = useState(DEADLINE_DEMO_AS_OF);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [acknowledged, setAcknowledged] = useState<Set<string>>(() => new Set());
  const [localActivity, setLocalActivity] = useState<Record<string, DeadlineCenterTask["activity"]>>({});

  const selectedTask = tasks.find((task) => task.id === selectedTaskId) ?? tasks[0];
  const owners = [...new Set(tasks.map((task) => task.owner))].sort();
  const filteredTasks = useMemo(() => tasks.filter((task) => {
    const query = `${task.id} ${task.title} ${task.description} ${task.disputeReference} ${task.claimReference ?? ""} ${task.category} ${task.owner}`.toLowerCase();
    return query.includes(search.trim().toLowerCase())
      && (categoryFilter === "All categories" || task.category === categoryFilter)
      && (statusFilter === "All statuses" || task.status === statusFilter)
      && (priorityFilter === "All priorities" || task.priority === priorityFilter)
      && (ownerFilter === "All owners" || task.owner === ownerFilter);
  }).sort((a, b) => {
    const compare = sortBy === "priority" ? priorities.indexOf(a.priority) - priorities.indexOf(b.priority) : sortBy === "status" ? statuses.indexOf(a.status) - statuses.indexOf(b.status) : sortBy === "title" ? a.title.localeCompare(b.title) : a.dueDate.localeCompare(b.dueDate);
    return (sortDirection === "asc" ? compare : -compare) || a.id.localeCompare(b.id);
  }), [tasks, search, categoryFilter, statusFilter, priorityFilter, ownerFilter, sortBy, sortDirection]);
  const pageCount = Math.max(1, Math.ceil(filteredTasks.length / pageSize));
  const visibleTasks = filteredTasks.slice((page - 1) * pageSize, page * pageSize);
  const openTasks = tasks.filter((task) => task.status !== "Completed");
  const overdueTasks = openTasks.filter((task) => task.dueDate < DEADLINE_DEMO_AS_OF);
  const upcoming = DEMO_DEADLINE_RECORDS.filter((deadline) => deadline.dueDate >= DEADLINE_DEMO_AS_OF).sort((a, b) => a.dueDate.localeCompare(b.dueDate));
  const currentUserTasks = openTasks.filter((task) => task.owner === DEADLINE_DEMO_CURRENT_USER);
  const calendarDays = useMemo(() => {
    if (calendarMode === "Day") return [taskDate(selectedDate)];
    if (calendarMode === "Week") {
      const selected = taskDate(selectedDate);
      const start = new Date(selected); start.setDate(start.getDate() - start.getDay());
      return Array.from({ length: 7 }, (_, index) => { const day = new Date(start); day.setDate(start.getDate() + index); return day; });
    }
    const first = new Date(calendarMonth.getFullYear(), calendarMonth.getMonth(), 1);
    const start = new Date(first); start.setDate(first.getDate() - first.getDay());
    return Array.from({ length: 42 }, (_, index) => { const day = new Date(start); day.setDate(start.getDate() + index); return day; });
  }, [calendarMode, calendarMonth, selectedDate]);
  const selectedAgendaTasks = tasks.filter((task) => task.dueDate === selectedDate);
  const selectedAgendaDeadlines = DEMO_DEADLINE_RECORDS.filter((deadline) => deadline.dueDate === selectedDate);

  function updateTaskStatus(task: DeadlineCenterTask, status: TaskStatus) {
    setTasks((previous) => previous.map((item) => item.id === task.id ? { ...item, status } : item));
    setLocalActivity((previous) => ({ ...previous, [task.id]: [{ id: `${task.id}-${Date.now()}`, date: "Just now · local demo", title: `Status changed to ${status}`, detail: "Temporary change in this browser view only.", actor: "Current user · demo", kind: "Task" }, ...(previous[task.id] ?? [])] }));
  }

  function shiftCalendar(direction: number) {
    if (calendarMode === "Day") { const day = taskDate(selectedDate); day.setDate(day.getDate() + direction); setSelectedDate(dateKey(day)); return; }
    if (calendarMode === "Week") { const day = taskDate(selectedDate); day.setDate(day.getDate() + direction * 7); setSelectedDate(dateKey(day)); return; }
    setCalendarMonth((month) => new Date(month.getFullYear(), month.getMonth() + direction, 1));
  }

  const periodTitle = calendarMode === "Month" ? calendarMonth.toLocaleDateString(undefined, { month: "long", year: "numeric" }) : calendarMode === "Day" ? dateLabel(selectedDate, { weekday: "long", month: "long", day: "numeric", year: "numeric" }) : (() => { const start = calendarDays[0]; const end = calendarDays[6]; return `${dateLabel(dateKey(start), { month: "short", day: "numeric" })} – ${dateLabel(dateKey(end), { month: "short", day: "numeric", year: "numeric" })}`; })();

  function calendarCounts(date: string) {
    return { tasks: tasks.filter((task) => task.dueDate === date).length, deadlines: DEMO_DEADLINE_RECORDS.filter((deadline) => deadline.dueDate === date).length };
  }

  function openEvidence(task: DeadlineCenterTask) {
    onOpenEvidence?.({ kind: "demo-readiness", demoDisputeId: task.disputeId, disputeReference: task.disputeReference, ...(task.claimReference ? { claimReference: task.claimReference } : {}) });
  }

  return <div className="page-enter space-y-5">
    <header className="flex flex-wrap items-end justify-between gap-4"><div><div className="eyebrow">Work management · operational queue</div><h1 className="mt-1 text-2xl font-semibold tracking-tight text-[#18365e]">Deadline &amp; Task Center</h1><p className="mt-1 max-w-3xl text-sm leading-relaxed text-slate-600">Coordinate follow-ups, review tasks, and operational reminders across disputes.</p></div><div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-right"><div className="eyebrow">Demo date context</div><div className="mt-1 text-xs font-semibold text-slate-800">As of {dateLabel(DEADLINE_DEMO_AS_OF)}</div></div></header>
    <DemoDataBanner>All tasks, dates, ownership, priorities, and activity below are centralized demonstration records. Local edits remain in this view and are not persisted. No statutory IDR deadlines are calculated here.</DemoDataBanner>

    <section aria-label="Task summary metrics" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-6">
      <Metric label="Open tasks" value={openTasks.length} detail="Demo queue" tone="blue"/>
      <Metric label="Pending tasks" value={tasks.filter((task) => task.status === "Pending Review").length} detail="Pending Review" tone="amber"/>
      <Metric label="Completed" value={tasks.filter((task) => task.status === "Completed").length} detail="Demo status" tone="green"/>
      <Metric label="Overdue" value={overdueTasks.length} detail="Against demo date" tone="rose"/>
      <Metric label="Upcoming deadlines" value={upcoming.length} detail="A06 · Not Assessed" tone="amber"/>
      <Metric label="High priority" value={openTasks.filter((task) => task.priority === "High").length} detail={`${currentUserTasks.length} assigned to ${DEADLINE_DEMO_CURRENT_USER}`} tone="blue"/>
    </section>

    <div className="grid min-w-0 gap-5 xl:grid-cols-[minmax(0,1.25fr)_minmax(320px,.75fr)]">
      <OperationalPanel title="Calendar & agenda" subtitle="Demo task due dates and operational reminders · no statutory calculations" action={<div className="flex items-center gap-1"><button type="button" aria-label="Previous calendar period" onClick={() => shiftCalendar(-1)} className="rounded-md border border-slate-200 p-2 hover:bg-slate-50"><ChevronLeft className="h-4 w-4"/></button><button type="button" onClick={() => { setSelectedDate(DEADLINE_DEMO_AS_OF); setCalendarMonth(taskDate(DEADLINE_DEMO_AS_OF)); }} className="rounded-md border border-slate-200 px-2.5 py-2 text-[10px] font-semibold text-slate-700 hover:bg-slate-50">Today</button><button type="button" aria-label="Next calendar period" onClick={() => shiftCalendar(1)} className="rounded-md border border-slate-200 p-2 hover:bg-slate-50"><ChevronRight className="h-4 w-4"/></button></div>}>
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3"><h2 className="text-sm font-semibold text-slate-900">{periodTitle}</h2><div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-1" aria-label="Calendar view">{(["Month", "Week", "Day"] as const).map((mode) => <button key={mode} type="button" aria-pressed={calendarMode === mode} onClick={() => setCalendarMode(mode)} className={`rounded-md px-3 py-1.5 text-[11px] font-semibold transition-colors ${calendarMode === mode ? "bg-white text-blue-900 shadow-sm" : "text-slate-600 hover:text-slate-900"}`}>{mode}</button>)}</div></div>
        {calendarMode !== "Day" && <div className="grid grid-cols-7 border-b border-slate-200 pb-2 text-center text-[10px] font-semibold uppercase tracking-wide text-slate-500">{["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((day) => <div key={day}>{day}</div>)}</div>}
        <div className={`mt-1 grid ${calendarMode === "Day" ? "grid-cols-1" : "grid-cols-7"} gap-1`}>
          {calendarDays.map((day) => {
            const key = dateKey(day); const counts = calendarCounts(key); const inMonth = day.getMonth() === calendarMonth.getMonth(); const chosen = selectedDate === key;
            return <button key={key} type="button" aria-label={`${dateLabel(key, { month: "long", day: "numeric", year: "numeric" })}, ${counts.tasks} tasks, ${counts.deadlines} deadlines`} aria-pressed={chosen} onClick={() => setSelectedDate(key)} className={`min-h-16 rounded-lg border p-1.5 text-left transition-colors focus:outline-none focus:ring-2 focus:ring-blue-500 sm:min-h-[74px] ${chosen ? "border-blue-500 bg-blue-50" : "border-transparent hover:border-slate-200 hover:bg-slate-50"} ${calendarMode === "Month" && !inMonth ? "opacity-40" : ""}`}><span className={`grid h-6 w-6 place-items-center rounded-full text-[11px] ${key === DEADLINE_DEMO_AS_OF ? "bg-[#18365e] font-bold text-white" : chosen ? "font-bold text-blue-900" : "text-slate-700"}`}>{day.getDate()}</span>{calendarMode !== "Day" && <div className="mt-1 flex flex-wrap gap-1">{counts.tasks > 0 && <span className="rounded bg-blue-100 px-1 py-0.5 text-[9px] font-semibold text-blue-900">{counts.tasks} task{counts.tasks > 1 ? "s" : ""}</span>}{counts.deadlines > 0 && <span className="rounded bg-amber-100 px-1 py-0.5 text-[9px] font-semibold text-amber-950">{counts.deadlines} due</span>}</div>}</button>;
          })}
        </div>
        <div className="mt-5 border-t border-slate-100 pt-4"><div className="flex flex-wrap items-center justify-between gap-2"><h3 className="text-xs font-semibold text-slate-900">Agenda · {dateLabel(selectedDate, { weekday: "short", month: "short", day: "numeric" })}</h3><OperationalPill>{selectedAgendaTasks.length + selectedAgendaDeadlines.length} items</OperationalPill></div>
          {selectedAgendaTasks.length + selectedAgendaDeadlines.length === 0 ? <p className="mt-3 rounded-lg border border-dashed border-slate-300 p-4 text-center text-xs text-slate-500">No tasks or deadline reminders on this date.</p> : <ul className="mt-3 space-y-2">{selectedAgendaTasks.map((task) => <li key={task.id}><button type="button" onClick={() => setSelectedTaskId(task.id)} className="flex w-full items-center gap-3 rounded-lg border border-blue-100 bg-blue-50/60 p-3 text-left hover:bg-blue-50"><ClipboardCheck className="h-4 w-4 shrink-0 text-blue-800"/><span className="min-w-0 flex-1"><span className="block truncate text-xs font-semibold text-slate-900">{task.title}</span><span className="mt-1 block text-[10px] text-slate-600">{task.disputeReference} · {task.category} · {task.status}</span></span><OperationalPill tone={task.priority === "High" ? "rose" : "slate"}>{task.priority}</OperationalPill></button></li>)}{selectedAgendaDeadlines.map((deadline) => <li key={deadline.id} className="flex items-center gap-3 rounded-lg border border-amber-100 bg-amber-50/50 p-3"><CalendarDays className="h-4 w-4 shrink-0 text-amber-800"/><span className="min-w-0 flex-1"><span className="block text-xs font-semibold text-slate-900">{deadline.category}</span><span className="mt-1 block text-[10px] text-slate-600">{deadline.disputeReference} · {deadline.reference}</span></span><OperationalPill tone="amber">Not Assessed · demo date</OperationalPill></li>)}</ul>}
        </div>
      </OperationalPanel>

      <OperationalPanel title="Upcoming deadline reminders" subtitle="A06 owns deadline assessments · all sample dates below are unverified demo reminders">
        <div className="space-y-2">{upcoming.slice(0, 5).map((deadline) => <DeadlineRow key={deadline.id} deadline={deadline} onOpen={() => onOpenDispute?.(deadline.disputeId)}/>)}</div>
        <div className="mt-4 rounded-lg border border-amber-200 bg-amber-50 p-3 text-[11px] leading-relaxed text-amber-950"><strong>Assessment status: Not Assessed.</strong> No trusted A06 deadline assessment or statutory date is supplied by the current frontend services.</div>
      </OperationalPanel>
    </div>

    <div className="grid min-w-0 gap-5 2xl:grid-cols-[minmax(0,1fr)_minmax(340px,.42fr)]">
      <OperationalPanel title="Task queue" subtitle={`${filteredTasks.length} matching demo tasks`} action={<ListFilter className="h-4 w-4 text-slate-400"/>}>
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-6">
          <label className="relative sm:col-span-2 xl:col-span-2"><span className="sr-only">Search tasks</span><Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-400"/><input aria-label="Search tasks" value={search} onChange={(event) => { setSearch(event.target.value); setPage(1); }} placeholder="Search task, claim, dispute…" className="w-full rounded-lg border border-slate-300 py-2 pl-9 pr-3 text-xs"/></label>
          <FilterSelect label="Category" value={categoryFilter} onChange={(value) => { setCategoryFilter(value); setPage(1); }} options={["All categories", ...categories]}/>
          <FilterSelect label="Status" value={statusFilter} onChange={(value) => { setStatusFilter(value); setPage(1); }} options={["All statuses", ...statuses]}/>
          <FilterSelect label="Priority" value={priorityFilter} onChange={(value) => { setPriorityFilter(value); setPage(1); }} options={["All priorities", ...priorities]}/>
          <FilterSelect label="Owner" value={ownerFilter} onChange={(value) => { setOwnerFilter(value); setPage(1); }} options={["All owners", ...owners]}/>
        </div>
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2"><div className="flex items-center gap-2"><label className="text-[10px] font-semibold text-slate-600">Sort by<select aria-label="Sort tasks by" value={sortBy} onChange={(event) => setSortBy(event.target.value as typeof sortBy)} className="ml-2 rounded-md border border-slate-300 bg-white px-2 py-1.5 text-[10px]"><option value="dueDate">Due date</option><option value="priority">Priority</option><option value="title">Title</option><option value="status">Status</option></select></label><button type="button" onClick={() => setSortDirection((value) => value === "asc" ? "desc" : "asc")} className="rounded-md border border-slate-300 px-2.5 py-1.5 text-[10px] font-semibold text-slate-700">{sortDirection === "asc" ? "Ascending" : "Descending"}</button></div><span className="text-[10px] text-slate-500">Task updates are local demo actions.</span></div>
        <div className="mt-3 overflow-x-auto rounded-xl border border-slate-200"><table className="w-full min-w-[950px] text-left text-[11px]"><thead className="bg-slate-50 text-[10px] uppercase tracking-wide text-slate-500"><tr>{["Task reference / title", "Dispute · claim", "Category", "Owner", "Priority", "Due date", "Status"].map((heading) => <th key={heading} className="px-3 py-2.5 font-semibold">{heading}</th>)}</tr></thead><tbody className="divide-y divide-slate-100">{visibleTasks.map((task) => <tr key={task.id} className={`cursor-pointer transition-colors hover:bg-blue-50/60 ${task.id === selectedTaskId ? "bg-blue-50/70" : ""}`} onClick={() => setSelectedTaskId(task.id)}><td className="px-3 py-3"><button type="button" onClick={(event) => { event.stopPropagation(); setSelectedTaskId(task.id); }} className="text-left"><span className="block font-mono text-[9px] text-slate-500">{task.id}</span><span className="mt-1 block font-semibold text-slate-900">{task.title}</span></button></td><td className="px-3 py-3 text-slate-700">{task.disputeReference}<span className="mt-1 block text-[10px] text-slate-500">{task.claimReference ?? "Dispute-level"}</span></td><td className="px-3 py-3 text-slate-700">{task.category}</td><td className="px-3 py-3 text-slate-700">{task.owner}</td><td className="px-3 py-3"><PriorityPill priority={task.priority}/></td><td className="px-3 py-3 whitespace-nowrap text-slate-700">{dateLabel(task.dueDate)}</td><td className="px-3 py-3"><OperationalPill tone={toneForStatus(task.status)}>{task.status}</OperationalPill></td></tr>)}</tbody></table>{visibleTasks.length === 0 && <p className="p-8 text-center text-xs text-slate-500">No tasks match these filters. Clear a filter or search for another reference.</p>}</div>
        <div className="mt-3 flex flex-wrap items-center justify-between gap-3 text-[10px] text-slate-500"><label>Rows per page<select aria-label="Rows per page" value={pageSize} onChange={(event) => { setPageSize(Number(event.target.value)); setPage(1); }} className="ml-2 rounded-md border border-slate-300 bg-white px-2 py-1.5"><option value={6}>6</option><option value={10}>10</option></select></label><div className="flex items-center gap-2"><span>Page {page} of {pageCount}</span><button type="button" aria-label="Previous task page" disabled={page <= 1} onClick={() => setPage((value) => value - 1)} className="rounded border border-slate-300 px-2 py-1 disabled:opacity-40">Previous</button><button type="button" aria-label="Next task page" disabled={page >= pageCount} onClick={() => setPage((value) => value + 1)} className="rounded border border-slate-300 px-2 py-1 disabled:opacity-40">Next</button></div></div>
      </OperationalPanel>

      <OperationalPanel title="Task details" subtitle={selectedTask ? `${selectedTask.id} · demo task record` : "Select a task"}>
        {selectedTask && <div className="space-y-4"><div className="flex flex-wrap items-start justify-between gap-2"><div><h2 className="text-sm font-semibold text-slate-900">{selectedTask.title}</h2><p className="mt-1 text-xs leading-relaxed text-slate-600">{selectedTask.description}</p></div><PriorityPill priority={selectedTask.priority}/></div>
          <dl className="grid grid-cols-2 gap-2"><DetailValue label="Dispute" value={selectedTask.disputeReference}/><DetailValue label="Claim" value={selectedTask.claimReference ?? "Dispute-level"}/><DetailValue label="Category" value={selectedTask.category}/><DetailValue label="Owner" value={selectedTask.owner}/><DetailValue label="Due date · demo" value={dateLabel(selectedTask.dueDate)}/><DetailValue label="Task status · local" value={selectedTask.status}/></dl>
          <label className="block text-[11px] font-semibold text-slate-700">Update status · local demo<select aria-label="Update task status" value={selectedTask.status} onChange={(event) => updateTaskStatus(selectedTask, event.target.value as TaskStatus)} className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs">{statuses.map((status) => <option key={status}>{status}</option>)}</select></label>
          <div className="rounded-lg bg-blue-50 p-3"><div className="eyebrow">Next action</div><p className="mt-1 text-xs leading-relaxed text-blue-950">{selectedTask.nextAction}</p></div>
          <div><div className="eyebrow">Supporting evidence references</div>{selectedTask.supportingEvidence.length ? <ul className="mt-2 space-y-1">{selectedTask.supportingEvidence.map((reference) => <li key={reference} className="rounded bg-slate-50 px-2.5 py-2 text-[10px] text-slate-700">{reference} · demo reference only</li>)}</ul> : <p className="mt-2 text-[10px] text-slate-500">No evidence reference is attached to this demo task.</p>}</div>
          <label className="block text-[11px] font-semibold text-slate-700">Notes · stored in this browser view<textarea aria-label="Task notes" rows={3} value={notes[selectedTask.id] ?? selectedTask.notes} onChange={(event) => setNotes((previous) => ({ ...previous, [selectedTask.id]: event.target.value }))} placeholder="Add a local note…" className="mt-1 w-full resize-y rounded-lg border border-slate-300 px-3 py-2 text-xs"/></label>
          <button type="button" onClick={() => setAcknowledged((previous) => { const next = new Set(previous); next.has(selectedTask.id) ? next.delete(selectedTask.id) : next.add(selectedTask.id); return next; })} className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50">{acknowledged.has(selectedTask.id) ? "Undo local acknowledgement" : "Acknowledge locally"}</button>
          <div className="grid grid-cols-2 gap-2"><ContextButton label="Dispute Workspace" onClick={() => onOpenDispute?.(selectedTask.disputeId)}/><ContextButton label="IDR Readiness" onClick={() => onOpenReadiness?.(selectedTask.disputeId)}/><ContextButton label="Evidence Center" onClick={() => openEvidence(selectedTask)}/><ContextButton label="Claims Workspace" onClick={() => onOpenClaims?.()}/></div>
          <div><div className="eyebrow mb-2">Activity history · demo</div><OperationalTimeline events={[...(localActivity[selectedTask.id] ?? []), ...selectedTask.activity]}/></div>
        </div>}
      </OperationalPanel>
    </div>

    <OperationalPanel title="Deadline register" subtitle="A06 assessment contract not connected · demo reminders are not verified dates"><div className="overflow-x-auto rounded-xl border border-slate-200"><table className="w-full min-w-[850px] text-left text-[11px]"><thead className="bg-slate-50 text-[10px] uppercase tracking-wide text-slate-500"><tr>{["Reference", "Dispute", "Category", "Date", "Source", "Assessment", "Last updated"].map((heading) => <th key={heading} className="px-3 py-2.5 font-semibold">{heading}</th>)}</tr></thead><tbody className="divide-y divide-slate-100">{DEMO_DEADLINE_RECORDS.map((deadline) => <tr key={deadline.id}><td className="px-3 py-3 font-mono text-[10px]">{deadline.reference}</td><td className="px-3 py-3"><button type="button" onClick={() => onOpenDispute?.(deadline.disputeId)} className="font-semibold text-blue-800 hover:underline">{deadline.disputeReference}</button></td><td className="px-3 py-3">{deadline.category}</td><td className="px-3 py-3 whitespace-nowrap">{dateLabel(deadline.dueDate)} <span className="block text-[9px] text-amber-800">Demo date only</span></td><td className="px-3 py-3 text-slate-600">{deadline.source}</td><td className="px-3 py-3"><OperationalPill tone="amber">{deadline.assessmentStatus}</OperationalPill></td><td className="px-3 py-3">{dateLabel(deadline.lastUpdated)}</td></tr>)}</tbody></table></div></OperationalPanel>
    <div className="sr-only" aria-live="polite">Selected {dateLabel(selectedDate)}. {selectedAgendaTasks.length} tasks and {selectedAgendaDeadlines.length} deadline reminders.</div>
  </div>;
}

function Metric({ label, value, detail, tone }: { label: string; value: number; detail: string; tone: "blue" | "amber" | "green" | "rose" }) { const colors = { blue: "text-blue-800 bg-blue-50", amber: "text-amber-900 bg-amber-50", green: "text-emerald-800 bg-emerald-50", rose: "text-rose-800 bg-rose-50" }; return <div className="surface min-w-0 p-4"><div className="flex items-center justify-between gap-2"><span className="text-[11px] font-semibold text-slate-600">{label}</span><span className={`rounded-lg px-2 py-1 text-[9px] font-bold ${colors[tone]}`}>DEMO</span></div><div className="mt-2 text-2xl font-semibold tabular-nums text-slate-900">{value}</div><p className="mt-1 truncate text-[10px] text-slate-500">{detail}</p></div>; }
function FilterSelect({ label, value, onChange, options }: { label: string; value: string; onChange: (value: string) => void; options: string[] }) { return <label className="text-[10px] font-semibold text-slate-600">{label}<select aria-label={`Filter by ${label.toLowerCase()}`} value={value} onChange={(event) => onChange(event.target.value)} className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2 py-2 text-[10px]">{options.map((option) => <option key={option}>{option}</option>)}</select></label>; }
function PriorityPill({ priority }: { priority: TaskPriority }) { return <OperationalPill tone={priority === "High" ? "rose" : priority === "Normal" ? "blue" : "slate"}>{priority}</OperationalPill>; }
function DetailValue({ label, value }: { label: string; value: string }) { return <div className="rounded-lg bg-slate-50 p-2.5"><dt className="text-[9px] text-slate-500">{label}</dt><dd className="mt-1 break-words text-[10px] font-semibold text-slate-800">{value}</dd></div>; }
function ContextButton({ label, onClick }: { label: string; onClick: () => void }) { return <button type="button" onClick={onClick} className="rounded-lg border border-blue-200 bg-blue-50/50 px-2 py-2 text-[10px] font-semibold text-blue-900 hover:bg-blue-50">Open {label}</button>; }
function DeadlineRow({ deadline, onOpen }: { deadline: DeadlineCenterDeadline; onOpen: () => void }) { return <button type="button" onClick={onOpen} className="flex w-full items-center gap-3 rounded-lg border border-slate-200 p-3 text-left transition-colors hover:border-amber-200 hover:bg-amber-50/40"><Clock3 className="h-4 w-4 shrink-0 text-amber-700"/><span className="min-w-0 flex-1"><span className="block truncate text-xs font-semibold text-slate-800">{deadline.category}</span><span className="mt-1 block text-[10px] text-slate-500">{deadline.disputeReference} · {dateLabel(deadline.dueDate)}</span></span><OperationalPill tone="amber">Not Assessed</OperationalPill></button>; }
