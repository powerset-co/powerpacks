// Types for the multi-task scheduler (packs/ingestion/primitives/refresh/scheduler.py & api.py).

export type TaskKind = "mine_inbox" | "logbook_refresh" | "agent_prompt"

export type TaskFrequency = "interval" | "daily" | "weekdays" | "weekly" | "monthly"

export type TaskTrigger = "scheduled" | "manual" | "chained"

export type TaskRunStatus = "running" | "ok" | "needs_you" | "failed" | "cancelled"

export type MineInboxPreset = "lps" | "angels-founders" | "recruiting" | "job-hunting" | "custom"

export interface TaskArtifact {
  label: string
  path: string
  kind: string
}

export interface TaskConfig {
  preset?: MineInboxPreset
  topic?: string
  queries?: string[]
  domains_regex?: string
  after?: string
  before?: string
  owner_only?: boolean
  max_groups?: number
  min_score?: number
  out_slug?: string
  prompt?: string
}

export interface TaskRun {
  id: number
  task_id: string
  task_name: string
  task_kind: TaskKind
  trigger: TaskTrigger
  status: TaskRunStatus
  started_at: string
  finished_at: string
  pid: number
  summary: string
  metrics: Record<string, unknown>
  artifacts: TaskArtifact[]
  error: string
  log_path: string
}

export interface ScheduledTask {
  id: string
  kind: TaskKind
  name: string
  description: string
  enabled: boolean
  frequency: TaskFrequency
  interval_hours: number
  time: string
  weekdays: number[]
  day: number
  run_after_refresh: boolean
  config: TaskConfig
  enabled_at: string
  created_at: string
  updated_at: string
  schedule_summary: string
  next_run_at: string | null
  running_run: TaskRun | null
  latest_run: TaskRun | null
}

export interface TaskTemplate {
  id: string
  kind: TaskKind
  name: string
  description: string
  frequency: TaskFrequency
  interval_hours: number
  time: string
  weekdays: number[]
  day: number
  run_after_refresh: boolean
  config: TaskConfig
}

export interface TasksState {
  tasks: ScheduledTask[]
  runs: TaskRun[]
  templates: TaskTemplate[]
  refresh_running: boolean
}

export interface TaskDraft {
  kind: TaskKind
  name: string
  description: string
  enabled: boolean
  frequency: TaskFrequency
  interval_hours: number
  time: string
  weekdays: number[]
  day: number
  run_after_refresh: boolean
  config: TaskConfig
}

export type TaskPatch = Partial<TaskDraft>

export interface MineEstimate {
  ok: boolean
  archive_exists: boolean
  discover_summary: {
    archive_total_messages?: number
    matched_messages?: number
    matched_conversations?: number
    groups_found?: number
    owner_engaged_groups?: number
  }
  selected_groups_for_classify: number
  estimated_usd_approx: number
  error?: string
}

export interface RunLogPayload {
  run_id: number
  path: string
  lines: string[]
  truncated: boolean
}
