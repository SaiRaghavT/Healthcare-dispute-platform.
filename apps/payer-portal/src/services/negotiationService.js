export async function submitOffer(dispute, amount, type) {
  const safeAmount = Number(amount)
  if (!Number.isFinite(safeAmount) || safeAmount < 0) {
    throw new Error('Offer amount must be a valid non-negative number.')
  }
  const submittedAt = new Date().toISOString()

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
      counterOffers: [...(dispute.negotiation?.counterOffers ?? []), { amount: safeAmount, by: 'Payer', date: submittedAt.slice(0, 10), submittedAt }],
    },
  }
}

export async function acceptOffer(dispute) {
  const settlementAmount = Number(dispute.negotiation?.providerOffer)
  if (!Number.isFinite(settlementAmount) || settlementAmount < 0) {
    throw new Error('Cannot accept an invalid provider offer.')
  }
  return {
    ...dispute,
    status: 'Resolved',
    currentStage: 'CRM Follow-up',
    settlementAmount,
    negotiation: {
      ...dispute.negotiation,
      status: 'Agreement reached',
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
      paymentStatus: 'Not required',
    },
    auditHistory: [{ date: new Date().toISOString().slice(0, 10), action: `Settlement recorded: $${settlementAmount.toFixed(2)}`, user: 'Brendan Pierce' }, ...dispute.auditHistory],
  }
}

export async function rejectOffer(dispute) {
  return {
    ...dispute,
    negotiation: {
      ...dispute.negotiation,
      status: 'Offer rejected; negotiation continues',
      providerOfferSubmission: dispute.negotiation?.providerOfferSubmission?.submittedAt
        ? { ...dispute.negotiation.providerOfferSubmission, reviewedAt: dispute.negotiation.providerOfferSubmission.reviewedAt || new Date().toISOString() }
        : dispute.negotiation?.providerOfferSubmission,
      notes: [...(dispute.negotiation?.notes ?? []), `Offer rejected for ${dispute.id}; negotiation remains open.`],
    },
  }
}
