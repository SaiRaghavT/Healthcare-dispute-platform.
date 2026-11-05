export const DISPUTE_STAGES = [
  'Dispute Intake',
  'Pre-IDR Review',
  'Open Negotiation',
  'IDR Management',
  'Payment & Closure',
]

const REQUIRED_INTAKE_FIELDS = [
  ['claimId', 'Claim ID'],
  ['provider', 'Provider'],
  ['member', 'Member'],
  ['serviceDate', 'Service date'],
  ['receivedDate', 'Received date'],
  ['assignedUser', 'Assigned owner'],
  ['deadline', 'Due date'],
]

function normalized(value) {
  return String(value ?? '').trim().toLowerCase()
}

export function getMissingIntakeFields(dispute) {
  if (!dispute) return REQUIRED_INTAKE_FIELDS.map(([, label]) => label).concat('Amount in dispute')
  const missing = REQUIRED_INTAKE_FIELDS
    .filter(([field]) => !normalized(dispute[field]))
    .map(([, label]) => label)
  if (dispute.amount === '' || dispute.amount === null || dispute.amount === undefined ||
      !Number.isFinite(Number(dispute.amount)) || Number(dispute.amount) < 0) {
    missing.push('Amount in dispute')
  }
  return missing
}

export function getAmountInDispute(dispute) {
  const amount = dispute?.eligibility?.amountInDispute ?? dispute?.amount
  const numericAmount = Number(amount)
  return amount !== '' && amount !== null && amount !== undefined && Number.isFinite(numericAmount)
    ? numericAmount
    : null
}

export function getMissingClaimReviewFields(dispute) {
  const missing = []
  for (const [field, label] of [
    ['claimType', 'Claim type'],
    ['serviceDate', 'Service date'],
    ['placeOfService', 'Place of service'],
  ]) {
    if (!String(dispute?.claim?.[field] ?? '').trim()) missing.push(label)
  }
  for (const [field, label] of [
    ['billedAmount', 'Billed amount'],
    ['allowedAmount', 'Allowed amount'],
    ['paidAmount', 'Payer-paid amount'],
    ['memberResponsibility', 'Member responsibility'],
    ['adjustments', 'Adjustments'],
  ]) {
    const value = dispute?.claim?.[field] ?? dispute?.[field]
    if (value === '' || value === null || value === undefined || !Number.isFinite(Number(value)) || Number(value) < 0) {
      missing.push(label)
    }
  }
  if (getAmountInDispute(dispute) === null || getAmountInDispute(dispute) < 0) missing.push('Amount in dispute')
  return missing
}

export function findDuplicateDisputes(candidate, disputes) {
  const fields = ['claimId', 'provider', 'member', 'serviceDate']
  if (!fields.every((field) => normalized(candidate?.[field]))) return []
  return disputes.filter((dispute) => (
    dispute.id !== candidate.id &&
    fields.every((field) => normalized(dispute[field]) === normalized(candidate[field]))
  ))
}

export function getDaysRemaining(dateValue, now = new Date()) {
  if (!dateValue) return null
  const due = new Date(`${dateValue}T00:00:00`)
  if (Number.isNaN(due.getTime())) return null
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  return Math.ceil((due.getTime() - today.getTime()) / 86400000)
}

export function getDisputeNextAction(dispute) {
  if (!dispute) return 'Open the dispute'
  if (getMissingIntakeFields(dispute).length) return 'Complete missing intake information'
  if (dispute.status === 'Resolved') return 'Review CRM follow-up'
  if (dispute.currentStage === 'Pre-IDR Review') {
    if (getMissingClaimReviewFields(dispute).length) return 'Complete claim and adjudication details'
    if (!dispute.claimReviewComplete) return 'Review claim and adjudication'
    if (dispute.eligibility?.decision === 'Needs more information') return 'Collect requested eligibility information'
    if (dispute.eligibility?.decision === 'Not eligible') return 'Review the eligibility decision'
    if (dispute.eligibility?.decision !== 'Eligible') return 'Complete eligibility and QPA review'
    return 'Confirm eligibility and start negotiation'
  }
  if (dispute.currentStage === 'Open Negotiation') return 'Review offers and respond before the deadline'
  if (dispute.currentStage === 'IDR Management') {
    if (dispute.idr?.submissionStatus !== 'Submitted') return 'Complete IDR readiness and submit'
    if (dispute.idr?.determination !== 'Determination recorded') return 'Track IDR and record determination'
    return 'Review determination and record payment'
  }
  if (dispute.currentStage === 'Payment & Closure') {
    return dispute.idr?.paymentStatus === 'Paid' ? 'Review closure checklist and close dispute' : 'Record settlement or determination payment'
  }
  return 'Review dispute'
}

export function getIdrReadiness(dispute) {
  const missing = []
  if (!dispute?.claimReviewComplete || getMissingClaimReviewFields(dispute).length) {
    missing.push({ label: 'Claim and service details', path: `/disputes/${dispute?.id ?? ''}?section=claim` })
  }
  if (dispute?.eligibility?.decision !== 'Eligible') {
    missing.push({ label: 'Eligible Pre-IDR decision', path: `/disputes/${dispute?.id ?? ''}?section=eligibility` })
  }
  if (dispute?.negotiation?.status !== 'No agreement reached') {
    missing.push({ label: 'Negotiation closed without agreement', path: '/negotiation' })
  }
  if (!(Number(dispute?.negotiation?.payerOffer) > 0)) {
    missing.push({ label: 'Payer offer in negotiation history', path: '/negotiation' })
  }
  if (!(Number(dispute?.negotiation?.providerOffer) > 0)) {
    missing.push({ label: 'Provider offer in negotiation history', path: '/negotiation' })
  }
  if (!dispute?.idr?.checklist?.length || dispute.idr.checklist.some((item) => !item.done)) {
    missing.push({ label: 'All IDR readiness checklist items', path: '#idr-checklist' })
  }
  const requiredDocuments = dispute?.idr?.requiredDocuments ?? []
  const caseDocuments = dispute?.documents ?? []
  const normalizeDocumentText = (value) => String(value ?? '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim()
  if (requiredDocuments.length) {
    for (const required of requiredDocuments) {
      const requiredText = normalizeDocumentText(required)
      const available = caseDocuments.some((document) => (
        ['Ready', 'Submitted'].includes(document.status) &&
        normalizeDocumentText(`${document.name} ${document.type}`).includes(requiredText)
      ))
      if (!available) {
        missing.push({ label: `Required document: ${required}`, path: `/documents?case=${encodeURIComponent(dispute?.id ?? '')}` })
      }
    }
  } else if (!caseDocuments.some((document) => ['Ready', 'Submitted'].includes(document.status))) {
    missing.push({ label: 'At least one required supporting document marked Ready', path: `/documents?case=${encodeURIComponent(dispute?.id ?? '')}` })
  }
  if (getMissingIntakeFields(dispute).length) {
    missing.push({ label: 'Complete required intake fields', path: `/disputes/${dispute?.id ?? ''}` })
  }
  return { ready: missing.length === 0, missing }
}

export function createAuditEntry(action, user = 'Brendan Pierce', timestamp = new Date().toISOString()) {
  return {
    date: timestamp.slice(0, 10),
    timestamp,
    action,
    user,
  }
}
