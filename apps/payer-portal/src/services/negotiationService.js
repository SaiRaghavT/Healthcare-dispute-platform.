import { createAuditEntry } from './workflowService'

export async function submitOffer(dispute, amount, type) {
  if (dispute.currentStage !== 'Open Negotiation' || dispute.eligibility?.decision !== 'Eligible') {
    throw new Error('Payer offers can only be submitted during an eligible open negotiation.')
  }
  const safeAmount = Number(amount)
  if (!Number.isFinite(safeAmount) || safeAmount <= 0) {
    throw new Error('Offer amount must be a valid amount greater than zero.')
  }
  const submittedAt = new Date().toISOString()
  const action = `${type === 'counter' ? 'Payer counteroffer' : 'Payer offer'} submitted: $${safeAmount.toFixed(2)}`

  return {
    ...dispute,
    negotiation: {
      ...dispute.negotiation,
      payerOffer: safeAmount,
      status: type === 'counter' ? 'Counteroffer submitted' : 'Offer submitted',
      notes: [...(dispute.negotiation?.notes ?? []), `${type === 'counter' ? 'Counteroffer' : 'Payer offer'} submitted for ${dispute.id} at $${safeAmount.toFixed(2)}.`],
      providerOfferSubmission: dispute.negotiation?.providerOfferSubmission?.submittedAt
        ? { ...dispute.negotiation.providerOfferSubmission, reviewedAt: submittedAt }
        : dispute.negotiation?.providerOfferSubmission,
      counterOffers: [...(dispute.negotiation?.counterOffers ?? []), { amount: safeAmount, by: 'Payer', date: submittedAt.slice(0, 10), submittedAt, status: 'Submitted' }],
    },
    auditHistory: [createAuditEntry(action), ...(dispute.auditHistory ?? [])],
  }
}

export async function acceptOffer(dispute) {
  if (dispute.currentStage !== 'Open Negotiation') {
    throw new Error('A provider offer can only be accepted during open negotiation.')
  }
  const settlementAmount = Number(dispute.negotiation?.providerOffer)
  if (!Number.isFinite(settlementAmount) || settlementAmount <= 0) {
    throw new Error('Cannot accept an invalid provider offer.')
  }
  const submittedAt = new Date().toISOString()
  return {
    ...dispute,
    status: 'Payment Pending',
    currentStage: 'Payment & Closure',
    settlementAmount,
    settlementDocument: dispute.settlementDocument || 'mock-settlement-confirmation.pdf',
    negotiation: {
      ...dispute.negotiation,
      status: 'Agreement reached',
      agreementDate: submittedAt,
      providerOfferSubmission: dispute.negotiation?.providerOfferSubmission?.submittedAt
        ? { ...dispute.negotiation.providerOfferSubmission, reviewedAt: dispute.negotiation.providerOfferSubmission.reviewedAt || new Date().toISOString() }
        : dispute.negotiation?.providerOfferSubmission,
      notes: [...(dispute.negotiation?.notes ?? []), `Agreement accepted for ${dispute.id}.`],
    },
    idr: {
      ...dispute.idr,
      status: 'Not required',
      submissionStatus: 'Not required',
      determination: 'Not required',
      paymentStatus: 'Pending',
    },
    documents: dispute.documents.some((document) => document.name === (dispute.settlementDocument || 'mock-settlement-confirmation.pdf'))
      ? dispute.documents
      : [...dispute.documents, { name: dispute.settlementDocument || 'mock-settlement-confirmation.pdf', type: 'Settlement', caseId: dispute.id, uploadedDate: submittedAt.slice(0, 10), uploadedBy: 'Brendan Pierce', status: 'Ready' }],
    auditHistory: [createAuditEntry(`Provider offer accepted; settlement pending: $${settlementAmount.toFixed(2)}`, 'Brendan Pierce', submittedAt), ...(dispute.auditHistory ?? [])],
  }
}

export async function rejectOffer(dispute) {
  if (dispute.currentStage !== 'Open Negotiation') {
    throw new Error('A provider offer can only be rejected during open negotiation.')
  }
  const submittedAt = new Date().toISOString()
  return {
    ...dispute,
    negotiation: {
      ...dispute.negotiation,
      status: 'Offer rejected; negotiation continues',
      providerOfferSubmission: dispute.negotiation?.providerOfferSubmission?.submittedAt
        ? { ...dispute.negotiation.providerOfferSubmission, reviewedAt: dispute.negotiation.providerOfferSubmission.reviewedAt || submittedAt }
        : dispute.negotiation?.providerOfferSubmission,
      notes: [...(dispute.negotiation?.notes ?? []), `Offer rejected for ${dispute.id}; negotiation remains open.`],
    },
    auditHistory: [createAuditEntry(`Provider offer rejected: $${Number(dispute.negotiation?.providerOffer ?? 0).toFixed(2)}`, 'Brendan Pierce', submittedAt), ...(dispute.auditHistory ?? [])],
  }
}
