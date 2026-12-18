import { useMutation } from "@tanstack/react-query"
import { BookOpen, Calculator, Mail, Sparkles } from "lucide-react"
import { useId, useState, type KeyboardEvent } from "react"

import { Select, Spinner } from "@/components/shared"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Checkbox } from "@/components/ui/checkbox"
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { errorText } from "@/lib/api/http"
import { estimateMineInbox } from "@/lib/api/tasks"
import { cn } from "@/lib/utils"
import type {
  MineEstimate,
  MineInboxPreset,
  TaskDraft,
  TaskFrequency,
  TaskKind,
  TaskTemplate,
} from "@/types/tasks"

import { draftFromTemplate } from "./drafts"
import { ordinal } from "./format"

const FREQUENCIES: readonly (readonly [TaskFrequency, string])[] = [
  ["interval", "Interval"],
  ["daily", "Daily"],
  ["weekdays", "Weekdays"],
  ["weekly", "Weekly"],
  ["monthly", "Monthly"],
]

const KIND_OPTIONS: readonly { value: TaskKind; label: string }[] = [
  { value: "mine_inbox", label: "Inbox mining" },
  { value: "logbook_refresh", label: "Logbooks" },
  { value: "agent_prompt", label: "Agent prompt" },
]

const PRESET_OPTIONS: readonly { value: MineInboxPreset; label: string }[] = [
  { value: "lps", label: "LPs & Fundraising" },
  { value: "angels-founders", label: "Angels & Founders" },
  { value: "recruiting", label: "Recruiting & Hiring" },
  { value: "job-hunting", label: "Job Hunting" },
  { value: "custom", label: "Custom topic" },
]

const SHORT_DAYS: readonly (readonly [number, string, string])[] = [
  [0, "Mon", "Monday"],
  [1, "Tue", "Tuesday"],
  [2, "Wed", "Wednesday"],
  [3, "Thu", "Thursday"],
  [4, "Fri", "Friday"],
  [5, "Sat", "Saturday"],
  [6, "Sun", "Sunday"],
]

const DAY_OPTIONS = Array.from({ length: 31 }, (_, index) => ({
  value: String(index + 1),
  label: ordinal(index + 1),
}))

function findPreset(value: string): MineInboxPreset {
  return PRESET_OPTIONS.find((item) => item.value === value)?.value ?? "lps"
}

export interface TaskEditorDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  mode: "create" | "edit"
  initialDraft: TaskDraft
  templates: TaskTemplate[]
  busy: boolean
  error: string | null
  onSubmit: (draft: TaskDraft) => void
}

export function TaskEditorDialog(props: TaskEditorDialogProps) {
  const { open, onOpenChange } = props
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {open ? <TaskEditorForm {...props} /> : null}
    </Dialog>
  )
}

function TaskEditorForm({ mode, initialDraft, templates, busy, error, onSubmit }: TaskEditorDialogProps) {
  const [draft, setDraft] = useState<TaskDraft>(initialDraft)
  const [queriesText, setQueriesText] = useState<string>(() => (initialDraft.config.queries ?? []).join("\n"))
  const [estimate, setEstimate] = useState<MineEstimate | null>(null)
  const [localError, setLocalError] = useState<string | null>(null)

  const ids = {
    name: useId(),
    description: useId(),
    preset: useId(),
    topic: useId(),
    queries: useId(),
    after: useId(),
    maxGroups: useId(),
    minScore: useId(),
    ownerOnly: useId(),
    prompt: useId(),
    repeat: useId(),
    interval: useId(),
    days: useId(),
    monthDay: useId(),
    time: useId(),
    afterRefresh: useId(),
    enabled: useId(),
  }

  const estimateMutation = useMutation({
    mutationFn: estimateMineInbox,
    onSuccess: (result) => setEstimate(result),
  })

  const buildConfigForSubmit = (): TaskDraft["config"] => {
    if (draft.kind === "mine_inbox") {
      const queries = queriesText
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean)
      const preset = draft.config.preset ?? "lps"
      return {
        preset,
        topic: draft.config.topic?.trim() ?? "",
        queries,
        after: draft.config.after?.trim() ?? "",
        owner_only: Boolean(draft.config.owner_only),
        max_groups: draft.config.max_groups ?? 1200,
        min_score: draft.config.min_score ?? 15,
        out_slug: draft.config.out_slug?.trim() ?? "",
      }
    }
    if (draft.kind === "agent_prompt") {
      return { prompt: draft.config.prompt?.trim() ?? "" }
    }
    return {}
  }

  const applyTemplate = (template: TaskTemplate) => {
    const next = draftFromTemplate(template)
    setDraft(next)
    setQueriesText((next.config.queries ?? []).join("\n"))
    setEstimate(null)
    setLocalError(null)
  }

  const switchKind = (kind: TaskKind) => {
    setEstimate(null)
    setLocalError(null)
    if (kind === "mine_inbox") {
      setDraft((prev) => ({
        ...prev,
        kind,
        config: {
          preset: prev.config.preset ?? "lps",
          out_slug: prev.config.out_slug ?? "scheduled-lps",
          max_groups: prev.config.max_groups ?? 1200,
          min_score: prev.config.min_score ?? 15,
          owner_only: prev.config.owner_only ?? false,
          topic: prev.config.topic ?? "",
          after: prev.config.after ?? "",
        },
      }))
      return
    }
    if (kind === "agent_prompt") {
      setDraft((prev) => ({
        ...prev,
        kind,
        config: { prompt: prev.config.prompt ?? "" },
      }))
      return
    }
    setDraft((prev) => ({
      ...prev,
      kind,
      config: {},
    }))
  }

  const toggleWeekday = (day: number) => {
    setDraft((prev) => {
      const exists = prev.weekdays.includes(day)
      if (exists && prev.weekdays.length <= 1) return prev
      const next = exists ? prev.weekdays.filter((item) => item !== day) : [...prev.weekdays, day]
      return { ...prev, weekdays: next.sort((a, b) => a - b) }
    })
  }

  const handleEstimate = () => {
    setLocalError(null)
    estimateMutation.mutate(buildConfigForSubmit())
  }

  const handleSubmit = () => {
    const name = draft.name.trim()
    if (!name) {
      setLocalError("Give this task a name.")
      return
    }
    const config = buildConfigForSubmit()
    if (draft.kind === "mine_inbox" && config.preset === "custom") {
      const hasTopic = Boolean(config.topic?.trim())
      const hasQueries = Boolean(config.queries && config.queries.length > 0)
      if (!hasTopic && !hasQueries) {
        setLocalError("Custom inbox mining needs a topic or at least one FTS5 query.")
        return
      }
    }
    if (draft.kind === "agent_prompt" && !config.prompt?.trim()) {
      setLocalError("Enter a prompt for the scheduled agent task.")
      return
    }
    setLocalError(null)
    onSubmit({
      ...draft,
      name,
      description: draft.description.trim(),
      config,
    })
  }

  const preset = draft.config.preset ?? "lps"
  const displayedError = localError ?? error

  return (
    <DialogContent className="max-h-[90vh] w-[min(600px,95vw)] gap-4 p-6">
      <DialogHeader>
        <DialogTitle>{mode === "create" ? "New scheduled task" : "Edit scheduled task"}</DialogTitle>
        <DialogDescription>
          Runs locally on this Mac on your chosen cadence, with outputs saved inside your Powerpacks
          workspace.
        </DialogDescription>
      </DialogHeader>

      <form
        className="flex min-h-0 flex-col gap-4"
        onSubmit={(event) => {
          event.preventDefault()
          handleSubmit()
        }}
      >
        <DialogBody className="flex flex-col gap-4 pr-1 text-xs">
          {mode === "create" && templates.length > 0 && (
            <div className="flex flex-col gap-1.5">
              <span className="text-[11px] font-semibold uppercase tracking-[.08em] text-faint">
                Start from a template
              </span>
              <div className="flex flex-wrap gap-1.5">
                {templates.map((tpl) => {
                  const selected =
                    draft.kind === tpl.kind &&
                    (tpl.kind !== "mine_inbox" || draft.config.preset === tpl.config.preset) &&
                    draft.name === tpl.name
                  return (
                    <button
                      key={tpl.id}
                      type="button"
                      disabled={busy}
                      onClick={() => applyTemplate(tpl)}
                      className={cn(
                        "cursor-pointer rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors duration-fast",
                        selected
                          ? "border-primary bg-primary-soft text-foreground"
                          : "border-line bg-background text-muted-foreground hover:border-line-strong hover:text-foreground",
                      )}
                    >
                      {tpl.name}
                    </button>
                  )
                })}
              </div>
            </div>
          )}

          {/* Task Kind */}
          <div className="flex flex-col gap-1.5">
            <span className="font-medium text-muted-foreground">Workflow type</span>
            <div className="flex flex-wrap gap-1.5">
              {KIND_OPTIONS.map((option) => (
                <button
                  key={option.value}
                  type="button"
                  disabled={busy || mode === "edit"}
                  onClick={() => switchKind(option.value)}
                  aria-pressed={draft.kind === option.value}
                  className={cn(
                    "inline-flex min-h-8 cursor-pointer items-center gap-1.5 rounded-[var(--radius-s)] border px-3 text-xs font-semibold transition-colors duration-fast disabled:cursor-default disabled:opacity-60",
                    draft.kind === option.value
                      ? "border-primary bg-primary-soft text-foreground"
                      : "border-line bg-background text-muted-foreground hover:border-line-strong hover:text-foreground",
                  )}
                >
                  {option.value === "mine_inbox" ? (
                    <Mail className="size-3.5" />
                  ) : option.value === "logbook_refresh" ? (
                    <BookOpen className="size-3.5" />
                  ) : (
                    <Sparkles className="size-3.5" />
                  )}
                  {option.label}
                </button>
              ))}
            </div>
          </div>

          {/* Name & Description */}
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="flex flex-col gap-1">
              <label htmlFor={ids.name} className="font-medium text-muted-foreground">
                Task name
              </label>
              <Input
                id={ids.name}
                value={draft.name}
                disabled={busy}
                placeholder="e.g. Scan emails for LPs"
                onChange={(event) => setDraft((prev) => ({ ...prev, name: event.target.value }))}
                className="h-8 text-xs"
              />
            </div>
            <div className="flex flex-col gap-1">
              <label htmlFor={ids.description} className="font-medium text-muted-foreground">
                Description (optional)
              </label>
              <Input
                id={ids.description}
                value={draft.description}
                disabled={busy}
                placeholder="What this recurring task produces"
                onChange={(event) => setDraft((prev) => ({ ...prev, description: event.target.value }))}
                className="h-8 text-xs"
              />
            </div>
          </div>

          {/* Kind-specific config */}
          {draft.kind === "mine_inbox" && (
            <div className="flex flex-col gap-3 rounded-[var(--radius-m)] border border-line bg-background/60 p-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[11px] font-semibold uppercase tracking-[.08em] text-faint">
                  Gmail Inbox Mining
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={busy || estimateMutation.isPending}
                  onClick={handleEstimate}
                >
                  {estimateMutation.isPending ? (
                    <Spinner className="size-3" />
                  ) : (
                    <Calculator className="size-3.5" />
                  )}
                  Preview estimate
                </Button>
              </div>

              <div className="grid gap-3 sm:grid-cols-2">
                <div className="flex flex-col gap-1">
                  <label htmlFor={ids.preset} className="font-medium text-muted-foreground">
                    Preset
                  </label>
                  <Select
                    aria-label="Inbox mining preset"
                    value={preset}
                    onChange={(value) => {
                      const nextPreset = findPreset(value)
                      setEstimate(null)
                      setDraft((prev) => ({
                        ...prev,
                        config: {
                          ...prev.config,
                          preset: nextPreset,
                          out_slug: nextPreset === "custom" ? "scheduled-custom" : `scheduled-${nextPreset}`,
                        },
                      }))
                    }}
                    options={[...PRESET_OPTIONS]}
                    className="h-8 text-xs"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label htmlFor={ids.after} className="font-medium text-muted-foreground">
                    Only emails after (optional)
                  </label>
                  <Input
                    id={ids.after}
                    value={draft.config.after ?? ""}
                    disabled={busy}
                    placeholder="YYYY-MM-DD"
                    onChange={(event) =>
                      setDraft((prev) => ({
                        ...prev,
                        config: { ...prev.config, after: event.target.value },
                      }))
                    }
                    className="h-8 text-xs"
                  />
                </div>
              </div>

              <div className="flex flex-col gap-1">
                <label htmlFor={ids.topic} className="font-medium text-muted-foreground">
                  {preset === "custom" ? "Custom research topic" : "Focus / fund hint (optional)"}
                </label>
                <Input
                  id={ids.topic}
                  value={draft.config.topic ?? ""}
                  disabled={busy}
                  placeholder={
                    preset === "custom"
                      ? "e.g. AI infrastructure researchers or Olympiad alumni"
                      : "e.g. Focus on Fund II LPs and family offices"
                  }
                  onChange={(event) =>
                    setDraft((prev) => ({
                      ...prev,
                      config: { ...prev.config, topic: event.target.value },
                    }))
                  }
                  className="h-8 text-xs"
                />
              </div>

              {preset === "custom" && (
                <div className="flex flex-col gap-1">
                  <label htmlFor={ids.queries} className="font-medium text-muted-foreground">
                    FTS5 search queries (one per line)
                  </label>
                  <Textarea
                    id={ids.queries}
                    value={queriesText}
                    disabled={busy}
                    rows={3}
                    placeholder={'"math olympiad" OR IMO\n"AI infra" OR "inference engine"'}
                    onChange={(event) => setQueriesText(event.target.value)}
                    className="min-h-[68px] font-mono text-xs"
                  />
                </div>
              )}

              <div className="grid gap-3 sm:grid-cols-3">
                <div className="flex flex-col gap-1">
                  <label htmlFor={ids.maxGroups} className="font-medium text-muted-foreground">
                    Max groups
                  </label>
                  <Input
                    id={ids.maxGroups}
                    type="number"
                    min={1}
                    max={5000}
                    disabled={busy}
                    value={String(draft.config.max_groups ?? 1200)}
                    onChange={(event) =>
                      setDraft((prev) => ({
                        ...prev,
                        config: { ...prev.config, max_groups: Number(event.target.value) || 1 },
                      }))
                    }
                    className="h-8 text-xs tabular-nums"
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <label htmlFor={ids.minScore} className="font-medium text-muted-foreground">
                    Min score
                  </label>
                  <Input
                    id={ids.minScore}
                    type="number"
                    min={0}
                    max={1000}
                    disabled={busy}
                    value={String(draft.config.min_score ?? 15)}
                    onChange={(event) =>
                      setDraft((prev) => ({
                        ...prev,
                        config: { ...prev.config, min_score: Number(event.target.value) || 0 },
                      }))
                    }
                    className="h-8 text-xs tabular-nums"
                  />
                </div>
                <div className="flex items-end pb-1.5">
                  <label
                    htmlFor={ids.ownerOnly}
                    className="flex cursor-pointer items-center gap-2 text-xs text-foreground"
                  >
                    <Checkbox
                      id={ids.ownerOnly}
                      checked={Boolean(draft.config.owner_only)}
                      disabled={busy}
                      onCheckedChange={(checked) =>
                        setDraft((prev) => ({
                          ...prev,
                          config: { ...prev.config, owner_only: checked === true },
                        }))
                      }
                    />
                    Owner-only threads
                  </label>
                </div>
              </div>

              {estimateMutation.error && (
                <p role="alert" className="m-0 text-xs text-bad">
                  {errorText(estimateMutation.error)}
                </p>
              )}
              {estimate && (
                <div
                  aria-label="Inbox estimate"
                  className={cn(
                    "rounded-[var(--radius-s)] border px-3 py-2 text-xs",
                    estimate.ok
                      ? "border-line bg-card text-foreground"
                      : "border-warn/40 bg-warn-soft text-warn",
                  )}
                >
                  {estimate.ok ? (
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                      <Badge variant="ok">Dry-run ready</Badge>
                      <span>
                        <b>{estimate.selected_groups_for_classify.toLocaleString()}</b> groups to classify
                      </span>
                      {estimate.discover_summary.matched_messages !== undefined && (
                        <span className="text-muted-foreground">
                          ({estimate.discover_summary.matched_messages.toLocaleString()} matched emails)
                        </span>
                      )}
                      <span className="ml-auto font-semibold tabular-nums">
                        Est. ~${estimate.estimated_usd_approx.toFixed(2)}
                      </span>
                    </div>
                  ) : (
                    <span>{estimate.error ?? "Could not estimate inbox archive."}</span>
                  )}
                </div>
              )}
            </div>
          )}

          {draft.kind === "logbook_refresh" && (
            <div className="rounded-[var(--radius-m)] border border-line bg-background/60 p-3 text-xs text-muted-foreground">
              Appends new Gmail, iMessage, and WhatsApp messages to your saved Logbooks locally at $0 cost.
              Nothing is uploaded or sent to an LLM.
            </div>
          )}

          {draft.kind === "agent_prompt" && (
            <div className="flex flex-col gap-1.5">
              <label htmlFor={ids.prompt} className="font-medium text-muted-foreground">
                Agent prompt
              </label>
              <Textarea
                id={ids.prompt}
                rows={4}
                disabled={busy}
                value={draft.config.prompt ?? ""}
                placeholder="e.g. Review my newest contacts from this week who work in AI infrastructure or venture capital, and write a concise brief with recommended follow-ups."
                onChange={(event) =>
                  setDraft((prev) => ({
                    ...prev,
                    config: { ...prev.config, prompt: event.target.value },
                  }))
                }
                className="min-h-[92px] text-xs"
              />
              <span className="text-[11px] text-faint">
                Runs headless Codex in workspace-write mode and attaches the resulting Markdown report.
              </span>
            </div>
          )}

          {/* Cadence Builder */}
          <div className="flex flex-col gap-3 rounded-[var(--radius-m)] border border-line bg-background/60 p-3">
            <span className="text-[11px] font-semibold uppercase tracking-[.08em] text-faint">Schedule</span>

            <div className="grid grid-cols-[64px_minmax(0,1fr)] items-center gap-x-3 gap-y-3">
              <span id={ids.repeat} className="text-muted-foreground">
                Repeat
              </span>
              <Segmented
                labelledBy={ids.repeat}
                options={FREQUENCIES}
                value={draft.frequency}
                disabled={busy}
                onChange={(frequency) => setDraft((prev) => ({ ...prev, frequency }))}
              />

              {draft.frequency === "interval" && (
                <>
                  <label htmlFor={ids.interval} className="text-muted-foreground">
                    Every
                  </label>
                  <div className="flex items-center gap-2">
                    <Input
                      id={ids.interval}
                      type="number"
                      min={1}
                      max={168}
                      disabled={busy}
                      value={String(draft.interval_hours)}
                      onChange={(event) =>
                        setDraft((prev) => ({
                          ...prev,
                          interval_hours: Math.max(1, Math.min(168, Number(event.target.value) || 1)),
                        }))
                      }
                      className="h-8 w-20 text-xs tabular-nums"
                    />
                    <span className="text-muted-foreground">
                      {draft.interval_hours === 1 ? "hour" : "hours"}
                    </span>
                  </div>
                </>
              )}

              {draft.frequency === "weekly" && (
                <>
                  <span id={ids.days} className="text-muted-foreground">
                    Days
                  </span>
                  <div role="group" aria-labelledby={ids.days} className="flex flex-wrap gap-1.5">
                    {SHORT_DAYS.map(([index, short, long]) => {
                      const active = draft.weekdays.includes(index)
                      return (
                        <button
                          key={index}
                          type="button"
                          aria-pressed={active}
                          aria-label={long}
                          disabled={busy}
                          onClick={() => toggleWeekday(index)}
                          className={cn(
                            "min-h-7 cursor-pointer rounded-full border px-2.5 text-[12px] font-semibold leading-none transition-[color,border-color,background-color] duration-fast ease-out disabled:cursor-default disabled:opacity-40",
                            active
                              ? "border-primary bg-primary-soft text-foreground"
                              : "border-border bg-transparent text-muted-foreground hover:border-line-strong hover:text-foreground",
                          )}
                        >
                          {short}
                        </button>
                      )
                    })}
                  </div>
                </>
              )}

              {draft.frequency === "monthly" && (
                <>
                  <span id={ids.monthDay} className="text-muted-foreground">
                    Day
                  </span>
                  <div className="flex flex-wrap items-center gap-2">
                    <Select
                      aria-label="Day of the month"
                      value={String(draft.day)}
                      onChange={(value) => setDraft((prev) => ({ ...prev, day: Number(value) || 1 }))}
                      options={DAY_OPTIONS}
                      className="h-7 min-w-[76px] text-xs"
                    />
                    {draft.day > 28 && (
                      <span className="text-[11px] text-faint">(or the month&apos;s last day)</span>
                    )}
                  </div>
                </>
              )}

              {draft.frequency !== "interval" && (
                <>
                  <span id={ids.time} className="text-muted-foreground">
                    Time
                  </span>
                  <TimeField
                    labelledBy={ids.time}
                    value={draft.time}
                    disabled={busy}
                    onChange={(time) => setDraft((prev) => ({ ...prev, time }))}
                  />
                </>
              )}
            </div>

            <div className="flex flex-col gap-2 border-t border-line pt-2.5">
              <label
                htmlFor={ids.afterRefresh}
                className="flex cursor-pointer items-center gap-2 text-xs text-foreground"
              >
                <Checkbox
                  id={ids.afterRefresh}
                  checked={draft.run_after_refresh}
                  disabled={busy}
                  onCheckedChange={(checked) =>
                    setDraft((prev) => ({ ...prev, run_after_refresh: checked === true }))
                  }
                />
                Also run right after Network Refresh finishes
              </label>

              <label
                htmlFor={ids.enabled}
                className="flex cursor-pointer items-center gap-2 text-xs text-muted-foreground"
              >
                <Checkbox
                  id={ids.enabled}
                  checked={draft.enabled}
                  disabled={busy}
                  onCheckedChange={(checked) => setDraft((prev) => ({ ...prev, enabled: checked === true }))}
                />
                Enable schedule immediately
              </label>
            </div>
          </div>

          {displayedError && (
            <p role="alert" className="m-0 text-xs text-bad">
              {displayedError}
            </p>
          )}
        </DialogBody>

        <DialogFooter>
          <DialogClose asChild>
            <Button type="button" variant="ghost" disabled={busy}>
              Cancel
            </Button>
          </DialogClose>
          <Button type="submit" variant="primary" disabled={busy}>
            {busy ? <Spinner className="size-3.5" /> : null}
            {mode === "create" ? "Create task" : "Save changes"}
          </Button>
        </DialogFooter>
      </form>
    </DialogContent>
  )
}

interface SegmentedProps<Value extends string> {
  labelledBy?: string
  label?: string
  options: readonly (readonly [Value, string])[]
  value: Value
  disabled?: boolean
  onChange: (value: Value) => void
}

function Segmented<Value extends string>({
  labelledBy,
  label,
  options,
  value,
  disabled,
  onChange,
}: SegmentedProps<Value>) {
  const step = (event: KeyboardEvent<HTMLButtonElement>) => {
    const delta =
      event.key === "ArrowRight" || event.key === "ArrowDown"
        ? 1
        : event.key === "ArrowLeft" || event.key === "ArrowUp"
          ? -1
          : 0
    if (delta === 0) return
    event.preventDefault()
    const index = options.findIndex(([key]) => key === value)
    const next = options[(index + delta + options.length) % options.length]?.[0]
    if (next === undefined) return
    onChange(next)
    event.currentTarget.parentElement?.querySelector<HTMLButtonElement>(`[data-value="${next}"]`)?.focus()
  }
  return (
    <div
      role="radiogroup"
      aria-labelledby={labelledBy}
      aria-label={label}
      className="inline-flex w-fit flex-wrap gap-0.5 rounded-[var(--radius-s)] border border-line bg-card p-0.5"
    >
      {options.map(([key, text]) => (
        <button
          key={key}
          type="button"
          role="radio"
          aria-checked={key === value}
          data-value={key}
          tabIndex={key === value ? 0 : -1}
          disabled={disabled}
          onClick={() => onChange(key)}
          onKeyDown={step}
          className="min-h-7 cursor-pointer rounded-[4px] border-0 bg-transparent px-2.5 text-xs font-semibold leading-none text-muted-foreground transition-[color,background-color] duration-fast ease-out hover:text-foreground aria-checked:bg-surface-2 aria-checked:text-foreground aria-checked:shadow-1 disabled:cursor-default disabled:opacity-40 focus-visible:outline-offset-[-2px]"
        >
          {text}
        </button>
      ))}
    </div>
  )
}

interface TimeFieldProps {
  labelledBy: string
  value: string
  disabled?: boolean
  onChange: (value: string) => void
}

function TimeField({ labelledBy, value, disabled, onChange }: TimeFieldProps) {
  const [hour24 = 9, minute = 0] = value.split(":").map(Number)
  const pm = hour24 >= 12
  const hour = hour24 % 12 || 12
  const set = (nextHour: number, nextMinute: number, nextPm: boolean) =>
    onChange(`${pad((nextHour % 12) + (nextPm ? 12 : 0))}:${pad(nextMinute)}`)
  return (
    <div role="group" aria-labelledby={labelledBy} className="flex flex-wrap items-center gap-2">
      <div className="inline-flex items-center gap-px rounded-[var(--radius-s)] border border-line bg-card p-0.5 px-1.5 tabular-nums focus-within:border-line-strong">
        <DigitCell
          label="Hour"
          value={hour}
          min={1}
          max={12}
          disabled={disabled}
          onChange={(n) => set(n, minute, pm)}
        />
        <span aria-hidden="true" className="text-muted-foreground">
          :
        </span>
        <DigitCell
          label="Minute"
          value={minute}
          min={0}
          max={59}
          padded
          disabled={disabled}
          onChange={(n) => set(hour, n, pm)}
        />
      </div>
      <Segmented
        label="AM or PM"
        options={[
          ["AM", "AM"],
          ["PM", "PM"],
        ]}
        value={pm ? "PM" : "AM"}
        disabled={disabled}
        onChange={(half) => set(hour, minute, half === "PM")}
      />
    </div>
  )
}

interface DigitCellProps {
  label: string
  value: number
  min: number
  max: number
  padded?: boolean
  disabled?: boolean
  onChange: (value: number) => void
}

function DigitCell({ label, value, min, max, padded = false, disabled, onChange }: DigitCellProps) {
  const [draft, setDraft] = useState<string | null>(null)
  const shown = draft ?? (padded ? pad(value) : String(value))
  return (
    <input
      aria-label={label}
      inputMode="numeric"
      autoComplete="off"
      disabled={disabled}
      value={shown}
      onFocus={(event) => event.currentTarget.select()}
      onBlur={() => setDraft(null)}
      onChange={(event) => {
        const digits = event.target.value.replace(/\D/g, "").slice(0, 2)
        setDraft(digits)
        const next = Number(digits)
        if (digits !== "" && next >= min && next <= max) onChange(next)
      }}
      onKeyDown={(event) => {
        const delta = event.key === "ArrowUp" ? 1 : event.key === "ArrowDown" ? -1 : 0
        if (delta === 0) return
        event.preventDefault()
        setDraft(null)
        const span = max - min + 1
        onChange(min + ((value - min + delta + span) % span))
      }}
      className={cn(
        "h-7 w-[2.4ch] rounded-[4px] border-0 bg-transparent p-0 text-center text-xs font-semibold text-foreground outline-none selection:bg-primary-soft",
        "focus:bg-primary-soft focus-visible:outline-none",
      )}
    />
  )
}

function pad(n: number): string {
  return String(n).padStart(2, "0")
}
