import { mockDocuments } from '../data/mockData'

export async function getDocuments() {
  return [...mockDocuments]
}

export async function resetDocuments() {
  return [...mockDocuments]
}

export function formatDocumentName(file) {
  return file?.name ?? 'No file selected'
}
