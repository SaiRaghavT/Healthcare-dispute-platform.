import { mockDisputes } from '../data/mockData'

const STORAGE_KEY = 'payer-portal-demo-disputes'

export async function getDisputes() {
  const saved = localStorage.getItem(STORAGE_KEY)
  if (!saved) {
    return structuredClone(mockDisputes)
  }

  const parsed = JSON.parse(saved)
  if (!Array.isArray(parsed) || parsed.some((item) => !item || typeof item.id !== 'string')) {
    throw new Error('Saved demo dispute data is invalid. Reset the demo data to continue.')
  }
  return parsed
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

export function exportDisputesCsv(rows) {
  const headers = ['Case ID', 'Claim ID', 'Provider', 'Member', 'Service date', 'Amount', 'Reason', 'Current stage', 'Status', 'Deadline', 'Assigned user']
  const csvRows = rows.map((row) => [
    row.id,
    row.claimId,
    row.provider,
    row.member,
    row.serviceDate,
    row.amount,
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
