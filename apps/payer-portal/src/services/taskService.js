import { mockTasks } from '../data/mockData'

const STORAGE_KEY = 'payer-portal-demo-tasks'

export async function getTasks() {
  const saved = localStorage.getItem(STORAGE_KEY)
  if (!saved) {
    return [...mockTasks]
  }

  const parsed = JSON.parse(saved)
  if (!Array.isArray(parsed) || parsed.some((task) => !task || typeof task.id !== 'string')) {
    throw new Error('Saved demo task data is invalid. Reset the demo data to continue.')
  }
  const savedById = new Map(parsed.map((task) => [task.id, task]))
  const seeded = mockTasks.map((task) => ({ ...task, ...savedById.get(task.id) }))
  const seededIds = new Set(mockTasks.map((task) => task.id))
  return [...seeded, ...parsed.filter((task) => !seededIds.has(task.id))]
}

export async function saveTasks(tasks) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(tasks))
  return tasks
}

export async function resetTasks() {
  localStorage.removeItem(STORAGE_KEY)
  return [...mockTasks]
}

export async function createTask(task) {
  const current = await getTasks()
  const next = [...current, task]
  await saveTasks(next)
  return next
}
