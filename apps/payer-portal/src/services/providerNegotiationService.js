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
  }
}

export async function submitProviderCounteroffer(dispute, amount, submittedAt = new Date().toISOString()) {
  if (!dispute?.id || !dispute.negotiation) {
    throw new Error('A valid dispute negotiation is required to submit a provider counteroffer.')
  }
  return providerOfferEvent(dispute, amount, submittedAt)
}

export async function simulateMockProviderCounteroffer(dispute) {
  const scriptedOffers = mockProviderOffers[dispute.id]
  if (!scriptedOffers?.length) {
    throw new Error(`No mock provider counteroffer is configured for ${dispute.id}.`)
  }
  const existingProviderOffers = (dispute.negotiation.counterOffers ?? []).filter((offer) => offer.source === 'mock-provider-event').length
  const amount = scriptedOffers[Math.min(existingProviderOffers, scriptedOffers.length - 1)]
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
  }
}
