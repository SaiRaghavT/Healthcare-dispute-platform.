import { createAuditEntry, getIdrReadiness } from './workflowService'

export async function prepareIdrSubmission(dispute) {
  if (dispute.currentStage !== 'IDR Management') {
    throw new Error('Prepare an IDR packet only after negotiation has ended without agreement.')
  }
  if (dispute.idr?.submissionStatus === 'Submitted' || dispute.idr?.determination === 'Determination recorded') {
    throw new Error('This IDR packet has already been submitted and cannot be prepared again.')
  }
  const readiness = getIdrReadiness(dispute)
  if (!readiness.ready) {
    throw new Error(`Submission incomplete: ${readiness.missing.map((item) => item.label).join('; ')}`)
  }
  return {
    ...dispute,
    idr: {
      ...dispute.idr,
      status: 'Ready to submit',
      submissionStatus: 'Ready',
      submissionHistory: [...(dispute.idr.submissionHistory ?? []), { date: new Date().toISOString(), event: 'Submission packet prepared locally' }],
    },
  }
}

export async function submitIdr(dispute, submissionReference) {
  if (dispute.currentStage !== 'IDR Management') {
    throw new Error('Submit an IDR packet only from IDR management.')
  }
  if (dispute.idr?.submissionStatus !== 'Ready') {
    throw new Error('Prepare the IDR submission packet before submitting it.')
  }
  if (typeof submissionReference !== 'string' || !submissionReference.trim()) {
    throw new Error('Enter the external IDR submission reference.')
  }
  const readiness = getIdrReadiness(dispute)
  if (!readiness.ready) {
    throw new Error(`Submission incomplete: ${readiness.missing.map((item) => item.label).join('; ')}`)
  }
  const timestamp = new Date().toISOString()
  return {
    ...dispute,
    currentStage: 'IDR Management',
    status: 'Awaiting Determination',
    idr: {
      ...dispute.idr,
      status: 'Submitted',
      submissionStatus: 'Submitted',
      submissionReference: submissionReference.trim(),
      determination: 'Awaiting external determination',
      paymentStatus: 'Not started',
      submissionHistory: [...(dispute.idr.submissionHistory ?? []), { date: timestamp, event: 'External submission recorded by user' }],
    },
    auditHistory: [createAuditEntry('IDR submission recorded', 'Brendan Pierce', timestamp), ...(dispute.auditHistory ?? [])],
  }
}

export async function recordIdrDetermination(dispute, { amount, details, documentName, paymentDueDate }) {
  const finalAmount = Number(amount)
  if (!Number.isFinite(finalAmount) || finalAmount < 0) {
    throw new Error('Determination amount must be a valid non-negative number.')
  }
  if (!details?.trim()) throw new Error('Enter the determination decision details.')
  if (!documentName?.trim()) throw new Error('Enter the supporting determination document name.')
  if (paymentDueDate && Number.isNaN(new Date(`${paymentDueDate}T00:00:00`).getTime())) {
    throw new Error('Enter a valid payment due date.')
  }
  if (dispute.currentStage !== 'IDR Management' || dispute.idr?.submissionStatus !== 'Submitted') {
    throw new Error('Record a determination only after an external submission has been recorded.')
  }
  if (dispute.idr?.determination === 'Determination recorded') {
    throw new Error('A determination has already been recorded for this IDR.')
  }

  const timestamp = new Date().toISOString()
  const name = documentName.trim()
  const document = { name, type: 'IDR determination', caseId: dispute.id, uploadedDate: timestamp.slice(0, 10), uploadedBy: 'Brendan Pierce', status: 'Ready' }
  return {
    ...dispute,
    currentStage: 'Payment & Closure',
    status: 'Payment Pending',
    idr: {
      ...dispute.idr,
      status: 'Determination received',
      determination: 'Determination recorded',
      determinationDate: timestamp,
      determinationDetails: details.trim(),
      determinationDocument: name,
      paymentDueDate: paymentDueDate || '',
      finalAmount,
      paymentStatus: 'Pending',
      submissionHistory: [...(dispute.idr.submissionHistory ?? []), { date: timestamp, event: 'User-recorded determination; payment pending' }],
    },
    documents: [...(dispute.documents ?? []).filter((item) => item.name !== name), document],
    auditHistory: [createAuditEntry(`IDR determination recorded: $${finalAmount.toFixed(2)}`, 'Brendan Pierce', timestamp), ...(dispute.auditHistory ?? [])],
  }
}

export function recordPayment(dispute) {
  if (dispute.currentStage !== 'Payment & Closure') {
    throw new Error('Record payment only after an agreement or IDR determination moves the case to payment & closure.')
  }
  const hasDetermination = dispute.idr?.determination === 'Determination recorded'
  const hasAgreement = dispute.negotiation?.status === 'Agreement reached' && Number(dispute.settlementAmount) > 0
  if (!hasDetermination && !hasAgreement) {
    throw new Error('Record an IDR determination or negotiated settlement before recording payment.')
  }
  if (dispute.idr?.paymentStatus === 'Paid') throw new Error('Payment has already been recorded.')

  const timestamp = new Date().toISOString()
  const amount = hasAgreement ? Number(dispute.settlementAmount) : Number(dispute.idr.finalAmount)
  return {
    ...dispute,
    currentStage: 'Payment & Closure',
    status: 'Ready to Close',
    idr: { ...dispute.idr, paymentStatus: 'Paid', paymentRecordedAt: timestamp },
    auditHistory: [createAuditEntry(`Payment recorded: $${amount.toFixed(2)}`, 'Brendan Pierce', timestamp), ...(dispute.auditHistory ?? [])],
  }
}

export function closeDispute(dispute) {
  if (dispute.status === 'Resolved') throw new Error('This dispute is already closed.')
  if (dispute.currentStage !== 'Payment & Closure' || dispute.idr?.paymentStatus !== 'Paid') {
    throw new Error('Complete payment before closing this dispute.')
  }
  const hasDetermination = dispute.idr?.determination === 'Determination recorded' &&
    Boolean(dispute.idr.determinationDetails?.trim() && dispute.idr.determinationDocument?.trim())
  const hasAgreement = dispute.negotiation?.status === 'Agreement reached' &&
    Number(dispute.settlementAmount) > 0 &&
    Boolean(dispute.settlementDocument?.trim())
  if (!hasDetermination && !hasAgreement) {
    throw new Error('A documented determination or settlement is required before closure.')
  }

  const timestamp = new Date().toISOString()
  return {
    ...dispute,
    status: 'Resolved',
    closedAt: timestamp,
    idr: dispute.idr?.determination === 'Determination recorded'
      ? { ...dispute.idr, status: 'Completed' }
      : dispute.idr,
    auditHistory: [createAuditEntry('Dispute explicitly closed after closure validation', 'Brendan Pierce', timestamp), ...(dispute.auditHistory ?? [])],
  }
}
