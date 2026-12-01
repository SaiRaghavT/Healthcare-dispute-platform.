import { createAuditEntry } from './workflowService'

function providerOfferEvent(dispute, amount, submittedAt) {
  const safeAmount = Number(amount)
  if (!Number.isFinite(safeAmount) || safeAmount < 0) {
    throw new Error('Provider counteroffer must be a valid non-negative amount.')
  }
  const timestamp = new Date(submittedAt)
  if (!Number.isFinite(timestamp.getTime())) {
    throw new Error('Provider counteroffer submission time is invalid.')
  }

  const event = {
    id: `provider-${dispute.id}-${crypto.randomUUID()}`,
    amount: safeAmount,
    by: 'Provider',
    status: 'Received',
    submittedBy: 'Provider',
    date: timestamp.toISOString().slice(0, 10),
    submittedAt: timestamp.toISOString(),
    source: 'provider-submission',
  }

  return {
    ...dispute,
    negotiation: {
      ...dispute.negotiation,
      providerOffer: safeAmount,
      providerOfferSubmission: {
        id: event.id,
        submittedAt: event.submittedAt,
        submittedBy: 'Provider',
        reviewedAt: null,
      },
      counterOffers: [...(dispute.negotiation.counterOffers ?? []), event],
      status: 'Provider counteroffer received',
    },
    auditHistory: [createAuditEntry(`Provider counteroffer received: $${safeAmount.toFixed(2)}`, 'Provider', timestamp.toISOString()), ...(dispute.auditHistory ?? [])],
  }
}

export async function submitProviderCounteroffer(dispute, amount, submittedAt = new Date().toISOString()) {
  if (!dispute?.id || !dispute.negotiation || dispute.currentStage !== 'Open Negotiation') {
    throw new Error('A valid dispute negotiation is required to submit a provider counteroffer.')
  }
  return providerOfferEvent(dispute, amount, submittedAt)
}

export function markProviderCounterofferReviewed(dispute, reviewedAt = new Date().toISOString()) {
  const submission = dispute.negotiation.providerOfferSubmission
  if (!submission?.submittedAt || submission.reviewedAt) return dispute
  return {
    ...dispute,
    negotiation: {
      ...dispute.negotiation,
      providerOfferSubmission: { ...submission, reviewedAt },
    },
    auditHistory: [createAuditEntry('Provider counteroffer reviewed', 'Brendan Pierce', reviewedAt), ...(dispute.auditHistory ?? [])],
  }
}
