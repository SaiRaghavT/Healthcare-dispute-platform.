import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, NavLink, Route, Routes, useParams } from 'react-router-dom'
import { Activity, AlertCircle, ArrowDownRight, ArrowUpRight, BriefcaseMedical, CalendarDays, ChartNoAxesCombined, CheckCircle2, ChevronDown, CircleHelp, ClipboardList, Clock3, FileText, LayoutDashboard, Menu, Plus, Search, Settings, ShieldCheck, Users, X } from 'lucide-react'
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip, Bar, BarChart, CartesianGrid, XAxis, YAxis } from 'recharts'
import { api } from './services/api'
import type { Dispute, Page, Summary } from './types'

const nav = [
  {label:'Dashboard',to:'/',icon:LayoutDashboard}, {label:'Dispute Workbench',to:'/disputes',icon:BriefcaseMedical},
  {label:'Claims & QPA',to:'/claims',icon:FileText}, {label:'Eligibility Review',to:'/eligibility',icon:ShieldCheck},
  {label:'Open Negotiation',to:'/negotiation',icon:Users}, {label:'Exposure & Strategy',to:'/exposure',icon:ChartNoAxesCombined},
  {label:'Evidence Center',to:'/evidence',icon:ClipboardList}, {label:'IDR Management',to:'/idr',icon:Activity},
  {label:'Analytics',to:'/analytics',icon:ChartNoAxesCombined}, {label:'Administration',to:'/admin',icon:Settings},
]
const money=(n:number)=>new Intl.NumberFormat('en-US',{style:'currency',currency:'USD',maximumFractionDigits:0}).format(n)
function App(){
  const [mobile,setMobile]=useState(false)
  return <div className="shell">
<aside className={mobile?'sidebar open':'sidebar'}>
<div className="brand">
<div className="brand-mark">
<Activity size={20}/>
</div>
<div>
<b>Pre-IDR</b>
<small>PAYER ENGINE</small>
</div>
<button className="mobile-close" onClick={()=>setMobile(false)}>
<X size={18}/>
</button>
</div>
<div className="workspace">
<span className="avatar">NH</span>
<div>
<b>Northstar Health</b>
<small>Payer workspace</small>
</div>
<ChevronDown size={15}/>
</div>
<div className="nav-label">WORKSPACE</div>
<nav>{nav.map(n=>
<NavLink key={n.to} to={n.to} end={n.to==='/'} onClick={()=>setMobile(false)} className={({isActive})=>`nav-item ${isActive?'active':''}`}>
<n.icon size={17}/>
<span>{n.label}</span>{n.label==='Dispute Workbench'&&<i>12</i>}</NavLink>)}</nav>
<div className="side-bottom">
<div className="help-box">
<CircleHelp size={17}/>
<div>
<b>Need help?</b>
<small>Visit the resource center</small>
</div>
</div>
<div className="user">
<div className="avatar user-avatar">AP</div>
<div>
<b>Amara Patel</b>
<small>Senior Analyst</small>
</div>
<ChevronDown size={15}/>
</div>
</div>
</aside>
<div className="main">
<header className="topbar">
<button className="menu-toggle" onClick={()=>setMobile(!mobile)}>
<Menu/>
</button>
<div className="crumb">Payer Operations <span>/</span> <b>Pre-IDR Engine</b>
</div>
<div className="top-actions">
<span className="today">Tuesday, November 4, 2026</span>
<button className="icon-btn">
<CircleHelp size={18}/>
</button>
<div className="avatar user-avatar">AP</div>
</div>
</header>
<main>
<Routes>
<Route path="/" element={<Dashboard/>}/>
<Route path="/disputes" element={<Workbench/>}/>
<Route path="/disputes/:id" element={<Detail/>}/>{nav.slice(2).map(n=>
<Route key={n.to} path={n.to} element={<Placeholder title={n.label}/>}/>)}</Routes>
</main>
</div>
</div>
}
function Dashboard(){
  const [summary,setSummary]=useState<Summary|null>(null),[recent,setRecent]=useState<Dispute[]>([]),[deadlines,setDeadlines]=useState<any[]>([]),[error,setError]=useState(''),[loading,setLoading]=useState(true)
  useEffect(()=>{Promise.all([api.get('/dashboard/summary'),api.get('/dashboard/recent-disputes'),api.get('/dashboard/deadlines')]).then(([s,r,d])=>{setSummary(s.data);setRecent(r.data);setDeadlines(d.data)}).catch(()=>setError('Unable to load dashboard data. Check that the API and database are available.')).finally(()=>setLoading(false))},[])
  if(loading)return <Loading/>; if(error)return <Error message={error} retry={()=>location.reload()}/>
  const kpis=[['Total Disputes',summary?.total_disputes??0,'All time',BriefcaseMedical],['Open Disputes',summary?.open_disputes??0,'Across all stages',Clock3],['Pending Eligibility Review',summary?.pending_eligibility_review??0,'Requires attention',ShieldCheck],['Open Negotiations',summary?.open_negotiations??0,'Active discussions',Users],['Total Disputed Amount',money(Number(summary?.total_disputed_amount??0)),'Across open and closed',ArrowUpRight],['Estimated Financial Exposure',money(Number(summary?.estimated_financial_exposure??0)),'Based on disputed amounts',ArrowDownRight]] as const
const colors=['#2563eb','#16a34a','#d97706','#8b5cf6','#64748b','#0891b2'];
  return <>
<div className="page-head">
<div>
<div className="eyebrow">TUESDAY, NOVEMBER 4, 2026</div>
<h1>Good morning, Amara <span>👋</span>
</h1>
<p>Here’s what’s happening across your dispute portfolio today.</p>
</div>
<Link to="/disputes" className="primary">
<Plus size={17}/> New dispute assessment</Link>
</div>
<div className="demo-banner">
<span>DEMO DATA</span> Synthetic records for development and demonstration.</div>
<div className="kpi-grid">{kpis.map(([label,value,sub,Icon],i)=>
<div className="kpi" key={label}>
<div className="kpi-top">
<span>{label}</span>
<div className={`kpi-icon c${i}`}>
<Icon size={17}/>
</div>
</div>
<strong>{value}</strong>
<small>{sub}</small>
</div>)}</div>
<div className="dash-grid">
<section className="panel recent">
<div className="panel-head">
<div>
<h2>Recent disputes</h2>
<p>Latest activity in your workbench</p>
</div>
<Link to="/disputes" className="text-link">View all disputes →</Link>
</div>
<DisputeTable rows={recent.slice(0,5)} compact/>
</section>
<section className="panel deadlines">
<div className="panel-head">
<div>
<h2>Upcoming deadlines</h2>
<p>Next 30 days</p>
</div>
<CalendarDays size={18} className="muted"/>
</div>{deadlines.length===0?<p className="empty">No deadlines coming up.</p>:deadlines.slice(0,4).map(d=>
<div className="deadline" key={d.dispute_id}>
<div className="deadline-icon">
<Clock3 size={16}/>
</div>
<div className="deadline-info">
<b>{d.reference}</b>
<small>{d.provider}</small>
</div>
<span className={d.days_remaining<=5?'due soon':'due'}>{d.days_remaining===0?'Today':`${d.days_remaining} days`}</span>
</div>)}<div className="task-title">Pending tasks</div>
<div className="task-line">
<span className="task-dot"/> Review eligibility documents <b>{summary?.pending_eligibility_review??0}</b>
</div>
<div className="task-line">
<span className="task-dot orange"/> Open negotiation follow-ups <b>{summary?.open_negotiations??0}</b>
</div>
</section>
<section className="panel chart-panel">
<div className="panel-head">
<div>
<h2>Dispute status</h2>
<p>Portfolio distribution</p>
</div>
<button className="select-small">This month <ChevronDown size={14}/>
</button>
</div>
<div className="chart-wrap">
<ResponsiveContainer width="100%" height={210}>
<PieChart>
<Pie data={summary?.status_distribution??[]} dataKey="count" nameKey="status" innerRadius={58} outerRadius={83} paddingAngle={3}>{(summary?.status_distribution??[]).map((_,i)=>
<Cell key={i} fill={colors[i%colors.length]}/>)}</Pie>
<Tooltip/>
</PieChart>
</ResponsiveContainer>
<div className="chart-legend">{(summary?.status_distribution??[]).slice(0,5).map((x,i)=>
<div key={x.status}>
<i style={{background:colors[i%colors.length]}}/>{x.status}<b>{x.count}</b>
</div>)}</div>
</div>
</section>
<section className="panel chart-panel">
<div className="panel-head">
<div>
<h2>Financial exposure</h2>
<p>Disputed amount by status</p>
</div>
<button className="select-small">Last 6 months <ChevronDown size={14}/>
</button>
</div>
<div className="bar-chart">
<ResponsiveContainer width="100%" height={230}>
<BarChart data={(summary?.status_distribution??[]).map(x=>({name:x.status,amount:Number(x.disputed_amount)}))} margin={{left:0,right:8,top:15,bottom:5}}>
<CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#edf0f4"/>
<XAxis dataKey="name" axisLine={false} tickLine={false} tick={{fontSize:11,fill:'#7c8798'}}/>
<YAxis tickFormatter={(value:number)=>money(value)} axisLine={false} tickLine={false} tick={{fontSize:11,fill:'#7c8798'}}/>
<Tooltip/>
<Bar dataKey="amount" fill="#3478df" radius={[5,5,0,0]} maxBarSize={36}/>
</BarChart>
</ResponsiveContainer>
</div>
</section>
</div>
<div className="footnote">
<CheckCircle2 size={15}/> Recommendations support review and do not make binding eligibility or settlement decisions.</div>
</>
}
function DisputeTable({rows,compact=false}:{rows:Dispute[];compact?:boolean}){return <div className={`table-scroll ${compact?'compact':''}`}>
<table>
<thead>
<tr>
<th>DISPUTE REFERENCE</th>
<th>PROVIDER</th>
<th>SERVICE DATE</th>
<th>DISPUTED AMOUNT</th>
<th>ELIGIBILITY</th>
<th>STATUS</th>
</tr>
</thead>
<tbody>{rows.length===0?<tr>
<td colSpan={6} className="empty">No dispute records found.</td>
</tr>:rows.map(r=>
<tr key={r.id}>
<td>
<Link className="reference" to={`/disputes/${r.id}`}>{r.reference}</Link>
<small>{r.claim_number}</small>
</td>
<td>{r.provider}</td>
<td>{new Date(`${r.service_date}T00:00:00`).toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric'})}</td>
<td>
<b>{money(Number(r.disputed_amount))}</b>
</td>
<td>
<span className={`badge ${r.eligibility_status==='Pending review'?'amber':'blue'}`}>{r.eligibility_status}</span>
</td>
<td>
<span className="status">
<i/> {r.status}</span>{r.demo_data&&<small className="demo-tag">DEMO</small>}</td>
</tr>)}</tbody>
</table>
</div>}
function Workbench(){const [data,setData]=useState<Page|null>(null),[loading,setLoading]=useState(true),[error,setError]=useState(''),[q,setQ]=useState(''),[state,setState]=useState(''),[provider,setProvider]=useState(''),[priority,setPriority]=useState(''),[dateFrom,setDateFrom]=useState(''),[dateTo,setDateTo]=useState(''),[sort,setSort]=useState('disputed_amount'),[page,setPage]=useState(1),[creating,setCreating]=useState(false),[saving,setSaving]=useState(false),[message,setMessage]=useState('');const load=()=>{Promise.resolve().then(()=>{setLoading(true);return api.get('/disputes',{params:{q:q||undefined,status:state||undefined,priority:priority||undefined,provider:provider||undefined,service_date_from:dateFrom||undefined,service_date_to:dateTo||undefined,page,page_size:10,sort,order:'desc'}}).then(x=>setData(x.data)).catch(()=>setError('Unable to load dispute records. Confirm the API and database are available.')).finally(()=>setLoading(false))})};useEffect(load,[q,state,provider,priority,dateFrom,dateTo,sort,page]);const create=async(e:FormEvent<HTMLFormElement>)=>{e.preventDefault();setSaving(true);setMessage('');const fields=Object.fromEntries(new FormData(e.currentTarget).entries());try{await api.post('/disputes',{...fields,billed_amount:Number(fields.billed_amount),paid_amount:Number(fields.paid_amount),disputed_amount:Number(fields.disputed_amount),qpa:fields.qpa?Number(fields.qpa):null});setCreating(false);setPage(1);load()}catch{setMessage('Could not create assessment. Check required fields and API availability.')}finally{setSaving(false)}};return <>
<div className="page-head">
<div>
<div className="eyebrow">PAYER OPERATIONS / DISPUTES</div>
<h1>Dispute Workbench</h1>
<p>Review, triage, and manage out-of-network dispute assessments.</p>
</div>
<button className="primary" onClick={()=>setCreating(true)}>
<Plus size={17}/> Create assessment</button>
</div>
<div className="demo-banner">
<span>DEMO DATA</span> Synthetic records are clearly marked in the table.</div>
<section className="panel workbench">
<div className="filters">
<div className="searchbox">
<Search size={17}/>
<input placeholder="Search dispute reference or claim number" value={q} onChange={e=>{setQ(e.target.value);setPage(1)}}/>
</div>
<select value={state} onChange={e=>{setState(e.target.value);setPage(1)}}>
<option value="">All statuses</option>{['Intake','Eligibility review','Open negotiation','Evidence collection','Resolved'].map(x=>
<option key={x}>{x}</option>)}</select>
<select value={priority} onChange={e=>{setPriority(e.target.value);setPage(1)}}>
<option value="">All priorities</option>{["High","Medium","Low"].map(x=>
<option key={x}>{x}</option>)}</select>
<input className="plain-filter" placeholder="Provider" value={provider} onChange={e=>{setProvider(e.target.value);setPage(1)}}/>
<input aria-label="Service date from" className="date-filter" type="date" value={dateFrom} onChange={e=>{setDateFrom(e.target.value);setPage(1)}}/>
<input aria-label="Service date to" className="date-filter" type="date" value={dateTo} onChange={e=>{setDateTo(e.target.value);setPage(1)}}/>
<select value={sort} onChange={e=>setSort(e.target.value)}>
<option value="disputed_amount">Sort: exposure</option>
<option value="service_date">Sort: service date</option>
<option value="created_at">Sort: newest</option>
</select>
</div>{error?<Error message={error} retry={load}/>:loading?<Loading/>:<>
<DisputeTable rows={data?.items??[]}/>
<div className="pagination">
<span>Showing {data?.items.length?((page-1)*10+1):0}–{Math.min(page*10,data?.total??0)} of {data?.total??0} disputes</span>
<div>
<button disabled={page<=1} onClick={()=>setPage(page-1)}>Previous</button>
<button disabled={!data||page*10>=data.total} onClick={()=>setPage(page+1)}>Next</button>
</div>
</div>
</>}</section>{creating&&<div className="modal-backdrop">
<form className="modal" onSubmit={create}>
<div className="panel-head">
<div>
<h2>Create dispute assessment</h2>
<p>Enter the claim and financial information for initial intake.</p>
</div>
<button type="button" className="icon-btn" onClick={()=>setCreating(false)}>
<X size={18}/>
</button>
</div>
<div className="form-grid">
<label>Claim number<input required name="claim_number" maxLength={50}/>
</label>
<label>Provider<input required name="provider" maxLength={180}/>
</label>
<label>Service date<input required name="service_date" type="date"/>
</label>
<label>Payer<input name="payer" defaultValue="Northstar Health Plan"/>
</label>
<label>Billed amount<input required name="billed_amount" type="number" min="0" step="0.01"/>
</label>
<label>Paid amount<input required name="paid_amount" type="number" min="0" step="0.01"/>
</label>
<label>Disputed amount<input required name="disputed_amount" type="number" min="0" step="0.01"/>
</label>
<label>QPA<input name="qpa" type="number" min="0" step="0.01"/>
</label>
</div>{message&&<p className="form-error">{message}</p>}<div className="modal-actions">
<button type="button" className="filter-btn" onClick={()=>setCreating(false)}>Cancel</button>
<button className="primary" disabled={saving}>{saving?'Creating…':'Create assessment'}</button>
</div>
</form>
</div>}</>}
function Detail(){const {id}=useParams(),[d,setD]=useState<Dispute|null>(null),[err,setErr]=useState('');useEffect(()=>{api.get(`/disputes/${id}`).then(r=>setD(r.data)).catch(()=>setErr('Dispute details could not be loaded.'))},[id]);if(err)return <Error message={err} retry={()=>location.reload()}/>;if(!d)return <Loading/>;return <>
<div className="back">
<Link to="/disputes">← Dispute Workbench</Link>
</div>
<div className="page-head detail-head">
<div>
<div className="eyebrow">DISPUTE ASSESSMENT</div>
<h1>{d.reference} {d.demo_data&&<span className="badge gray">DEMO DATA</span>}</h1>
<p>{d.provider} · Claim {d.claim_number} · Service date {d.service_date}</p>
</div>
<span className="badge blue">{d.status}</span>
</div>
<div className="tabs">{['Overview','Claims & Line Items','Eligibility','Financials & QPA','Open Negotiation','Evidence','Activity History'].map((x,i)=>
<button className={i===0?'selected':''} key={x}>{x}</button>)}</div>
<div className="detail-grid">
<section className="panel">
<h2>Dispute overview</h2>
<div className="detail-list">{[['Provider',d.provider],['Payer',d.payer],['Claim number',d.claim_number],['Service date',d.service_date],['Assigned analyst',d.analyst],['Source system',d.demo_data?'DEMO DATA': 'Pre-IDR Payer Engine']].map(x=>
<div key={x[0]}>
<span>{x[0]}</span>
<b>{x[1]}</b>
</div>)}</div>
</section>
<section className="panel">
<h2>Financial summary</h2>
<div className="detail-list">{[['Billed amount',money(Number(d.billed_amount))],['Paid amount',money(Number(d.paid_amount))],['Disputed amount',money(Number(d.disputed_amount))],['Qualified payment amount (QPA)',d.qpa===null?'Not available':money(Number(d.qpa))]].map(x=>
<div key={x[0]}>
<span>{x[0]}</span>
<b>{x[1]}</b>
</div>)}</div>
</section>
<section className="panel">
<h2>Review status</h2>
<div className="detail-list">
<div>
<span>Eligibility review</span>
<b>{d.eligibility_status}</b>
</div>
<div>
<span>Priority</span>
<b>{d.priority}</b>
</div>
<div>
<span>Communication readiness</span>
<b>Requires analyst review</b>
</div>
<div>
<span>Next deadline</span>
<b>{d.deadline||'Not scheduled'}</b>
</div>
</div>
<p className="legal-note">
<ShieldCheck size={16}/> This workspace provides decision support. An authorized reviewer makes all final decisions.</p>
</section>
</div>
</>}
function Placeholder({title}:{title:string}){return <>
<div className="page-head">
<div>
<div className="eyebrow">PAYER OPERATIONS</div>
<h1>{title}</h1>
<p>This workspace is planned for a future release.</p>
</div>
</div>
<section className="panel placeholder">
<div className="placeholder-icon">
<ClipboardList/>
</div>
<h2>{title} workspace</h2>
<p>This section is part of the Pre-IDR Payer Engine navigation. Its workflow is not yet enabled.</p>
<Link to="/" className="text-link">Return to dashboard →</Link>
</section>
</>}
function Loading(){return <div className="loading">
<span className="spinner"/> Loading payer data…</div>}
function Error({message,retry}:{message:string;retry:()=>void}){return <div className="error-box">
<AlertCircle size={20}/>
<div>
<b>Couldn’t load this view</b>
<p>{message}</p>
<button onClick={retry}>Try again</button>
</div>
</div>}
export default App
