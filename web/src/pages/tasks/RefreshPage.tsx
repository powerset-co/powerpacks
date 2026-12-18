import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import {
  BookOpen,
  Check,
  Clock,
  FileText,
  Mail,
  Pencil,
  Play,
  Plus,
  Sparkles,
  Square,
  Trash2,
  TriangleAlert,
  X,
} from "lucide-react"
import { useMemo, useState } from "react"
import { Link } from "react-router-dom"

import { EmptyState, Page, Select, Spinner } from "@/components/shared"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { fetchAccounts, reconnectGmail } from "@/lib/api/accounts"
import { errorText } from "@/lib/api/http"
import { REFRESH_KEY, refreshNow, saveRefreshSettings } from "@/lib/api/refresh"
import { createTask, deleteTask, runTaskNow, stopTask, TASKS_KEY, updateTask } from "@/lib/api/tasks"
import { cn } from "@/lib/utils"
import { ArtifactTypeIcon } from "@/pages/agent/ArtifactPane"
import type {
  Problem,
  RefreshFrequency,
  RefreshRun,
  RefreshSettingsChange,
  RefreshState,
  SourceRun,
} from "@/types/refresh"
import type {
  ScheduledTask,
  TaskArtifact,
  TaskDraft,
  TaskKind,
  TaskRun,
  TaskTemplate,
  TasksState,
} from "@/types/tasks"

import { ArtifactPreviewModal } from "./ArtifactPreviewModal"
import { defaultDraft, draftFromTask, draftFromTemplate } from "./drafts"
import { added, clock, lower, ordinal, SOURCE_TITLE, took, trigger, WEEKDAYS, when } from "./format"
import { RunLogModal } from "./RunLogModal"
import { TaskEditorDialog } from "./TaskEditorDialog"
import { useRefresh } from "./useRefresh"
import { useTasks } from "./useTasks"

const STATUS: Readonly<
  Record<RefreshRun["status"], { label: string; variant: "ok" | "warn" | "bad" | "info" }>
> = {
  running: { label: "Running", variant: "info" },
  ok: { label: "Synced", variant: "ok" },
  needs_you: { label: "Needs you", variant: "warn" },
  failed: { label: "Failed", variant: "bad" },
}

const TASK_RUN_STATUS: Readonly<
  Record<TaskRun["status"], { label: string; variant: "ok" | "warn" | "bad" | "info" | "muted" }>
> = {
  running: { label: "Running", variant: "info" },
  ok: { label: "Done", variant: "ok" },
  needs_you: { label: "Partial", variant: "warn" },
  failed: { label: "Failed", variant: "bad" },
  cancelled: { label: "Cancelled", variant: "muted" },
}

const PRESET_LABEL: Readonly<Record<string, string>> = {
  lps: "LPs",
  "angels-founders": "Angels & Founders",
  recruiting: "Recruiting",
  "job-hunting": "Job Hunting",
  custom: "Custom",
}

// A synced source has a check, a skipped one (signed out) a warning, a failed one an X.
const SOURCE_STATUS: Readonly<
  Record<SourceRun["status"], { label: string; variant: "ok" | "warn" | "bad" }>
> = {
  synced: { label: "Synced", variant: "ok" },
  skipped: { label: "Skipped: not signed in", variant: "warn" },
  failed: { label: "Failed", variant: "bad" },
}

// Sources are quiet outlines; only the mark says synced, skipped or failed.
const SOURCE_ICON_COLOR: Readonly<Record<SourceRun["status"], string>> = {
  synced: "flex text-ok",
  skipped: "flex text-warn",
  failed: "flex text-bad",
}

function StatusIcon({ variant }: { variant: "ok" | "warn" | "bad" | "info" | "muted" }) {
  if (variant === "ok") return <Check aria-hidden className="size-3" strokeWidth={3} />
  if (variant === "warn") return <TriangleAlert aria-hidden className="size-3" strokeWidth={2.5} />
  if (variant === "bad") return <X aria-hidden className="size-3" strokeWidth={3} />
  if (variant === "muted") return <Square aria-hidden className="size-2.5" strokeWidth={2.5} />
  return <Spinner className="size-3" />
}

function KindIcon({ kind, className = "size-3.5 shrink-0" }: { kind: TaskKind; className?: string }) {
  if (kind === "mine_inbox") return <Mail aria-hidden className={className} />
  if (kind === "logbook_refresh") return <BookOpen aria-hidden className={className} />
  return <Sparkles aria-hidden className={className} />
}

function kindLabel(task: Pick<ScheduledTask, "kind" | "config">): string {
  if (task.kind === "mine_inbox") {
    const preset = task.config.preset
    return preset && PRESET_LABEL[preset] ? `Inbox mining · ${PRESET_LABEL[preset]}` : "Inbox mining"
  }
  if (task.kind === "logbook_refresh") return "Logbooks"
  return "Agent prompt"
}

function taskTriggerLabel(run: TaskRun): string {
  if (run.trigger === "manual") return "Manual"
  if (run.trigger === "chained") return "After refresh"
  return "Scheduled"
}

function artifactExt(artifact: TaskArtifact): string {
  const part = artifact.path.split(".").at(-1)
  return part ? part.toLowerCase() : ""
}

// Every hour of the day, as the time picker offers them.
const HOURS = Array.from({ length: 24 }, (_, hour) => `${String(hour).padStart(2, "0")}:00`)
const FREQUENCIES: readonly { value: RefreshFrequency; label: string }[] = [
  { value: "daily", label: "Daily" },
  { value: "weekly", label: "Weekly" },
  { value: "monthly", label: "Monthly" },
]
const WEEKDAY_OPTIONS = WEEKDAYS.map((name, index) => ({ value: String(index), label: name }))
const DAY_OPTIONS = Array.from({ length: 31 }, (_, index) => ({
  value: String(index + 1),
  label: ordinal(index + 1),
}))
const PICKER = "h-7 text-xs"

/** The saved frequency; daily when the server predates weekly and monthly (as it then ran). */
function frequencyOf(settings: RefreshState["settings"]): RefreshFrequency {
  return FREQUENCIES.find((option) => option.value === settings.frequency)?.value ?? "daily"
}

interface EditorState {
  open: boolean
  mode: "create" | "edit"
  taskId: string | null
  initialDraft: TaskDraft
}

/** Scheduled tasks: native Network Refresh + custom recurring workflows + unified run history. */
export function RefreshPage() {
  const client = useQueryClient()
  const refresh = useRefresh()
  const tasksQuery = useTasks()

  const [editor, setEditor] = useState<EditorState>({
    open: false,
    mode: "create",
    taskId: null,
    initialDraft: defaultDraft(),
  })
  const [taskActionError, setTaskActionError] = useState<string | null>(null)
  const [previewPath, setPreviewPath] = useState<string | null>(null)
  const [logTarget, setLogTarget] = useState<{ id: number; title: string } | null>(null)
  const [historyFilter, setHistoryFilter] = useState<string>("all")

  const settings = useMutation({
    mutationFn: saveRefreshSettings,
    onSuccess: (next) => client.setQueryData(REFRESH_KEY, next),
  })
  // The switch and the pickers move on the click; the server's answer replaces the guess, and a
  // refusal puts them back.
  const change = (next: RefreshSettingsChange) => {
    const previous = client.getQueryData<RefreshState>(REFRESH_KEY)
    if (previous)
      client.setQueryData<RefreshState>(REFRESH_KEY, {
        ...previous,
        settings: { ...previous.settings, ...next },
      })
    settings.mutate(next, { onError: () => client.setQueryData(REFRESH_KEY, previous) })
  }
  const start = useMutation({
    mutationFn: refreshNow,
    onSuccess: (next) => client.setQueryData(REFRESH_KEY, next),
  })

  const createMutation = useMutation({
    mutationFn: createTask,
    onSuccess: (next) => {
      client.setQueryData(TASKS_KEY, next)
      setEditor((prev) => ({ ...prev, open: false }))
      setTaskActionError(null)
    },
  })
  const updateMutation = useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: Partial<TaskDraft> }) => updateTask(id, patch),
    onSuccess: (next) => {
      client.setQueryData(TASKS_KEY, next)
      setEditor((prev) => ({ ...prev, open: false }))
      setTaskActionError(null)
    },
    onError: (err) => setTaskActionError(errorText(err)),
  })
  const deleteMutation = useMutation({
    mutationFn: deleteTask,
    onSuccess: (next) => {
      client.setQueryData(TASKS_KEY, next)
      setTaskActionError(null)
    },
    onError: (err) => setTaskActionError(errorText(err)),
  })
  const runMutation = useMutation({
    mutationFn: runTaskNow,
    onSuccess: (next) => {
      client.setQueryData(TASKS_KEY, next)
      setTaskActionError(null)
    },
    onError: (err) => setTaskActionError(errorText(err)),
  })
  const stopMutation = useMutation({
    mutationFn: stopTask,
    onSuccess: (next) => {
      client.setQueryData(TASKS_KEY, next)
      setTaskActionError(null)
    },
    onError: (err) => setTaskActionError(errorText(err)),
  })

  const data = refresh.data
  const runs = data?.runs ?? []
  const frequency = data ? frequencyOf(data.settings) : "weekly"
  const tasksState: TasksState | undefined = tasksQuery.data
  const customTasks = tasksState?.tasks ?? []
  const customRuns = tasksState?.runs ?? []
  const templates = tasksState?.templates ?? []

  const openCreate = (template?: TaskTemplate) => {
    createMutation.reset()
    updateMutation.reset()
    setEditor({
      open: true,
      mode: "create",
      taskId: null,
      initialDraft: template ? draftFromTemplate(template) : defaultDraft(),
    })
  }

  const openEdit = (task: ScheduledTask) => {
    createMutation.reset()
    updateMutation.reset()
    setEditor({
      open: true,
      mode: "edit",
      taskId: task.id,
      initialDraft: draftFromTask(task),
    })
  }

  const handleEditorSubmit = (draft: TaskDraft) => {
    if (editor.mode === "edit" && editor.taskId) {
      updateMutation.mutate({ id: editor.taskId, patch: draft })
    } else {
      createMutation.mutate(draft)
    }
  }

  const editorBusy = createMutation.isPending || updateMutation.isPending
  const editorError = createMutation.error
    ? errorText(createMutation.error)
    : updateMutation.error
      ? errorText(updateMutation.error)
      : null

  return (
    <Page
      title="Scheduled tasks"
      actions={
        <Button variant="primary" size="sm" onClick={() => openCreate()}>
          <Plus className="size-3.5" />
          New task
        </Button>
      }
    >
      {refresh.error && !data && <EmptyState>{errorText(refresh.error)}</EmptyState>}
      {refresh.isPending && <EmptyState>Loading the refresh…</EmptyState>}
      {data && (
        <>
          <section
            aria-label="Schedule"
            className="flex flex-col gap-3 rounded-[var(--radius-l)] border border-line bg-card p-4"
          >
            <div className="flex items-center gap-2.5">
              <button
                type="button"
                role="switch"
                aria-checked={data.settings.enabled}
                aria-label="Refresh automatically"
                onClick={() => change({ enabled: !data.settings.enabled })}
                className={cn(
                  "relative h-5 w-[34px] shrink-0 cursor-pointer rounded-full border-0 p-0 transition-colors duration-fast ease-out",
                  data.settings.enabled ? "bg-ok" : "bg-line-strong",
                )}
              >
                <span
                  className={cn(
                    "absolute top-0.5 left-0.5 size-4 rounded-full bg-white transition-transform duration-fast ease-out",
                    data.settings.enabled && "translate-x-[14px]",
                  )}
                />
              </button>
              <h2 className="m-0 text-sm font-semibold">Refresh automatically</h2>
              <Button
                variant="primary"
                className="ml-auto"
                disabled={data.running !== null || start.isPending}
                onClick={() => start.mutate()}
              >
                {data.running || start.isPending ? <Spinner className="size-3.5" /> : null}
                {data.running ? "Refreshing…" : "Refresh now"}
              </Button>
            </div>
            <div
              className={cn(
                "flex flex-wrap items-center gap-2 text-xs",
                !data.settings.enabled && "text-muted-foreground",
              )}
            >
              <Select
                aria-label="Repeat"
                value={frequency}
                onChange={(value) => {
                  const nextFrequency = FREQUENCIES.find((option) => option.value === value)?.value
                  if (nextFrequency) change({ frequency: nextFrequency })
                }}
                options={FREQUENCIES}
                className={cn(PICKER, "min-w-[92px]")}
              />
              {frequency === "weekly" && (
                <>
                  <span>on</span>
                  <Select
                    aria-label="Day of the week"
                    value={String(data.settings.weekday)}
                    onChange={(weekday) => change({ weekday: Number(weekday) })}
                    options={WEEKDAY_OPTIONS}
                    className={cn(PICKER, "min-w-[108px]")}
                  />
                </>
              )}
              {frequency === "monthly" && (
                <>
                  <span>on the</span>
                  <Select
                    aria-label="Day of the month"
                    value={String(data.settings.day)}
                    onChange={(day) => change({ day: Number(day) })}
                    options={DAY_OPTIONS}
                    className={cn(PICKER, "min-w-[68px]")}
                  />
                  {data.settings.day > 28 && (
                    <span className="text-faint">(or the month&apos;s last day)</span>
                  )}
                </>
              )}
              <span>at</span>
              <Select
                aria-label="Time of day"
                value={data.settings.time}
                onChange={(time) => change({ time })}
                options={(HOURS.includes(data.settings.time) ? HOURS : [data.settings.time, ...HOURS]).map(
                  (time) => ({ value: time, label: clock(time) }),
                )}
                className={cn(PICKER, "min-w-[96px]")}
              />
              {!data.running && (
                <span className="ml-1 text-faint">
                  {data.next_run_at ? `Next run ${lower(when(data.next_run_at))}` : "Off"}
                </span>
              )}
            </div>
            {(settings.error ?? start.error) && (
              <p role="alert" className="m-0 text-xs text-bad">
                {errorText(settings.error ?? start.error)}
              </p>
            )}
          </section>

          <GmailReconnect />

          {(customTasks.length > 0 || templates.length > 0) && (
            <CustomTasksSection
              tasks={customTasks}
              templates={templates}
              actionError={taskActionError}
              refreshRunning={Boolean(data.running) || Boolean(tasksState?.refresh_running)}
              onToggle={(task) => updateMutation.mutate({ id: task.id, patch: { enabled: !task.enabled } })}
              onRun={(task) => runMutation.mutate(task.id)}
              onStop={(task) => stopMutation.mutate(task.id)}
              onEdit={openEdit}
              onDelete={(task) => deleteMutation.mutate(task.id)}
              onCreateFromTemplate={openCreate}
              onPreviewArtifact={setPreviewPath}
            />
          )}

          <History
            refreshRuns={runs}
            customTasks={customTasks}
            customRuns={customRuns}
            filter={historyFilter}
            onFilterChange={setHistoryFilter}
            onPreviewArtifact={setPreviewPath}
            onOpenLog={(run) => setLogTarget({ id: run.id, title: `${run.task_name} · Run #${run.id}` })}
          />
        </>
      )}

      <TaskEditorDialog
        open={editor.open}
        onOpenChange={(open) => setEditor((prev) => ({ ...prev, open }))}
        mode={editor.mode}
        initialDraft={editor.initialDraft}
        templates={templates}
        busy={editorBusy}
        error={editorError}
        onSubmit={handleEditorSubmit}
      />

      <ArtifactPreviewModal
        path={previewPath}
        onClose={() => setPreviewPath(null)}
        onSelectPath={setPreviewPath}
      />

      <RunLogModal
        runId={logTarget?.id ?? null}
        title={logTarget?.title ?? ""}
        onClose={() => setLogTarget(null)}
      />
    </Page>
  )
}

export { RefreshPage as TasksPage }

// ---------------------------------------------------------------- custom tasks section

interface CustomTasksSectionProps {
  tasks: ScheduledTask[]
  templates: TaskTemplate[]
  actionError: string | null
  refreshRunning: boolean
  onToggle: (task: ScheduledTask) => void
  onRun: (task: ScheduledTask) => void
  onStop: (task: ScheduledTask) => void
  onEdit: (task: ScheduledTask) => void
  onDelete: (task: ScheduledTask) => void
  onCreateFromTemplate: (template: TaskTemplate) => void
  onPreviewArtifact: (path: string) => void
}

function CustomTasksSection({
  tasks,
  templates,
  actionError,
  refreshRunning,
  onToggle,
  onRun,
  onStop,
  onEdit,
  onDelete,
  onCreateFromTemplate,
  onPreviewArtifact,
}: CustomTasksSectionProps) {
  const anyCustomRunning = tasks.some((task) => task.running_run !== null)

  return (
    <section aria-label="Custom scheduled tasks" className="flex flex-col gap-2.5">
      <div className="flex items-center justify-between gap-2">
        <h2 className="m-0 text-[11px] font-semibold uppercase tracking-[.1em] text-faint">
          {tasks.length > 0 ? "Recurring workflows" : "Add a recurring workflow"}
        </h2>
      </div>

      {actionError && (
        <p role="alert" className="m-0 text-xs text-bad">
          {actionError}
        </p>
      )}

      {tasks.length === 0 ? (
        <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
          {templates.map((template) => (
            <button
              key={template.id}
              type="button"
              onClick={() => onCreateFromTemplate(template)}
              className="group flex cursor-pointer flex-col items-start gap-1.5 rounded-[var(--radius-l)] border border-line bg-card p-3.5 text-left transition-colors duration-fast hover:border-line-strong hover:bg-surface-2/40"
            >
              <div className="flex w-full items-center gap-2">
                <span className="grid size-6 shrink-0 place-items-center rounded-[var(--radius-s)] bg-surface-2 text-muted-foreground group-hover:text-foreground">
                  <KindIcon kind={template.kind} className="size-3.5" />
                </span>
                <span className="truncate text-xs font-semibold text-foreground">{template.name}</span>
                <Plus className="ml-auto size-3.5 shrink-0 text-faint group-hover:text-foreground" />
              </div>
              <p className="m-0 line-clamp-2 text-[11px] leading-relaxed text-muted-foreground">
                {template.description}
              </p>
            </button>
          ))}
        </div>
      ) : (
        <div className="flex flex-col gap-2.5">
          {tasks.map((task) => {
            const isRunning = task.running_run !== null
            const latest = task.latest_run
            const blockedByOther =
              !isRunning && (anyCustomRunning || (refreshRunning && task.kind !== "agent_prompt"))
            return (
              <article
                key={task.id}
                aria-label={task.name}
                className="flex flex-col gap-2.5 rounded-[var(--radius-l)] border border-line bg-card p-4"
              >
                <div className="flex flex-wrap items-center gap-2.5">
                  <button
                    type="button"
                    role="switch"
                    aria-checked={task.enabled}
                    aria-label={`Enable ${task.name}`}
                    onClick={() => onToggle(task)}
                    className={cn(
                      "relative h-5 w-[34px] shrink-0 cursor-pointer rounded-full border-0 p-0 transition-colors duration-fast ease-out",
                      task.enabled ? "bg-ok" : "bg-line-strong",
                    )}
                  >
                    <span
                      className={cn(
                        "absolute top-0.5 left-0.5 size-4 rounded-full bg-white transition-transform duration-fast ease-out",
                        task.enabled && "translate-x-[14px]",
                      )}
                    />
                  </button>

                  <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
                    <h3 className="m-0 truncate text-sm font-semibold text-foreground">{task.name}</h3>
                    <Badge variant="outline" className="font-medium text-muted-foreground">
                      <KindIcon kind={task.kind} className="size-3" />
                      {kindLabel(task)}
                    </Badge>
                    {latest && (
                      <Badge variant={TASK_RUN_STATUS[latest.status].variant}>
                        <StatusIcon variant={TASK_RUN_STATUS[latest.status].variant} />
                        {TASK_RUN_STATUS[latest.status].label}
                      </Badge>
                    )}
                  </div>

                  <div className="flex shrink-0 items-center gap-1.5">
                    {isRunning ? (
                      <Button type="button" size="sm" variant="bad" onClick={() => onStop(task)}>
                        <Square className="size-3" />
                        Stop
                      </Button>
                    ) : (
                      <Button
                        type="button"
                        size="sm"
                        variant="default"
                        disabled={blockedByOther}
                        onClick={() => onRun(task)}
                      >
                        <Play className="size-3" />
                        Run now
                      </Button>
                    )}
                    <Button
                      type="button"
                      size="icon"
                      variant="ghost"
                      aria-label={`Edit ${task.name}`}
                      onClick={() => onEdit(task)}
                    >
                      <Pencil className="size-3.5" />
                    </Button>
                    <Button
                      type="button"
                      size="icon"
                      variant="ghost"
                      aria-label={`Delete ${task.name}`}
                      onClick={() => onDelete(task)}
                    >
                      <Trash2 className="size-3.5" />
                    </Button>
                  </div>
                </div>

                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                  <span className="inline-flex items-center gap-1">
                    <Clock aria-hidden className="size-3 text-faint" />
                    {task.schedule_summary}
                  </span>
                  <span className="text-faint">
                    {isRunning
                      ? "Running now…"
                      : task.enabled && task.next_run_at
                        ? `Next run ${lower(when(task.next_run_at))}`
                        : "Paused"}
                  </span>
                </div>

                {latest && (latest.summary || latest.error || latest.artifacts.length > 0) && (
                  <div className="flex flex-col gap-1.5 border-t border-line pt-2.5 text-xs">
                    {latest.summary && (
                      <span className="text-muted-foreground">
                        Latest ({lower(when(latest.started_at))}):{" "}
                        <span className="text-foreground">{latest.summary}</span>
                      </span>
                    )}
                    {latest.error && <span className="break-words text-bad">{latest.error}</span>}
                    {latest.artifacts.length > 0 && (
                      <ArtifactChips artifacts={latest.artifacts} onPreview={onPreviewArtifact} />
                    )}
                  </div>
                )}
              </article>
            )
          })}
        </div>
      )}
    </section>
  )
}

function ArtifactChips({
  artifacts,
  onPreview,
}: {
  artifacts: TaskArtifact[]
  onPreview: (path: string) => void
}) {
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {artifacts.map((artifact) => (
        <button
          key={artifact.path}
          type="button"
          onClick={() => onPreview(artifact.path)}
          className="inline-flex cursor-pointer items-center gap-1.5 rounded-[var(--radius-s)] border border-line bg-background px-2 py-1 text-[11px] font-medium text-foreground transition-colors duration-fast hover:border-line-strong hover:bg-surface-2"
        >
          <ArtifactTypeIcon ext={artifactExt(artifact)} className="size-3.5 text-muted-foreground" />
          {artifact.label}
        </button>
      ))}
    </div>
  )
}

// ---------------------------------------------------------------- unified history

// Rows divide with a line; the card's own border closes the last one.
const CELL = "border-t border-line px-3 py-2.5"

type UnifiedRunEntry =
  { kind: "refresh"; startedAt: string; run: RefreshRun } | { kind: "task"; startedAt: string; run: TaskRun }

interface HistoryProps {
  refreshRuns: RefreshRun[]
  customTasks: ScheduledTask[]
  customRuns: TaskRun[]
  filter: string
  onFilterChange: (next: string) => void
  onPreviewArtifact: (path: string) => void
  onOpenLog: (run: TaskRun) => void
}

function History({
  refreshRuns,
  customTasks,
  customRuns,
  filter,
  onFilterChange,
  onPreviewArtifact,
  onOpenLog,
}: HistoryProps) {
  const hasCustom = customTasks.length > 0 || customRuns.length > 0

  const entries = useMemo<UnifiedRunEntry[]>(() => {
    const list: UnifiedRunEntry[] = []
    if (filter === "all" || filter === "refresh") {
      for (const run of refreshRuns) list.push({ kind: "refresh", startedAt: run.started_at, run })
    }
    if (filter !== "refresh") {
      for (const run of customRuns) {
        if (filter === "all" || run.task_id === filter) {
          list.push({ kind: "task", startedAt: run.started_at, run })
        }
      }
    }
    if (hasCustom) {
      list.sort((a, b) => new Date(b.startedAt).getTime() - new Date(a.startedAt).getTime())
    }
    return list
  }, [refreshRuns, customRuns, filter, hasCustom])

  const filterPills = useMemo(() => {
    const pills: { id: string; label: string }[] = [
      { id: "all", label: "All" },
      { id: "refresh", label: "Network refresh" },
    ]
    const seen = new Set<string>()
    for (const task of customTasks) {
      seen.add(task.id)
      pills.push({ id: task.id, label: task.name })
    }
    for (const run of customRuns) {
      if (!seen.has(run.task_id)) {
        seen.add(run.task_id)
        pills.push({ id: run.task_id, label: run.task_name })
      }
    }
    return pills
  }, [customTasks, customRuns])

  return (
    <section aria-labelledby="history" className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="history" className="m-0 text-[11px] font-semibold uppercase tracking-[.1em] text-faint">
          Runs
        </h2>
        {hasCustom && (
          <div role="tablist" aria-label="Filter runs by task" className="flex flex-wrap gap-1">
            {filterPills.map((pill) => (
              <button
                key={pill.id}
                type="button"
                role="tab"
                aria-selected={filter === pill.id}
                onClick={() => onFilterChange(pill.id)}
                className={cn(
                  "cursor-pointer rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors duration-fast",
                  filter === pill.id
                    ? "border-primary bg-primary-soft text-foreground"
                    : "border-line bg-card text-muted-foreground hover:border-line-strong hover:text-foreground",
                )}
              >
                {pill.label}
              </button>
            ))}
          </div>
        )}
      </div>

      {entries.length === 0 ? (
        <p className="m-0 text-xs text-muted-foreground">No runs yet.</p>
      ) : !hasCustom ? (
        <div className="overflow-x-auto rounded-[var(--radius-l)] border border-line bg-card">
          <table className="w-full border-collapse text-xs" aria-label="Runs">
            <thead>
              <tr className="text-left text-[11px] text-faint">
                {["When", "Status", "Sources", "New people"].map((name) => (
                  <th key={name} className="border-b border-line px-3 py-2 font-semibold whitespace-nowrap">
                    {name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {refreshRuns.map((run) => (
                <RunRow key={run.id} run={run} />
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-[var(--radius-l)] border border-line bg-card">
          <table className="w-full border-collapse text-xs" aria-label="Runs">
            <thead>
              <tr className="text-left text-[11px] text-faint">
                {["Task", "When", "Status", "Details / Outputs"].map((name) => (
                  <th key={name} className="border-b border-line px-3 py-2 font-semibold whitespace-nowrap">
                    {name}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {entries.map((entry) =>
                entry.kind === "refresh" ? (
                  <UnifiedRefreshRow key={`refresh-${entry.run.id}`} run={entry.run} />
                ) : (
                  <CustomRunRow
                    key={`task-${entry.run.id}`}
                    run={entry.run}
                    onPreviewArtifact={onPreviewArtifact}
                    onOpenLog={onOpenLog}
                  />
                ),
              )}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

/** A run has details only when something went wrong: its problems and what to do, always shown. */
function hasDetail(run: RefreshRun): boolean {
  return run.problems.length > 0 || Boolean(run.error)
}

function RunRow({ run }: { run: RefreshRun }) {
  const detail = hasDetail(run)
  const time = (
    <span className="group relative">
      {when(run.started_at)}
      <span
        role="tooltip"
        className="pointer-events-none absolute top-1/2 left-full z-10 ml-2 hidden -translate-y-1/2 whitespace-nowrap rounded-[var(--radius-m)] border border-line bg-card px-2 py-1 text-[11px] text-foreground shadow-sm group-hover:block"
      >
        {run.finished_at ? `Duration ${took(run)}` : "Still running"}
      </span>
    </span>
  )
  return (
    <>
      <tr className="whitespace-nowrap">
        <td className={CELL}>
          {time}
          <span className="text-faint"> · {trigger(run)}</span>
        </td>
        <td className={CELL}>
          <Badge variant={STATUS[run.status].variant}>
            <StatusIcon variant={STATUS[run.status].variant} />
            {STATUS[run.status].label}
          </Badge>
        </td>
        <td className={CELL}>
          <span className="flex items-center gap-1.5">
            {run.status === "running" && (
              <Link to="/accounts?view=sync" className="font-semibold text-info no-underline hover:underline">
                See progress
              </Link>
            )}
            {run.sources.map((source) => (
              <Badge
                key={source.source}
                variant="outline"
                aria-label={`${SOURCE_TITLE[source.source]}: ${SOURCE_STATUS[source.status].label}`}
                data-source-status={source.status}
                className="font-medium text-muted-foreground"
              >
                <span className={SOURCE_ICON_COLOR[source.status]}>
                  <StatusIcon variant={SOURCE_STATUS[source.status].variant} />
                </span>
                {SOURCE_TITLE[source.source]}
              </Badge>
            ))}
          </span>
        </td>
        <td className={cn(CELL, "tabular-nums")}>{added(run)}</td>
      </tr>
      {detail && (
        <tr>
          <td colSpan={4} className="p-0">
            <RunDetail run={run} />
          </td>
        </tr>
      )}
    </>
  )
}

function UnifiedRefreshRow({ run }: { run: RefreshRun }) {
  const detail = hasDetail(run)
  const peopleDelta = added(run)
  return (
    <>
      <tr>
        <td className={cn(CELL, "whitespace-nowrap font-medium text-foreground")}>Network refresh</td>
        <td className={cn(CELL, "whitespace-nowrap")}>
          {when(run.started_at)}
          <span className="text-faint"> · {trigger(run)}</span>
        </td>
        <td className={cn(CELL, "whitespace-nowrap")}>
          <Badge variant={STATUS[run.status].variant}>
            <StatusIcon variant={STATUS[run.status].variant} />
            {STATUS[run.status].label}
          </Badge>
        </td>
        <td className={CELL}>
          <div className="flex flex-wrap items-center gap-1.5">
            {run.status === "running" && (
              <Link to="/accounts?view=sync" className="font-semibold text-info no-underline hover:underline">
                See progress
              </Link>
            )}
            {run.sources.map((source) => (
              <Badge
                key={source.source}
                variant="outline"
                aria-label={`${SOURCE_TITLE[source.source]}: ${SOURCE_STATUS[source.status].label}`}
                data-source-status={source.status}
                className="font-medium text-muted-foreground"
              >
                <span className={SOURCE_ICON_COLOR[source.status]}>
                  <StatusIcon variant={SOURCE_STATUS[source.status].variant} />
                </span>
                {SOURCE_TITLE[source.source]}
              </Badge>
            ))}
            {peopleDelta !== "—" && <span className="text-faint tabular-nums">{peopleDelta} people</span>}
          </div>
        </td>
      </tr>
      {detail && (
        <tr>
          <td colSpan={4} className="p-0">
            <RunDetail run={run} />
          </td>
        </tr>
      )}
    </>
  )
}

function CustomRunRow({
  run,
  onPreviewArtifact,
  onOpenLog,
}: {
  run: TaskRun
  onPreviewArtifact: (path: string) => void
  onOpenLog: (run: TaskRun) => void
}) {
  const statusInfo = TASK_RUN_STATUS[run.status]
  return (
    <tr>
      <td className={cn(CELL, "whitespace-nowrap")}>
        <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
          <KindIcon kind={run.task_kind} className="size-3.5 text-muted-foreground" />
          {run.task_name}
        </span>
      </td>
      <td className={cn(CELL, "whitespace-nowrap")}>
        {when(run.started_at)}
        <span className="text-faint"> · {taskTriggerLabel(run)}</span>
      </td>
      <td className={cn(CELL, "whitespace-nowrap")}>
        <Badge variant={statusInfo.variant}>
          <StatusIcon variant={statusInfo.variant} />
          {statusInfo.label}
        </Badge>
      </td>
      <td className={CELL}>
        <div className="flex flex-col gap-1.5">
          <div className="flex flex-wrap items-center gap-2">
            {run.summary && <span className="text-foreground">{run.summary}</span>}
            {run.log_path && (
              <button
                type="button"
                onClick={() => onOpenLog(run)}
                className="inline-flex cursor-pointer items-center gap-1 border-0 bg-transparent p-0 text-[11px] font-semibold text-info hover:underline"
              >
                <FileText className="size-3" />
                View log
              </button>
            )}
          </div>
          {run.error && <span className="break-words text-bad">{run.error}</span>}
          {run.artifacts.length > 0 && (
            <ArtifactChips artifacts={run.artifacts} onPreview={onPreviewArtifact} />
          )}
        </div>
      </td>
    </tr>
  )
}

function RunDetail({ run }: { run: RefreshRun }) {
  return (
    <article aria-label="Run details" className="flex flex-col gap-2 px-3 pb-2.5 text-xs">
      {run.problems.map((problem) => (
        <div key={problem.title} className="flex gap-2 py-0.5">
          <NoticeIcon />
          <span>
            <b className="block">{problem.title}</b>
            {/* Gmail reconnects at the top; a refresh problem is this run, already open. */}
            {problem.detail}{" "}
            {problem.source === "gmail" || problem.source === "refresh" ? null : (
              <ProblemLink problem={problem} />
            )}
          </span>
        </div>
      ))}
      {run.error && !run.problems.some((problem) => problem.detail === run.error) && (
        <p className="m-0 break-words text-bad">{run.error}</p>
      )}
    </article>
  )
}

/** A notice's marker: a warning icon beside its title, not a colored edge. */
function NoticeIcon() {
  return <TriangleAlert aria-hidden className="mt-px size-3.5 shrink-0 text-warn" strokeWidth={2.5} />
}

function ProblemLink({ problem }: { problem: Problem }) {
  return (
    <Link to={problem.href} className="font-semibold text-info no-underline hover:underline">
      {problem.action}
    </Link>
  )
}

// While a sign-in runs, re-read the mailboxes (and their jobs) this often.
const JOB_POLL_MS = 2_000

/** Gmail's one place to sign back in: each mailbox whose sign-in is expired now, read live (not from
 *  a run), with its own Reconnect. Shown only while one needs it, or one reconnected on this page
 *  has an answer to show. The server keeps every job (an Accounts sync too) until it restarts, so a
 *  finished job alone never brings a mailbox back. One sign-in at a time: the others wait. */
function GmailReconnect() {
  const client = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const [reconnected, setReconnected] = useState<string[]>([])
  const accounts = useQuery({
    queryKey: ["accounts"],
    queryFn: ({ signal }) => fetchAccounts(signal),
    refetchInterval: (query) =>
      Object.values(query.state.data?.jobs ?? {}).some((job) => job.state === "running")
        ? JOB_POLL_MS
        : false,
    refetchIntervalInBackground: true,
  })
  if (!accounts.data) return null
  const { jobs } = accounts.data
  const running = Object.values(jobs).some((job) => job.state === "running")
  const expired = accounts.data.accounts.filter(
    (account) =>
      account.source === "gmail" && (account.health === "error" || reconnected.includes(account.name)),
  )
  if (!expired.length) return null
  const signedIn = (name: string) =>
    accounts.data.accounts.some(
      (account) => account.name === name && account.health !== "error" && jobs[name]?.state !== "running",
    )
  // × takes away the mailboxes already signed in again; one still expired stays.
  const dismiss = () => setReconnected((names) => names.filter((name) => !signedIn(name)))
  const reconnect = (email: string) => {
    setError(null)
    setReconnected((names) => [...names, email])
    reconnectGmail(email)
      .catch((caught: unknown) => setError(errorText(caught)))
      .finally(() => void client.invalidateQueries({ queryKey: ["accounts"] }))
  }
  return (
    <section
      aria-label="Gmail sign-in"
      className="flex flex-col gap-2 rounded-[var(--radius-m)] border border-line bg-card p-4 text-xs"
    >
      <div className="flex items-center justify-between gap-2">
        <h2 className="m-0 flex items-center gap-2 text-sm font-semibold">
          <NoticeIcon />
          Gmail sign-in expired
        </h2>
        {expired.some((account) => signedIn(account.name)) && (
          <Button size="icon" variant="ghost" aria-label="Dismiss" className="-my-2 -mr-2" onClick={dismiss}>
            <X aria-hidden />
          </Button>
        )}
      </div>
      {expired.map((account) => {
        const job = jobs[account.name]
        const signingIn = job?.state === "running"
        const fixed = account.health !== "error" && !signingIn
        return (
          <span
            key={account.name}
            data-mailbox={account.name}
            className="flex items-center justify-between gap-2"
          >
            <span className="flex min-w-0 items-center gap-1.5 truncate">
              {signingIn && <Spinner className="size-3" />}
              {account.name}
              {job && (signingIn || job.state === "failed") && (
                <span
                  className={cn("truncate", job.state === "failed" ? "text-bad" : "text-muted-foreground")}
                >
                  · {job.step}
                </span>
              )}
            </span>
            {fixed ? (
              <span className="text-ok">Signed in</span>
            ) : (
              !signingIn && (
                <Button size="sm" variant="ok" disabled={running} onClick={() => reconnect(account.name)}>
                  Reconnect
                </Button>
              )
            )}
          </span>
        )
      })}
      {error && (
        <span role="alert" className="text-bad">
          {error}
        </span>
      )}
    </section>
  )
}
