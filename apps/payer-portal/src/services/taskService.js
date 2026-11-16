const STORAGE_KEY = 'payer-portal-demo-tasks'

export async function getTasks() {
  const saved = localStorage.getItem(STORAGE_KEY)
  if (!saved) return []

  const parsed = JSON.parse(saved)
  if (!Array.isArray(parsed) || parsed.some((task) => !task || typeof task.id !== 'string')) {
    throw new Error('Saved task data is invalid.')
  }
  return parsed
}

export async function saveTasks(tasks) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(tasks))
  return tasks
}

export async function createTask(task) {
  const current = await getTasks()
  const next = [...current, task]
  await saveTasks(next)
  return next
}
