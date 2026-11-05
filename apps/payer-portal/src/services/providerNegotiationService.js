import { createAuditEntry, getAmountInDispute } from './workflowService'

const mockProviderOffers = {
  'PD-2048': [1485, 1525],
  'PD-2019': [2440, 2490],
  'PD-1988': [1875, 1925],
}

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
    source: 'mock-provider-event',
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

export async function simulateMockProviderCounteroffer(dispute) {
  const scriptedOffers = mockProviderOffers[dispute.id]
  const existingProviderOffers = (dispute.negotiation.counterOffers ?? []).filter((offer) => offer.source === 'mock-provider-event').length
  let amount
  if (scriptedOffers?.length) {
    amount = scriptedOffers[existingProviderOffers]
  } else {
    const baseAmount = Number(dispute.negotiation.payerOffer) || getAmountInDispute(dispute)
    if (!Number.isFinite(baseAmount) || baseAmount <= 0) {
      throw new Error('Submit a payer offer or complete the amount-in-dispute field before simulating a provider counteroffer.')
    }
    amount = Math.round(baseAmount * (1.15 + existingProviderOffers * 0.05) * 100) / 100
  }
  if (amount === undefined) {
    throw new Error(`No next mock provider counteroffer is available for ${dispute.id}.`)
  }
  return submitProviderCounteroffer(dispute, amount)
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
