// JSON client for the multi-task scheduler routes (packs/ingestion/primitives/refresh/api.py).

import { body, failure } from "@/lib/api/http"
import type { MineEstimate, RunLogPayload, TaskConfig, TaskDraft, TaskPatch, TasksState } from "@/types/tasks"

export const TASKS_KEY = ["tasks"]

const EMPTY_TASKS: TasksState = {
  tasks: [],
  runs: [],
  templates: [],
  refresh_running: false,
}

function normalizeState(raw: Partial<TasksState> | null | undefined): TasksState {
  if (!raw || !Array.isArray(raw.tasks)) return EMPTY_TASKS
  return {
    tasks: raw.tasks,
    runs: Array.isArray(raw.runs) ? raw.runs : [],
    templates: Array.isArray(raw.templates) ? raw.templates : [],
    refresh_running: Boolean(raw.refresh_running),
  }
}

export async function fetchTasks(signal?: AbortSignal): Promise<TasksState> {
  const response = await fetch("/tasks/api/tasks", { signal })
  if (!response.ok) throw await failure(response, "Couldn't load scheduled tasks.")
  return normalizeState(await body<Partial<TasksState>>(response))
}

export async function createTask(draft: TaskDraft): Promise<TasksState> {
  const response = await fetch("/tasks/api/tasks", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(draft),
  })
  if (!response.ok) throw await failure(response, "Couldn't create the scheduled task.")
  return normalizeState(await body<Partial<TasksState>>(response))
}

export async function updateTask(taskId: string, patch: TaskPatch): Promise<TasksState> {
  const response = await fetch(`/tasks/api/tasks/${encodeURIComponent(taskId)}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  })
  if (!response.ok) throw await failure(response, "Couldn't update the scheduled task.")
  return normalizeState(await body<Partial<TasksState>>(response))
}

export async function deleteTask(taskId: string): Promise<TasksState> {
  const response = await fetch(`/tasks/api/tasks/${encodeURIComponent(taskId)}/delete`, {
    method: "POST",
  })
  if (!response.ok) throw await failure(response, "Couldn't delete the scheduled task.")
  return normalizeState(await body<Partial<TasksState>>(response))
}

export async function runTaskNow(taskId: string): Promise<TasksState> {
  const response = await fetch(`/tasks/api/tasks/${encodeURIComponent(taskId)}/run`, {
    method: "POST",
  })
  if (!response.ok) throw await failure(response, "Couldn't start the scheduled task.")
  return normalizeState(await body<Partial<TasksState>>(response))
}

export async function stopTask(taskId: string): Promise<TasksState> {
  const response = await fetch(`/tasks/api/tasks/${encodeURIComponent(taskId)}/stop`, {
    method: "POST",
  })
  if (!response.ok) throw await failure(response, "Couldn't stop the scheduled task.")
  return normalizeState(await body<Partial<TasksState>>(response))
}

export async function estimateMineInbox(config: TaskConfig): Promise<MineEstimate> {
  const response = await fetch("/tasks/api/tasks/estimate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ config }),
  })
  if (!response.ok) throw await failure(response, "Couldn't estimate inbox scan.")
  return body<MineEstimate>(response)
}

export async function fetchRunLog(runId: number, signal?: AbortSignal): Promise<RunLogPayload> {
  const response = await fetch(`/tasks/api/runs/${runId}/log`, { signal })
  if (!response.ok) throw await failure(response, "Couldn't load the task log.")
  return body<RunLogPayload>(response)
}
