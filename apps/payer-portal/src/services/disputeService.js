import { mockDisputes } from '../data/mockData'
import { findDuplicateDisputes, getAmountInDispute, getMissingIntakeFields } from './workflowService'

const STORAGE_KEY = 'payer-portal-demo-disputes'

function mergeSavedDispute(saved) {
  const defaults = mockDisputes.find((item) => item.id === saved.id)
  if (!defaults) return saved
  const merged = { ...defaults, ...saved }
  for (const key of ['claim', 'memberInfo', 'providerInfo', 'eligibility', 'negotiation', 'idr', 'closure']) {
    merged[key] = { ...defaults[key], ...saved[key] }
  }
  for (const key of ['tasks', 'documents', 'communications']) {
    const savedItems = saved[key] ?? []
    const savedIds = new Set(savedItems.map((item) => item.id ?? item.name ?? item.subject))
    merged[key] = [...savedItems, ...(defaults[key] ?? []).filter((item) => !savedIds.has(item.id ?? item.name ?? item.subject))]
  }
  if (merged.status === 'Needs More Info') merged.status = 'Needs information'
  return merged
}

export async function getDisputes() {
  const saved = localStorage.getItem(STORAGE_KEY)
  if (!saved) {
    return structuredClone(mockDisputes)
  }

  const parsed = JSON.parse(saved)
  if (!Array.isArray(parsed) || parsed.some((item) => !item || typeof item.id !== 'string')) {
    throw new Error('Saved demo dispute data is invalid. Reset the demo data to continue.')
  }
  return parsed.map(mergeSavedDispute)
}

export async function saveDisputes(disputes) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(disputes))
  return disputes
}

export async function resetDisputes() {
  localStorage.removeItem(STORAGE_KEY)
  return structuredClone(mockDisputes)
}

export async function updateDispute(disputeId, updater) {
  const current = await getDisputes()
  const index = current.findIndex((item) => item.id === disputeId)
  if (index === -1) {
    throw new Error(`Dispute ${disputeId} was not found.`)
  }

  const updated = updater(current[index])
  current[index] = updated
  await saveDisputes(current)
  return updated
}

export function createMockIntakeDispute(input, disputes) {
  const candidate = {
    id: `PD-${crypto.randomUUID().slice(0, 8).toUpperCase()}`,
    claimId: input.claimId.trim(),
    provider: input.provider.trim(),
    member: input.member.trim(),
    serviceDate: input.serviceDate,
    receivedDate: input.receivedDate,
  }
  const duplicates = findDuplicateDisputes(candidate, disputes)
  if (duplicates.length) return { duplicates, dispute: null }

  const template = structuredClone(mockDisputes[0])
  const amount = input.amount === '' ? '' : Number(input.amount)
  const billedAmount = input.billedAmount === '' ? '' : Number(input.billedAmount)
  const allowedAmount = input.allowedAmount === '' ? '' : Number(input.allowedAmount)
  const paidAmount = input.paidAmount === '' ? '' : Number(input.paidAmount)
  const adjustments = input.adjustments === '' ? '' : Number(input.adjustments)
  const memberResponsibility = input.memberResponsibility === '' ? '' : Number(input.memberResponsibility)
  const missing = getMissingIntakeFields({
    ...candidate,
    amount,
    assignedUser: input.assignedUser,
    deadline: input.deadline,
  })
  const intakeDispute = {
    ...template,
    ...candidate,
    reason: input.reason.trim() || 'New dispute intake',
    amount,
    currentStage: missing.length ? 'Dispute Intake' : 'Pre-IDR Review',
    status: missing.length ? 'Needs information' : 'Pending',
    deadline: input.deadline,
    assignedUser: input.assignedUser,
    priority: input.priority,
    claimType: input.claimType.trim(),
    pos: input.placeOfService.trim(),
    billedAmount,
    allowedAmount,
    paidAmount,
    adjustments,
    memberResponsibility,
    claimReviewComplete: false,
    providerInfo: { name: candidate.provider, taxId: '', npi: '', specialty: '', address: '' },
    memberInfo: { name: candidate.member, memberId: '', plan: '', coveragePeriod: '', payer: 'BlueCross Payer Network' },
    claim: {
      claimType: input.claimType.trim(),
      serviceDate: input.serviceDate,
      placeOfService: input.placeOfService.trim(),
      billedAmount,
      allowedAmount,
      paidAmount,
      adjustments,
      memberResponsibility,
      diagnosisCodes: [],
    },
    serviceLines: [],
    eligibility: {
      status: 'Needs review',
      checklist: [
        { label: 'Member active on date of service', done: false },
        { label: 'Network status confirmed', done: false },
        { label: 'Benefit eligibility reviewed', done: false },
        { label: 'QPA comparison completed', done: false },
      ],
      reviewFindings: 'Eligibility review has not started.',
      qpaAmount: allowedAmount,
      billedAmount,
      paidAmount,
      amountInDispute: amount,
      notes: '',
      decision: '',
      reviewNotes: '',
    },
    negotiation: {
      startDate: '',
      endDate: '',
      initialOffer: 0,
      providerOffer: 0,
      payerOffer: 0,
      counterOffers: [],
      status: 'Not started',
      deadline: '',
      notes: [],
    },
    idr: {
      status: 'Not started',
      initiationDeadline: '',
      submissionStatus: 'Not started',
      selectedEntity: 'Mock IDR Reviewer - National Dispute Center',
      checklist: [
        { label: 'Eligibility packet complete', done: false },
        { label: 'Claim documentation attached', done: false },
        { label: 'Provider response included', done: false },
      ],
      requiredDocuments: ['Claim record', 'Eligibility packet', 'Negotiation history'],
      determination: 'Pending',
      finalAmount: 0,
      paymentStatus: 'Not started',
      determinationDate: '',
      determinationDetails: '',
      determinationDocument: '',
      paymentDueDate: '',
    },
    documents: [],
    tasks: [],
    communications: [],
    auditHistory: [{ date: new Date().toISOString().slice(0, 10), action: 'Dispute intake created', user: 'Brendan Pierce' }],
  }
  return { dispute: intakeDispute, duplicates: [] }
}

export function exportDisputesCsv(rows) {
  const headers = ['Case ID', 'Claim ID', 'Provider', 'Member', 'Service date', 'Amount in dispute', 'Reason', 'Current stage', 'Status', 'Deadline', 'Assigned user']
  const csvRows = rows.map((row) => [
    row.id,
    row.claimId,
    row.provider,
    row.member,
    row.serviceDate,
    getAmountInDispute(row),
    row.reason,
    row.currentStage,
    row.status,
    row.deadline,
    row.assignedUser,
  ])

  const csvContent = [headers, ...csvRows]
    .map((line) => line.map((cell) => `"${String(cell ?? '').replace(/"/g, '""')}"`).join(','))
    .join('\n')

  return csvContent
}
