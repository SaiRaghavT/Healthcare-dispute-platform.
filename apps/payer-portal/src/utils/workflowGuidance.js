export const NAV_ITEMS = [
  { id: 'Dashboard', label: 'Dashboard' },
  { id: 'Negotiation', label: 'Negotiations' },
  { id: 'Disputes', label: 'Disputes' },
  { id: 'IDR', label: 'IDR Management' },
  { id: 'Notifications', label: 'Notifications' },
  { id: 'Payments', label: 'Payments & EOB' },
  { id: 'Reports', label: 'Reports' },
]

export const NAV_GROUPS = [
  {
    group: 'Workspace',
    items: NAV_ITEMS,
  },
]

export const PAGE_META = {
  Dashboard: {
    group: 'Negotiation, IDR & Payment',
    description: 'Overview of handed-over disputes, active negotiations, IDR cases, payments, and upcoming deadlines.',
  },
  Negotiation: {
    group: 'Negotiation, IDR & Payment',
    description: 'Dispute Negotiation & IDR — manage offers, counteroffers, 30-day tracking, and settlement decisions.',
  },
  Disputes: {
    group: 'Negotiation, IDR & Payment',
    description: 'Review handed-over disputes, Pre-IDR assessment packages, and provider evidence.',
  },
  IDR: {
    group: 'Negotiation, IDR & Payment',
    description: 'Track IDR package readiness, mandatory human authorization, determinations, and payment fulfillment.',
  },
  Notifications: {
    group: 'Negotiation, IDR & Payment',
    description: 'Provider communications, re-raised disputes, and specialist follow-up notifications.',
  },
  Payments: {
    group: 'Negotiation, IDR & Payment',
    description: 'EOB submissions, settlement fulfillment, and final payment reconciliation.',
  },
  Reports: {
    group: 'Negotiation, IDR & Payment',
    description: 'Operational summaries and drill-down analytics across handed-over disputes, negotiations, and IDR outcomes.',
  },
}

export const OFFICIAL_PY_AGENTS = [
  { id: 'PY-01', name: 'Dispute Intake', focus: 'Intake' },
  { id: 'PY-02', name: 'Document Review', focus: 'Documents' },
  { id: 'PY-03', name: 'Claim Reconciliation', focus: 'Reconciliation' },
  { id: 'PY-04', name: 'Data Validation', focus: 'Validation' },
  { id: 'PY-05', name: 'QPA Validation', focus: 'QPA' },
  { id: 'PY-06', name: 'Payment Validation', focus: 'Payment' },
  { id: 'PY-07', name: 'Eligibility Assessment', focus: 'Eligibility' },
  { id: 'PY-08', name: 'Deadline & Compliance Review', focus: 'Compliance' },
  { id: 'PY-09', name: 'Evidence Review', focus: 'Evidence' },
  { id: 'PY-10', name: 'Communication Review', focus: 'Communication' },
  { id: 'PY-11', name: 'Batching Assessment', focus: 'Batching' },
  { id: 'PY-12', name: 'Financial Exposure Assessment', focus: 'Exposure' },
  { id: 'PY-13', name: 'Dispute Prioritization', focus: 'Prioritization' },
  { id: 'PY-14', name: 'Similar Case Analysis', focus: 'Case Analysis' },
  { id: 'PY-15', name: 'Negotiation Strategy', focus: 'Negotiation' },
  { id: 'PY-16', name: 'IDR Readiness', focus: 'IDR' },
]

export function buildEndToEndStages(claimObj, disputeObj, caseObj, workflowResult, review) {
  const claimStatus = claimObj?.status || claimObj?.claim_status || (disputeObj?.claimRecordId ? 'REMITTANCE_GENERATED' : '')
  const claimDone = claimStatus === 'REMITTANCE_GENERATED'
  const claimInProgress = Boolean(claimStatus) && !claimDone

  const hasDispute = Boolean(disputeObj?.id || claimObj?.dispute_id)
  const wfStatus = disputeObj?.workflowStatus || workflowResult?.status || ''
  const wfDone = wfStatus === 'COMPLETED' || wfStatus === 'PARTIAL'
  const wfFailed = wfStatus === 'FAILED'

  const handoff = caseObj?.handoffStatus || ''
  const neg = caseObj?.negotiationStatus || 'NOT_STARTED'
  const idr = caseObj?.idrStatus || 'NOT_STARTED'
  const fulfillment = caseObj?.settlementFulfillmentStatus || 'NOT_APPLICABLE'
  const isClosed = handoff === 'CLOSED' || neg === 'CLOSED' || idr === 'CLOSED'

  const revApproved = review?.status === 'APPROVED' || review?.status === 'RESOLVED' || Boolean(review?.human_approved)
  const crmActive = hasDispute && (wfDone || Boolean(caseObj))
  const negStarted = ['OPEN', 'COUNTEROFFER_PENDING', 'AGREEMENT_REACHED', 'FAILED', 'CLOSED'].includes(neg)
  const negSettled = neg === 'AGREEMENT_REACHED' || fulfillment === 'FULFILLED'
  const idrStarted = ['READINESS_PENDING', 'READY_FOR_AUTHORIZATION', 'ASSESSMENT_PENDING', 'AUTHORIZED', 'IDR_SELECTION', 'EOB_SUBMITTED', 'SUBMITTED', 'DETERMINATION_RECORDED', 'CLOSED'].includes(idr)

  return [
    {
      key: 'claims',
      label: 'Claims',
      targetPage: 'Claims',
      state: claimDone ? 'completed' : claimInProgress ? 'in_progress' : 'pending',
      responsible: 'Payer Dispute Specialist',
      result: claimStatus || 'Not submitted',
      nextAction: claimDone ? 'Claim processed' : 'Complete claim processing',
      dueDate: claimObj?.service_date || null,
    },
    {
      key: 'dispute',
      label: 'Dispute',
      targetPage: 'Disputes',
      state: hasDispute ? 'completed' : 'pending',
      responsible: 'Payer Dispute Specialist',
      result: hasDispute ? (disputeObj?.id || claimObj?.dispute_id) : 'Not initiated',
      nextAction: hasDispute ? 'Intake registered' : 'Await provider dispute initiation',
      dueDate: disputeObj?.receivedDate || null,
    },
    {
      key: 'preidr',
      label: 'Pre-IDR',
      targetPage: 'Pre-IDR',
      state: wfDone ? 'completed' : wfFailed ? 'in_progress' : hasDispute ? 'in_progress' : 'pending',
      responsible: 'Payer Dispute Specialist',
      result: wfStatus || (hasDispute ? 'Awaiting EOB/assessment' : 'Pending dispute'),
      nextAction: wfDone ? 'Pre-IDR assessment complete' : 'Upload EOB & run Pre-IDR',
      dueDate: disputeObj?.deadline || null,
    },
    {
      key: 'crm',
      label: 'CRM',
      targetPage: 'CRM',
      state: negStarted || isClosed ? 'completed' : crmActive ? 'in_progress' : 'pending',
      responsible: disputeObj?.assignedUser || 'Payer Dispute Specialist',
      result: revApproved ? 'Review approved · Ready' : (handoff || (wfDone ? 'Awaiting specialist review' : 'Pending Pre-IDR')),
      nextAction: negStarted ? 'Communication logged' : 'Review findings & log communication',
      dueDate: caseObj?.negotiationDeadlineAt || disputeObj?.deadline || null,
    },
    {
      key: 'negotiation',
      label: 'Negotiation',
      targetPage: 'Negotiation',
      state: ['AGREEMENT_REACHED', 'FAILED', 'CLOSED'].includes(neg) ? 'completed' : negStarted ? 'in_progress' : 'pending',
      responsible: 'Payer Dispute Specialist',
      result: neg !== 'NOT_STARTED' ? neg : 'Not started',
      nextAction: neg === 'OPEN' || neg === 'COUNTEROFFER_PENDING' ? 'Send offer / counteroffer or settle' : negSettled ? 'Settled' : 'Open negotiation',
      dueDate: caseObj?.negotiationDeadlineAt || disputeObj?.deadline || null,
    },
    {
      key: 'idr',
      label: 'IDR',
      targetPage: 'IDR',
      state: negSettled && !idrStarted ? 'skipped' : ['DETERMINATION_RECORDED', 'CLOSED'].includes(idr) ? 'completed' : idrStarted ? 'in_progress' : 'pending',
      responsible: 'Payer Dispute Specialist',
      result: negSettled && !idrStarted ? 'Bypassed (Settled)' : (idr !== 'NOT_STARTED' ? idr : 'Not initiated'),
      nextAction: idr === 'EOB_SUBMITTED' ? 'Complete human-authorized IDR filing' : idr === 'AUTHORIZED' || idr === 'IDR_SELECTION' ? 'Complete entity selection and EOB submission' : idr === 'SUBMITTED' ? 'Record determination' : idr === 'DETERMINATION_RECORDED' ? 'Fulfill payment' : 'Review readiness and authorize IDR if unresolved',
      dueDate: caseObj?.idrSelectionDeadlineAt || disputeObj?.deadline || null,
    },
    {
      key: 'closed',
      label: 'Closed',
      targetPage: 'IDR',
      state: isClosed ? 'completed' : (fulfillment === 'FULFILLED' || idr === 'DETERMINATION_RECORDED') ? 'in_progress' : 'pending',
      responsible: 'Payer Dispute Specialist',
      result: isClosed ? 'CLOSED' : 'Open',
      nextAction: isClosed ? 'Case archived' : 'Complete settlement/IDR & close case',
      dueDate: null,
    },
  ]
}

export const DISPUTE_WORKSPACE_STAGES = [
  { key: 'intake', label: 'Dispute Intake' },
  { key: 'assessment', label: 'Pre-IDR Assessment' },
  { key: 'evidence', label: 'Evidence Review' },
  { key: 'neg_init', label: 'Negotiation Initiation' },
  { key: 'neg_offers', label: 'Offer / Counteroffer Exchange' },
  { key: 'neg_end', label: 'Negotiation End' },
  { key: 'outcome', label: 'Settlement OR Unresolved' },
  { key: 'idr_init', label: 'IDR Initiation' },
  { key: 'idr_sub', label: 'IDR Submission' },
  { key: 'idr_det', label: 'IDR Determination' },
  { key: 'closure', label: 'Dispute Closure' },
]

export function deriveDisputeLifecycleState(dispute, linkedCase, review) {
  const wfDone = dispute?.workflowStatus === 'COMPLETED' || dispute?.workflowStatus === 'PARTIAL'
  const revStatus = review?.status || ''
  const revApproved = revStatus === 'APPROVED' || revStatus === 'RESOLVED' || Boolean(review?.human_approved)
  const neg = linkedCase?.negotiationStatus || 'NOT_STARTED'
  const idr = linkedCase?.idrStatus || 'NOT_STARTED'
  const fulfillment = linkedCase?.settlementFulfillmentStatus || 'NOT_APPLICABLE'
  const handoff = linkedCase?.handoffStatus || 'REGISTERED'

  const settled = neg === 'AGREEMENT_REACHED' || fulfillment === 'FULFILLED' || (neg === 'CLOSED' && idr === 'NOT_STARTED')
  const negStarted = ['OPEN', 'COUNTEROFFER_PENDING', 'AGREEMENT_REACHED', 'FAILED', 'CLOSED'].includes(neg)
  const negEnded = ['AGREEMENT_REACHED', 'FAILED', 'CLOSED'].includes(neg)
  const hasOffers = ['COUNTEROFFER_PENDING', 'AGREEMENT_REACHED', 'FAILED', 'CLOSED'].includes(neg)
  const idrAuthorized = ['AUTHORIZED', 'IDR_SELECTION', 'EOB_SUBMITTED', 'SUBMITTED', 'DETERMINATION_RECORDED', 'CLOSED'].includes(idr)
  const idrSubmitted = ['SUBMITTED', 'DETERMINATION_RECORDED', 'CLOSED'].includes(idr)
  const idrDetermined = ['DETERMINATION_RECORDED', 'CLOSED'].includes(idr)
  const closed = handoff === 'CLOSED' || neg === 'CLOSED' || idr === 'CLOSED'

  let statusLabel = 'Dispute Registered'
  if (closed) statusLabel = 'Dispute Closed'
  else if (idr === 'DETERMINATION_RECORDED') statusLabel = 'IDR Determination Received'
  else if (idr === 'SUBMITTED') statusLabel = 'IDR Submitted'
  else if (idr === 'EOB_SUBMITTED') statusLabel = 'EOB Submitted · IDR Filing Pending'
  else if (idr === 'IDR_SELECTION') statusLabel = 'IDR Entity Selection'
  else if (['READINESS_PENDING', 'READY_FOR_AUTHORIZATION', 'ASSESSMENT_PENDING'].includes(idr)) statusLabel = 'IDR Readiness Review'
  else if (idr === 'AUTHORIZED') statusLabel = 'IDR Authorized'
  else if (neg === 'FAILED') statusLabel = 'Negotiation Ended Without Agreement'
  else if (neg === 'AGREEMENT_REACHED') statusLabel = 'Negotiation Successfully Settled'
  else if (neg === 'OPEN' || neg === 'COUNTEROFFER_PENDING') statusLabel = 'Negotiation Ongoing'
  else if (revApproved) statusLabel = 'Ready for Negotiation'
  else if (wfDone) statusLabel = 'Awaiting Evidence & Human Review'

  const steps = [
    { key: 'intake', label: 'Dispute Intake', state: 'done' },
    { key: 'assessment', label: 'Pre-IDR Assessment', state: wfDone ? 'done' : (dispute?.workflowStatus === 'FAILED' ? 'blocked' : 'current') },
    { key: 'evidence', label: 'Evidence Review', state: revApproved || negStarted ? 'done' : (wfDone ? 'current' : 'upcoming') },
    { key: 'neg_init', label: 'Negotiation Initiation', state: negStarted ? 'done' : (revApproved ? 'current' : 'upcoming') },
    { key: 'neg_offers', label: 'Offer / Counteroffer Exchange', state: negEnded ? 'done' : (negStarted ? 'current' : 'upcoming') },
    { key: 'neg_end', label: 'Negotiation End', state: negEnded ? 'done' : (hasOffers ? 'current' : 'upcoming') },
    { key: 'outcome', label: settled ? 'Settled' : (neg === 'FAILED' ? 'Unresolved' : 'Settlement OR Unresolved'), state: negEnded ? 'done' : 'upcoming' },
    { key: 'idr_init', label: 'IDR Readiness & Selection', state: settled ? 'skipped' : (idrAuthorized ? 'done' : (neg === 'FAILED' ? 'current' : 'upcoming')) },
    { key: 'idr_sub', label: 'EOB & IDR Submission', state: settled ? 'skipped' : (idrSubmitted ? 'done' : (idrAuthorized ? 'current' : 'upcoming')) },
    { key: 'idr_det', label: 'IDR Determination', state: settled ? 'skipped' : (idrDetermined ? 'done' : (idrSubmitted ? 'current' : 'upcoming')) },
    { key: 'closure', label: 'Dispute Closure', state: closed ? 'done' : ((fulfillment === 'FULFILLED' || idrDetermined) ? 'current' : 'upcoming') },
  ]

  return { statusLabel, steps, settled, closed, negStarted, negEnded, idrAuthorized, idrSubmitted, idrDetermined }
}

export const UNIFIED_LIFECYCLE_LABELS = [
  'Claims',
  'Claim Validation',
  'Adjudication',
  'Payment',
  'Remittance',
  'Provider-Initiated Dispute',
  'Pre-IDR Review',
  'Negotiation',
  'Settlement / IDR',
]

export function daysUntilDeadline(deadlineIso) {
  if (!deadlineIso) return null
  const parsed = new Date(`${String(deadlineIso).slice(0, 10)}T00:00:00Z`)
  if (Number.isNaN(parsed.getTime())) return null
  const now = new Date()
  const todayUtc = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate())
  return Math.round((parsed.getTime() - todayUtc) / 86400000)
}

export function formatDeadlineSummary(deadlineIso) {
  if (!deadlineIso) return { text: 'No deadline', tone: 'neutral', days: null }
  const days = daysUntilDeadline(deadlineIso)
  if (days === null) return { text: String(deadlineIso), tone: 'neutral', days: null }
  if (days < 0) return { text: `${deadlineIso} (${Math.abs(days)}d overdue)`, tone: 'danger', days }
  if (days <= 7) return { text: `${deadlineIso} (${days}d left)`, tone: 'info', days }
  return { text: `${deadlineIso} (${days}d left)`, tone: 'neutral', days }
}

export function buildUnifiedLifecycle(claimObj, linkedDispute, linkedCase) {
  const status = claimObj?.claim_status || claimObj?.status || ''
  const agents = claimObj?.agent_status || {}
  const hasDispute = Boolean(claimObj?.dispute_id || linkedDispute?.id)
  const negStatus = linkedCase?.negotiationStatus || 'NOT_STARTED'
  const idrStatus = linkedCase?.idrStatus || 'NOT_STARTED'
  const fulfillment = linkedCase?.settlementFulfillmentStatus || 'NOT_APPLICABLE'
  const handoff = linkedCase?.handoffStatus || ''

  const intakeDone = Boolean(status)
  const validationDone = agents['CL-01'] === 'COMPLETED' || ['VALIDATED', 'ADJUDICATED', 'PAYMENT_PROCESSED', 'REMITTANCE_GENERATED'].includes(status)
  const adjudicationDone = agents['CL-02'] === 'COMPLETED' || ['ADJUDICATED', 'PAYMENT_PROCESSED', 'REMITTANCE_GENERATED'].includes(status)
  const paymentDone = agents['CL-03'] === 'COMPLETED' || ['PAYMENT_PROCESSED', 'REMITTANCE_GENERATED'].includes(status)
  const remittanceDone = status === 'REMITTANCE_GENERATED'

  const disputeDone = hasDispute
  const negStarted = ['OPEN', 'COUNTEROFFER_PENDING', 'AGREEMENT_REACHED', 'FAILED', 'CLOSED'].includes(negStatus)
  const negDone = ['AGREEMENT_REACHED', 'FAILED', 'CLOSED'].includes(negStatus)
  const settledWithoutIdr = negStatus === 'AGREEMENT_REACHED' || fulfillment === 'FULFILLED' || (negStatus === 'CLOSED' && idrStatus === 'NOT_STARTED')
  const idrStarted = ['READINESS_PENDING', 'READY_FOR_AUTHORIZATION', 'ASSESSMENT_PENDING', 'AUTHORIZED', 'IDR_SELECTION', 'EOB_SUBMITTED', 'SUBMITTED', 'DETERMINATION_RECORDED', 'CLOSED'].includes(idrStatus)
  const idrDone = ['DETERMINATION_RECORDED', 'CLOSED'].includes(idrStatus)
  const resolved = handoff === 'CLOSED' || negStatus === 'CLOSED' || idrStatus === 'CLOSED' || fulfillment === 'FULFILLED'

  return [
    { key: 'intake', label: 'Intake', state: intakeDone ? 'done' : 'current' },
    {
      key: 'validation',
      label: 'Validation',
      state: validationDone ? 'done' : (agents['CL-01'] === 'FAILED' ? 'blocked' : (intakeDone ? 'current' : 'upcoming')),
    },
    {
      key: 'adjudication',
      label: 'Adjudication',
      state: adjudicationDone ? 'done' : (status === 'VALIDATED' ? 'current' : 'upcoming'),
    },
    {
      key: 'payment',
      label: 'Payment',
      state: paymentDone ? 'done' : (status === 'ADJUDICATED' ? 'current' : 'upcoming'),
    },
    {
      key: 'remittance',
      label: 'Remittance',
      state: remittanceDone ? 'done' : (status === 'PAYMENT_PROCESSED' ? 'current' : 'upcoming'),
    },
    {
      key: 'dispute',
      label: 'Provider Dispute',
      state: disputeDone ? 'done' : (remittanceDone ? 'optional' : 'upcoming'),
    },
    {
      key: 'negotiation',
      label: 'Negotiation',
      state: negDone ? 'done' : (negStarted || (disputeDone && linkedDispute?.workflowStatus) ? 'current' : 'upcoming'),
    },
    {
      key: 'idr',
      label: 'IDR',
      state: settledWithoutIdr ? 'skipped' : (idrDone ? 'done' : (idrStarted ? 'current' : 'upcoming')),
    },
    {
      key: 'resolution',
      label: 'Resolution',
      state: resolved ? 'done' : ((settledWithoutIdr || idrDone) ? 'current' : 'upcoming'),
    },
  ]
}

export function deriveClaimGuidance(claimObj, linkedDispute, linkedCase, linkedWorkflowReview) {
  const status = claimObj?.claim_status || claimObj?.status || ''
  const deadline = linkedCase?.deadline || linkedDispute?.deadline || null
  const deadlineDays = daysUntilDeadline(deadline)

  const urgencyFromDeadline = (basePriority) => {
    if (deadlineDays !== null && deadlineDays < 0) return 'OVERDUE'
    if (deadlineDays !== null && deadlineDays <= 7) return 'URGENT'
    return basePriority
  }

  if (linkedCase) {
    const neg = linkedCase.negotiationStatus
    const idr = linkedCase.idrStatus
    const fulfillment = linkedCase.settlementFulfillmentStatus
    if (linkedCase.handoffStatus === 'CLOSED' || neg === 'CLOSED' || idr === 'CLOSED') {
      return {
        whatIsHappening: 'Dispute case lifecycle is closed and archived.',
        whyPending: 'No outstanding actions remain.',
        requiredAction: 'Review archived record',
        ownerRole: 'All authorized roles (Read-only)',
        whatHappensNext: 'Case remains available for audit and reporting.',
        priority: 'CLOSED',
        ctaLabel: 'Open Case Summary',
        ctaTargetPage: 'Negotiation',
      }
    }
    if (idr === 'DETERMINATION_RECORDED') {
      return {
        whatIsHappening: 'IDRE determination outcome has been recorded.',
        whyPending: 'Final case closure confirmation has not been submitted yet.',
        requiredAction: 'Close dispute case',
        ownerRole: 'REVIEWER / PAYER_ADMINISTRATOR',
        whatHappensNext: 'Transitions the case to CLOSED and archives all audit records.',
        priority: urgencyFromDeadline('HIGH'),
        ctaLabel: 'Close Case in IDR',
        ctaTargetPage: 'IDR',
      }
    }
    if (idr === 'SUBMITTED') {
      return {
        whatIsHappening: 'Federal/State IDR submission was filed after human authorization.',
        whyPending: 'Awaiting certified IDRE determination outcome.',
        requiredAction: 'Record IDR outcome',
        ownerRole: 'Payer Dispute Specialist',
        whatHappensNext: 'Unlocks final case closure once IDRE determination is entered.',
        priority: urgencyFromDeadline('HIGH'),
        ctaLabel: 'Record IDR Outcome',
        ctaTargetPage: 'IDR',
      }
    }
    if (idr === 'AUTHORIZED') {
      return {
        whatIsHappening: 'Human reviewer authorized IDR submission.',
        whyPending: 'Explicit human submission confirmation and filing reference are required.',
        requiredAction: 'Submit IDR filing',
        ownerRole: 'Payer Dispute Specialist',
        whatHappensNext: 'Moves IDR state to SUBMITTED; no portal is contacted automatically.',
        priority: urgencyFromDeadline('URGENT'),
        ctaLabel: 'Open IDR Workspace',
        ctaTargetPage: 'IDR',
      }
    }
    if (idr === 'ASSESSMENT_PENDING') {
      return {
        whatIsHappening: 'Negotiation failed and case entered IDR Management.',
        whyPending: 'Human authorization gate is required before IDR filing.',
        requiredAction: 'Authorize IDR escalation',
        ownerRole: 'Payer Dispute Specialist',
        whatHappensNext: 'Unlocks human-confirmed IDR filing submission.',
        priority: urgencyFromDeadline('URGENT'),
        ctaLabel: 'Authorize IDR',
        ctaTargetPage: 'IDR',
      }
    }
    if (neg === 'AGREEMENT_REACHED' && fulfillment !== 'FULFILLED') {
      return {
        whatIsHappening: `Bilateral settlement agreed ($${linkedCase.settlementAmount || '—'}).`,
        whyPending: 'Settlement payment fulfillment reference must be recorded.',
        requiredAction: 'Mark settlement fulfilled',
        ownerRole: 'Payer Dispute Specialist',
        whatHappensNext: 'Unlocks final case closure.',
        priority: urgencyFromDeadline('HIGH'),
        ctaLabel: 'Record Fulfillment',
        ctaTargetPage: 'IDR',
      }
    }
    if (neg === 'AGREEMENT_REACHED' && fulfillment === 'FULFILLED') {
      return {
        whatIsHappening: 'Settlement fulfillment has been recorded.',
        whyPending: 'Case closure has not yet been finalized.',
        requiredAction: 'Close settled case',
        ownerRole: 'Payer Dispute Specialist',
        whatHappensNext: 'Finalizes case status as CLOSED.',
        priority: urgencyFromDeadline('NORMAL'),
        ctaLabel: 'Close Case',
        ctaTargetPage: 'Negotiation',
      }
    }
    if (neg === 'OPEN' || neg === 'COUNTEROFFER_PENDING') {
      return {
        whatIsHappening: 'Open negotiation is active between payer and provider.',
        whyPending: 'Awaiting counteroffer, communication, agreed settlement, or deadlock escalation.',
        requiredAction: 'Respond to negotiation',
        ownerRole: 'Payer Dispute Specialist',
        whatHappensNext: 'Record bilateral agreement for settlement, or escalate to IDR if negotiation ends without agreement.',
        priority: urgencyFromDeadline('HIGH'),
        ctaLabel: 'Respond',
        ctaTargetPage: 'Negotiation',
      }
    }
  }

  if (linkedDispute) {
    if (!linkedDispute.workflowId) {
      return {
        whatIsHappening: `Formal dispute ${linkedDispute.id} is registered and awaiting Pre-IDR assessment.`,
        whyPending: 'Supporting dispute documentation (EOB/ERA) has not been assessed yet.',
        requiredAction: 'Run Pre-IDR assessment',
        ownerRole: 'DISPUTE_ANALYST / PAYER_ADMINISTRATOR',
        whatHappensNext: 'Evaluates eligibility, deadlines, QPA, and evidence readiness for human review.',
        priority: urgencyFromDeadline('HIGH'),
        ctaLabel: 'Open Dispute',
        ctaTargetPage: 'Claims',
      }
    }
    const revStatus = linkedWorkflowReview?.status
    if (revStatus === 'APPROVED') {
      return {
        whatIsHappening: 'Pre-IDR assessment is complete and approved by a human reviewer.',
        whyPending: 'Open negotiation has not yet been initiated in the Dispute Workspace.',
        requiredAction: 'Initiate open negotiation',
        ownerRole: 'REVIEWER / PAYER_ADMINISTRATOR',
        whatHappensNext: 'Starts the statutory negotiation window in the Dispute Workspace.',
        priority: urgencyFromDeadline('HIGH'),
        ctaLabel: 'Open Dispute',
        ctaTargetPage: 'Disputes',
      }
    }
    if (revStatus === 'CHANGES_REQUESTED' || revStatus === 'REJECTED') {
      return {
        whatIsHappening: `Dispute review status is ${revStatus}.`,
        whyPending: 'Analyst resubmission or reviewer re-assessment is required before negotiation.',
        requiredAction: 'Review or resubmit dispute',
        ownerRole: 'DISPUTE_ANALYST / REVIEWER',
        whatHappensNext: 'Returns dispute to pending review for approval.',
        priority: urgencyFromDeadline('HIGH'),
        ctaLabel: 'Open Dispute',
        ctaTargetPage: 'Disputes',
      }
    }
    return {
      whatIsHappening: `Pre-IDR assessment (${linkedDispute.workflowStatus || 'COMPLETED'}) finished and awaits human review.`,
      whyPending: 'Human reviewer sign-off is required before opening negotiation.',
      requiredAction: 'Approve or review dispute',
      ownerRole: 'REVIEWER / PAYER_ADMINISTRATOR',
      whatHappensNext: 'Approving enables Open Negotiation and downstream Settlement or IDR.',
      priority: urgencyFromDeadline('HIGH'),
      ctaLabel: 'Open Dispute',
      ctaTargetPage: 'Disputes',
    }
  }

  if (status === 'SUBMITTED') {
    return {
      whatIsHappening: 'Claim was submitted and awaits intake validation.',
      whyPending: 'Line validation check has not completed.',
      requiredAction: 'Review claim intake',
      ownerRole: 'DISPUTE_ANALYST / PAYER_ADMINISTRATOR',
      whatHappensNext: 'Once validated, claim moves to adjudication.',
      priority: 'HIGH',
      ctaLabel: 'Review Claim',
      ctaTargetPage: 'Claims',
    }
  }
  if (status === 'VALIDATED') {
    return {
      whatIsHappening: 'Claim intake validation passed.',
      whyPending: 'Payer line-level allowed amount and member responsibility decisions are required.',
      requiredAction: 'Adjudicate claim',
      ownerRole: 'DISPUTE_ANALYST / PAYER_ADMINISTRATOR',
      whatHappensNext: 'Calculates payer liability and prepares simulated payment.',
      priority: 'HIGH',
      ctaLabel: 'Review Claim',
      ctaTargetPage: 'Claims',
    }
  }
  if (status === 'ADJUDICATED') {
    return {
      whatIsHappening: 'Claim adjudication and payer liability calculation are complete.',
      whyPending: 'Simulated payment and remittance advice have not been generated yet.',
      requiredAction: 'Process simulated payment',
      ownerRole: 'DISPUTE_ANALYST / PAYER_ADMINISTRATOR',
      whatHappensNext: 'Records simulated payment and issues remittance. No dispute is created automatically.',
      priority: 'NORMAL',
      ctaLabel: 'Review Claim',
      ctaTargetPage: 'Claims',
    }
  }
  if (status === 'REMITTANCE_GENERATED') {
    return {
      whatIsHappening: 'Claim payment (simulated) and remittance advice are complete.',
      whyPending: 'No provider dispute has been initiated. Claim lifecycle is complete unless the provider formally disputes.',
      requiredAction: 'Complete (awaiting provider)',
      ownerRole: 'Provider (External trigger)',
      whatHappensNext: 'If a provider formally initiates a dispute, it enters Dispute Intake.',
      priority: 'COMPLETED',
      ctaLabel: 'Review Claim',
      ctaTargetPage: 'Claims',
    }
  }

  return {
    whatIsHappening: `Claim is currently in ${status || 'UNKNOWN'} status.`,
    whyPending: 'Inspect workspace details for current stage requirements.',
    requiredAction: 'Inspect workspace',
    ownerRole: 'DISPUTE_ANALYST',
    whatHappensNext: 'Follow the contextual workflow stage actions.',
    priority: 'NORMAL',
    ctaLabel: 'Open Workspace',
    ctaTargetPage: 'Claims',
  }
}

const PRIORITY_RANK = {
  OVERDUE: 0,
  URGENT: 1,
  HIGH: 2,
  NORMAL: 3,
  COMPLETED: 4,
  CLOSED: 5,
}

export function buildWorkQueueItems({ claims = [], payments = [], remittances = [], disputes = [], cases = [] }) {
  const paymentByClaim = new Map(payments.map((p) => [p.claim_id, p]))
  const remitByClaim = new Map(remittances.map((r) => [r.claim_id, r]))
  const disputeByClaimRecord = new Map()
  const standaloneDisputes = []

  for (const d of disputes) {
    if (d.claimRecordId) disputeByClaimRecord.set(d.claimRecordId, d)
    else standaloneDisputes.push(d)
  }
  const caseByDispute = new Map(cases.map((c) => [c.disputeId, c]))

  const items = claims.map((claim) => {
    const linkedDispute = disputeByClaimRecord.get(claim.id) || null
    const linkedCase = linkedDispute ? (caseByDispute.get(linkedDispute.id) || null) : null
    const linkedPayment = paymentByClaim.get(claim.id) || null
    const linkedRemit = remitByClaim.get(claim.id) || null
    const guidance = deriveClaimGuidance(claim, linkedDispute, linkedCase)
    const dueDate = linkedCase?.deadline || linkedDispute?.deadline || null
    const lastUpdated = linkedCase?.handoffUpdatedAt || linkedRemit?.created_at || linkedPayment?.created_at || claim.created_at
    return {
      key: `claim-${claim.id}`,
      claimRecordId: claim.id,
      claimId: claim.claim_number,
      disputeId: linkedDispute?.id || null,
      provider: claim.provider_name,
      currentStatus: linkedCase?.handoffStatus && linkedCase.handoffStatus !== 'REGISTERED'
        ? linkedCase.handoffStatus
        : (linkedDispute ? (linkedDispute.workflowStatus ? `DISPUTE · ${linkedDispute.workflowStatus}` : 'DISPUTE_INITIATED') : claim.status),
      rawClaimStatus: claim.status,
      priority: guidance.priority,
      pendingAction: guidance.requiredAction,
      ownerRole: guidance.ownerRole,
      dueDate,
      dueSummary: formatDeadlineSummary(dueDate),
      lastUpdated,
      actionLabel: guidance.ctaLabel,
      targetPage: guidance.ctaTargetPage,
      disputeObj: linkedDispute,
      caseObj: linkedCase,
    }
  })

  for (const d of standaloneDisputes) {
    const linkedCase = caseByDispute.get(d.id) || null
    const guidance = deriveClaimGuidance(null, d, linkedCase)
    const dueDate = linkedCase?.deadline || d.deadline || null
    items.push({
      key: `dispute-${d.id}`,
      claimRecordId: null,
      claimId: d.claimId || d.id,
      disputeId: d.id,
      provider: d.provider || '—',
      currentStatus: linkedCase?.handoffStatus || d.workflowStatus || d.status,
      rawClaimStatus: null,
      priority: guidance.priority,
      pendingAction: guidance.requiredAction,
      ownerRole: guidance.ownerRole,
      dueDate,
      dueSummary: formatDeadlineSummary(dueDate),
      lastUpdated: linkedCase?.handoffUpdatedAt || d.receivedDate || null,
      actionLabel: guidance.ctaLabel,
      targetPage: guidance.ctaTargetPage === 'Claims' ? 'Disputes' : guidance.ctaTargetPage,
      disputeObj: d,
      caseObj: linkedCase,
    })
  }

  items.sort((a, b) => {
    const rankDiff = (PRIORITY_RANK[a.priority] ?? 9) - (PRIORITY_RANK[b.priority] ?? 9)
    if (rankDiff !== 0) return rankDiff
    const da = a.dueSummary.days ?? 99999
    const db = b.dueSummary.days ?? 99999
    if (da !== db) return da - db
    return String(b.lastUpdated || '').localeCompare(String(a.lastUpdated || ''))
  })

  return items
}

export function buildRecentActivities({ claims = [], payments = [], remittances = [], disputes = [], cases = [] }) {
  const activities = []
  for (const c of claims) {
    activities.push({
      id: `clm-${c.id}`,
      timestamp: c.created_at,
      title: `Claim ${c.claim_number} (${c.status})`,
      detail: `${c.provider_name} · $${c.total_billed}`,
      claimRecordId: c.id,
      disputeId: null,
      targetPage: 'Claims',
    })
  }
  for (const p of payments) {
    activities.push({
      id: `pay-${p.id}`,
      timestamp: p.created_at,
      title: `Simulated payment ${p.reference}`,
      detail: `Claim ${p.claim_number} · $${p.amount}`,
      claimRecordId: p.claim_id,
      disputeId: null,
      targetPage: 'Claims',
    })
  }
  for (const r of remittances) {
    activities.push({
      id: `rem-${r.id}`,
      timestamp: r.created_at,
      title: `Remittance generated for ${r.claim_number}`,
      detail: 'SIMULATED_835_SUMMARY',
      claimRecordId: r.claim_id,
      disputeId: null,
      targetPage: 'Claims',
    })
  }
  for (const cs of cases) {
    activities.push({
      id: `case-${cs.disputeId}`,
      timestamp: cs.handoffUpdatedAt || cs.receivedDate,
      title: `Case ${cs.disputeId} (${cs.handoffStatus})`,
      detail: `Claim ${cs.claimId} · Negotiation: ${cs.negotiationStatus}`,
      claimRecordId: cs.claimRecordId,
      disputeId: cs.disputeId,
      targetPage: 'Negotiation',
    })
  }
  for (const d of disputes) {
    if (!cases.some((c) => c.disputeId === d.id)) {
      activities.push({
        id: `disp-${d.id}`,
        timestamp: d.receivedDate,
        title: `Dispute ${d.id} registered`,
        detail: `Claim ${d.claimId} · Workflow: ${d.workflowStatus || 'Pending'}`,
        claimRecordId: d.claimRecordId,
        disputeId: d.id,
        targetPage: 'Disputes',
      })
    }
  }
  return activities
    .filter((a) => a.timestamp)
    .sort((a, b) => String(b.timestamp).localeCompare(String(a.timestamp)))
    .slice(0, 8)
}

export function formatShortTimestamp(iso) {
  if (!iso) return '—'
  const str = String(iso)
  if (/^\d{4}-\d{2}-\d{2}$/.test(str)) return str
  const dt = new Date(str)
  if (Number.isNaN(dt.getTime())) return str
  return dt.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })
}
