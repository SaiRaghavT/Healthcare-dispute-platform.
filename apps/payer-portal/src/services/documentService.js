import { mockDocuments } from '../data/mockData'

const STORAGE_KEY = 'payer-portal-demo-documents'

export async function getDocuments() {
  const saved = localStorage.getItem(STORAGE_KEY)
  if (!saved) return structuredClone(mockDocuments)

  const parsed = JSON.parse(saved)
  if (!Array.isArray(parsed) || parsed.some((document) => (
    !document || typeof document.name !== 'string' || typeof document.caseId !== 'string'
  ))) {
    throw new Error('Saved demo document data is invalid. Reset the demo data to continue.')
  }

  const documentKey = (document) => `${document.caseId}:${document.name}`
  const savedByKey = new Map(parsed.map((document) => [documentKey(document), document]))
  const seededKeys = new Set(mockDocuments.map(documentKey))
  const seeded = mockDocuments.map((document) => ({
    ...document,
    ...savedByKey.get(documentKey(document)),
  }))
  return [...seeded, ...parsed.filter((document) => !seededKeys.has(documentKey(document)))]
}

export async function saveDocuments(documents) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(documents))
  return documents
}

export async function resetDocuments() {
  localStorage.removeItem(STORAGE_KEY)
  return structuredClone(mockDocuments)
}

export function formatDocumentName(file) {
  return file?.name ?? 'No file selected'
}
