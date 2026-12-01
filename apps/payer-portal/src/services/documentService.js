const STORAGE_KEY = 'payer-portal-demo-documents'

export async function getDocuments() {
  const saved = localStorage.getItem(STORAGE_KEY)
  if (!saved) return []

  const parsed = JSON.parse(saved)
  if (!Array.isArray(parsed) || parsed.some((document) => (
    !document || typeof document.name !== 'string' || typeof document.caseId !== 'string'
  ))) {
    throw new Error('Saved document data is invalid.')
  }

  return parsed
}

export async function saveDocuments(documents) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(documents))
  return documents
}

export function formatDocumentName(file) {
  return file?.name ?? 'No file selected'
}
