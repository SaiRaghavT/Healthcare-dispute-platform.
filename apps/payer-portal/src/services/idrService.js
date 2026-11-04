export async function prepareIdrSubmission(dispute) {
  if (dispute.idr?.submissionStatus === 'Submitted' || dispute.idr?.determination === 'Determination recorded') {
    throw new Error('This IDR packet has already been submitted and cannot be prepared again.')
  }
  if (!dispute.idr?.checklist?.length || dispute.idr.checklist.some((item) => !item.done)) {
    throw new Error('Complete every IDR submission checklist item before preparing the submission.')
  }
  return {
    ...dispute,
    idr: {
      ...dispute.idr,
      status: 'Ready for submission',
      submissionStatus: 'Ready',
      submissionHistory: [...(dispute.idr.submissionHistory ?? []), { date: new Date().toISOString().slice(0, 10), event: 'Submission packet prepared locally' }],
    },
  }
}

export async function submitIdr(dispute) {
  if (dispute.idr?.submissionStatus !== 'Ready') {
    throw new Error('Prepare the IDR submission packet before submitting it.')
  }
  return {
    ...dispute,
    currentStage: 'IDR Management',
    status: 'Awaiting Determination',
    idr: {
      ...dispute.idr,
      status: 'Submitted',
      submissionStatus: 'Submitted',
      determination: 'Awaiting external determination',
      paymentStatus: 'Pending',
      submissionHistory: [...(dispute.idr.submissionHistory ?? []), { date: new Date().toISOString().slice(0, 10), event: 'Mock submission recorded locally' }],
    },
  }
}

export async function recordIdrDetermination(dispute, amount) {
  const finalAmount = Number(amount)
  if (!Number.isFinite(finalAmount) || finalAmount < 0) {
    throw new Error('Determination amount must be a valid non-negative number.')
  }
  if (dispute.idr?.submissionStatus !== 'Submitted') {
    throw new Error('Record a determination only after the mock packet has been submitted.')
  }
  if (dispute.idr?.determination === 'Determination recorded') {
    throw new Error('A determination has already been recorded for this IDR.')
  }

  return {
    ...dispute,
    currentStage: 'IDR Management',
    status: 'Awaiting Payment',
    idr: {
      ...dispute.idr,
      status: 'Determined',
      determination: 'Determination recorded',
      finalAmount,
      paymentStatus: 'Pending',
      submissionHistory: [...(dispute.idr.submissionHistory ?? []), { date: new Date().toISOString().slice(0, 10), event: 'Synthetic determination recorded; payment pending' }],
    },
  }
}
