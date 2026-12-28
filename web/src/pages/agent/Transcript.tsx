import { Download } from "lucide-react"
import { useState, type ReactNode } from "react"

import { Spinner } from "@/components/shared"
import { Button } from "@/components/ui/button"
import { extractArtifacts, type ArtifactRef } from "@/lib/agent/artifacts"
import { downloadArtifact } from "@/lib/api/artifacts"
import { errorText } from "@/lib/api/http"
import {
  ASKS,
  failedRefine,
  isRunNote,
  preparedSearch,
  ranSearch,
  refineStep,
  stepCount,
  stepVerb,
  unwrapped,
  wentBack,
  type FailedRefine,
  type PreparedSearch,
  type WentBack,
} from "@/lib/agent/preparedSearch"
import { runCommand, send } from "@/lib/agent/store"
import { cn } from "@/lib/utils"
import { useCatalog } from "@/pages/searches/hooks/useCatalog"
import { useSearchRun } from "@/pages/searches/hooks/useSearchRun"
import { goBack, stepLabel } from "@/pages/searches/run/steps"
import type { Entry, ItemStatus } from "@/types/agent"
import type { SearchStep } from "@/types/searches"

import { ArtifactTypeIcon } from "./ArtifactPane"
import { CopyButton } from "./CopyButton"
import { CheckIcon, CrossIcon, FileIcon, SparkIcon, TerminalIcon } from "./icons"
import { Markdown } from "./Markdown"
import { SearchCard } from "./SearchCard"

type WorkEntry = Extract<Entry, { kind: "command" | "files" | "tool" | "reasoning" }>
type Turn =
  | { kind: "say"; entry: Exclude<Entry, WorkEntry> }
  | { kind: "work"; id: string; entries: WorkEntry[] }
  | { kind: "search"; id: string; search: PreparedSearch }
  | { kind: "step"; id: string; step: Omit<SearchStep, "created_at"> & { run_id: string } }
  | { kind: "back"; id: string; back: WentBack }
  | { kind: "failed"; id: string; failed: FailedRefine; retried: boolean }

function isVisibleWorkEntry(entry: WorkEntry): boolean {
  return entry.kind !== "reasoning" || entry.text.trim() !== ""
}

function isWork(entry: Entry): entry is WorkEntry {
  return (
    entry.kind === "command" || entry.kind === "files" || entry.kind === "tool" || entry.kind === "reasoning"
  )
}

/**
 * Consecutive work (commands, edits, tools, thinking) folds into one panel between messages. A
 * command that prepared a search is a search card in its place, between the panels around it; a
 * finished refinement is a step card, and going back to a step is one line.
 */
function group(entries: Entry[]): Turn[] {
  const out: Turn[] = []
  for (const [at, entry] of entries.entries()) {
    const last = out.at(-1)
    const search = preparedSearch(entry)
    const step = refineStep(entry)
    const back = wentBack(entry)
    const failed = failedRefine(entry)
    if (search) out.push({ kind: "search", id: entry.id, search })
    else if (step) out.push({ kind: "step", id: entry.id, step })
    else if (back) out.push({ kind: "back", id: entry.id, back })
    else if (failed) {
      // Once the same refinement ran again, the later card answers for it.
      const retried = entries
        .slice(at + 1)
        .some((later) => later.kind === "command" && unwrapped(later.command) === failed.command)
      out.push({ kind: "failed", id: entry.id, failed, retried })
    } else if (!isWork(entry)) out.push({ kind: "say", entry })
    else if (last?.kind === "work") last.entries.push(entry)
    else out.push({ kind: "work", id: entry.id, entries: [entry] })
  }
  return out
}

function seconds(durationMs: number | null): string {
  if (durationMs === null) return ""
  return durationMs < 1000 ? `${durationMs}ms` : `${(durationMs / 1000).toFixed(1)}s`
}

/** `/bin/zsh -lc '…'` says nothing to a reader: the command inside it, its first line, home as ~. */
function commandLabel(command: string): string {
  const inner = /^\/bin\/(?:z|ba)?sh -lc (['"])([\s\S]*)\1$/.exec(command)?.[2] ?? command
  return (inner.split("\n")[0] ?? "").replace(/\/Users\/[^/\s]+/g, "~").trim()
}

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? "" : "s"}`
}

/** A folded panel's one line: what the work did, and how long its commands took. */
function workSummary(entries: WorkEntry[]): string {
  let commands = 0
  let files = 0
  let tools = 0
  let ms = 0
  for (const entry of entries) {
    if (entry.kind === "command") {
      commands += 1
      ms += entry.durationMs ?? 0
    } else if (entry.kind === "files") files += entry.paths.length
    else if (entry.kind === "tool") tools += 1
  }
  const did = [
    commands ? `ran ${plural(commands, "command")}` : "",
    files ? `edited ${plural(files, "file")}` : "",
    tools ? `used ${plural(tools, "tool")}` : "",
  ].filter(Boolean)
  if (did.length === 0) return "Thought it through"
  const line = did.join(", ")
  return `${line.charAt(0).toUpperCase()}${line.slice(1)}${ms >= 1000 ? ` · ${seconds(ms)}` : ""}`
}

function StatusMark({ status }: { status: ItemStatus }) {
  if (status === "running") return <Spinner className="text-muted-foreground" />
  if (status === "done") return <CheckIcon className="size-3.5 shrink-0 text-ok" />
  return <CrossIcon className="size-3.5 shrink-0 text-bad" />
}

const SUMMARY =
  "flex cursor-pointer list-none items-center gap-2.5 px-3 py-2 text-xs transition-colors duration-fast ease-out hover:bg-surface-2 [&::-webkit-details-marker]:hidden"

// A turn's work folded to one quiet line, its icon on the text's edge; the commands open in a box
// under it.
const WORK_LINE =
  "-ml-1.5 flex w-fit max-w-full cursor-pointer list-none items-center gap-2 rounded-[var(--radius-s)] px-1.5 py-1 text-[13px] text-muted-foreground transition-colors duration-fast ease-out hover:bg-surface-2 hover:text-foreground [&::-webkit-details-marker]:hidden"

function WorkRow({ entry }: { entry: WorkEntry }) {
  switch (entry.kind) {
    case "command":
      return (
        <details className="group">
          <summary className={SUMMARY}>
            <TerminalIcon className="size-3.5 shrink-0 text-faint" />
            <code
              title={entry.command}
              className="min-w-0 flex-1 truncate font-mono text-[12px] text-foreground"
            >
              {commandLabel(entry.command)}
            </code>
            <span className="tabular-nums text-faint">
              {entry.status === "failed" && entry.exitCode !== null ? `exit ${entry.exitCode} · ` : ""}
              {seconds(entry.durationMs)}
            </span>
            <StatusMark status={entry.status} />
          </summary>
          <pre className="m-0 max-h-72 overflow-auto border-t border-line bg-background px-3 py-2.5 font-mono text-[12px] leading-[1.55] text-muted-foreground">
            {entry.output.trim() || "No output."}
          </pre>
        </details>
      )
    case "files":
      return (
        <details>
          <summary className={SUMMARY}>
            <FileIcon className="size-3.5 shrink-0 text-faint" />
            <span className="min-w-0 flex-1 truncate">
              Edited {entry.paths.length === 1 ? entry.paths[0] : `${entry.paths.length} files`}
            </span>
            <StatusMark status={entry.status} />
          </summary>
          <ul className="m-0 list-none border-t border-line bg-background px-3 py-2 font-mono text-[12px] text-muted-foreground">
            {entry.paths.map((path) => (
              <li key={path}>{path}</li>
            ))}
          </ul>
        </details>
      )
    case "tool":
      return (
        <div className={cn(SUMMARY, "cursor-default hover:bg-transparent")}>
          <SparkIcon className="size-3.5 shrink-0 text-faint" />
          <span className="min-w-0 flex-1 truncate">{entry.label}</span>
          <StatusMark status={entry.status} />
        </div>
      )
    case "reasoning":
      if (!entry.text.trim()) return null
      return (
        <details>
          <summary className={cn(SUMMARY, "text-muted-foreground")}>
            <SparkIcon className="size-3.5 shrink-0 text-faint" />
            <span className="min-w-0 flex-1 truncate italic">
              {entry.text.split("\n")[0]?.replace(/\*\*/g, "")}
            </span>
          </summary>
          <div className="border-t border-line px-3 py-2.5 text-xs text-muted-foreground">
            <Markdown text={entry.text} />
          </div>
        </details>
      )
  }
}

// The copy button sits under the message at the edge it is aligned to, and shows on hover or focus.
// Its row borrows from the gap below so messages keep their spacing.
const COPY = "mt-1 opacity-0 group-hover:opacity-100 focus-visible:opacity-100"

/**
 * The search card's edits reach the agent as `Modify, then execute:` (or a blocked card's
 * `Modify:`) and a JSON object; the card above already shows them, so the bubble says what was
 * asked instead of printing the JSON.
 */
function userText(text: string): string {
  if (text.startsWith("Modify, then execute:\n")) return "Run the search with my edits"
  if (text.startsWith("Modify:\n")) return "Update the search with my edits"
  return text
}

function ArtifactCards({
  artifacts,
  activeArtifactPath,
  onOpenArtifact,
}: {
  artifacts: readonly ArtifactRef[]
  activeArtifactPath?: string | null
  onOpenArtifact: (path: string) => void
}) {
  const [downloadError, setDownloadError] = useState<string | null>(null)
  if (artifacts.length === 0) return null
  return (
    <div className="mt-2.5 flex flex-col gap-1.5" aria-label="Message artifacts">
      <div className="flex flex-wrap gap-2">
        {artifacts.map((artifact) => {
          const active = activeArtifactPath === artifact.path
          return (
            <div
              key={artifact.path}
              className={cn(
                "flex max-w-full items-center overflow-hidden rounded-[var(--radius-m)] border bg-card transition-colors duration-fast",
                active
                  ? "border-info bg-surface-2"
                  : "border-line hover:border-foreground/25 hover:bg-surface-2/60",
              )}
            >
              <button
                type="button"
                onClick={() => onOpenArtifact(artifact.path)}
                className="flex min-w-0 flex-1 cursor-pointer items-center gap-2.5 border-0 bg-transparent px-3 py-2 text-left"
                title={`Preview ${artifact.path}`}
              >
                <ArtifactTypeIcon ext={artifact.ext} className="size-4 shrink-0 text-muted-foreground" />
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span className="truncate text-[13px] font-medium text-foreground">{artifact.name}</span>
                    <span className="shrink-0 rounded bg-surface-2 px-1 py-px font-mono text-[10px] font-medium uppercase text-muted-foreground">
                      {artifact.ext}
                    </span>
                  </div>
                  {artifact.folder ? (
                    <p className="m-0 truncate font-mono text-[11px] text-faint">{artifact.folder}</p>
                  ) : null}
                </div>
              </button>
              <button
                type="button"
                onClick={() => {
                  setDownloadError(null)
                  void downloadArtifact(artifact.path, artifact.name).catch((error: unknown) =>
                    setDownloadError(`Couldn't download ${artifact.name}: ${errorText(error)}`),
                  )
                }}
                aria-label={`Download ${artifact.name}`}
                title={`Download ${artifact.name}`}
                className="flex h-full cursor-pointer items-center border-0 border-l border-line bg-transparent px-2.5 text-muted-foreground transition-colors duration-fast hover:bg-surface-2 hover:text-foreground"
              >
                <Download className="size-3.5" />
              </button>
            </div>
          )
        })}
      </div>
      {downloadError ? (
        <p role="alert" className="m-0 rounded-[var(--radius-s)] bg-bad-soft px-2.5 py-1.5 text-xs text-bad">
          {downloadError}
        </p>
      ) : null}
    </div>
  )
}

function Say({
  entry,
  onOpenArtifact,
  activeArtifactPath,
}: {
  entry: Exclude<Entry, WorkEntry>
  onOpenArtifact?: (path: string) => void
  activeArtifactPath?: string | null
}) {
  switch (entry.kind) {
    case "user": {
      const text = userText(entry.text)
      return (
        <div className="rise-in group -mb-4 flex flex-col text-[15px] leading-[1.65]">
          <div className="max-w-[82%] self-end whitespace-pre-wrap rounded-[var(--radius-l)] rounded-br-[var(--radius-s)] border border-line bg-surface-2 px-3.5 py-2.5">
            {text}
          </div>
          <CopyButton text={text} className={cn(COPY, "self-end")} />
        </div>
      )
    }
    case "agent": {
      const artifacts = onOpenArtifact ? extractArtifacts(entry.text) : []
      return (
        <div className="rise-in group -mb-4 flex flex-col text-[15px]">
          <Markdown text={entry.text} onOpenArtifact={onOpenArtifact} />
          {onOpenArtifact ? (
            <ArtifactCards
              artifacts={artifacts}
              activeArtifactPath={activeArtifactPath}
              onOpenArtifact={onOpenArtifact}
            />
          ) : null}
          <CopyButton text={entry.text} className={cn(COPY, "-ml-1.5 self-start")} />
        </div>
      )
    }
    case "error":
      return (
        <p role="alert" className="m-0 rounded-[var(--radius-m)] bg-bad-soft px-3.5 py-2.5 text-xs text-bad">
          {entry.text}
        </p>
      )
  }
}

const STEP_CARD =
  "rise-in flex min-w-0 items-center gap-2.5 rounded-[var(--radius-m)] border bg-card py-2 pl-3 pr-2.5 text-[13px]"

/** A run named in the transcript, read only once the catalog lists it (a prepare has no saved run yet). */
function useSavedRun(runId: string) {
  const card = useCatalog().data?.find((item) => item.run_id === runId)
  const run = useSearchRun(card ? runId : null).data?.search
  return { run, status: card?.status }
}

/**
 * The right edge of a step's card: "Showing now" on the step the results show, else a button that
 * goes back to it, waiting while the run or a turn is running.
 */
function StepAction({ runId, stepId, running }: { runId: string; stepId: string; running: boolean }) {
  const { run, status } = useSavedRun(runId)
  const step = run?.steps.find((saved) => saved.id === stepId)
  if (!run || !step) return null
  if (run.current_step === stepId)
    return <span className="shrink-0 px-1 text-xs font-semibold text-primary">Showing now</span>
  return (
    <Button
      size="sm"
      className="shrink-0"
      disabled={running || status === "running"}
      onClick={() => goBack(run, step)}
    >
      Go back to this
    </Button>
  )
}

/** One refinement: what it did, to what, and how many people it kept. */
function StepCard({
  step,
  running,
}: {
  step: Omit<SearchStep, "created_at"> & { run_id: string }
  running: boolean
}) {
  const { run } = useSavedRun(step.run_id)
  const current = run?.current_step === step.id
  return (
    <section aria-label="Refinement" className={cn(STEP_CARD, current ? "border-primary" : "border-line")}>
      <span aria-hidden="true" className="size-2 shrink-0 rounded-full bg-ok" />
      <p className="m-0 flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2 gap-y-1">
        <b className="font-semibold">{stepVerb(step)}</b>
        <span className="min-w-0">{step.criteria ?? run?.title}</span>
        <span className="text-muted-foreground">{stepCount(step)}</span>
      </p>
      <StepAction runId={step.run_id} stepId={step.id} running={running} />
    </section>
  )
}

/** A refinement that failed or was stopped: what it tried, and a retry until it ran again. */
function FailedCard({
  failed,
  retried,
  running,
}: {
  failed: FailedRefine
  retried: boolean
  running: boolean
}) {
  const status = useCatalog().data?.find((card) => card.run_id === failed.runId)?.status
  const retry = () =>
    void runCommand(failed.command).then((started) =>
      started ? undefined : send(`Try the refinement again: ${failed.criteria ?? "the last one"}`),
    )
  return (
    <section aria-label="Refinement" className={cn(STEP_CARD, "border-line")}>
      <span aria-hidden="true" className="size-2 shrink-0 rounded-full bg-bad" />
      <p className="m-0 flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2 gap-y-1">
        <b className="font-semibold">Refine failed</b>
        {failed.criteria ? <span className="min-w-0">{failed.criteria}</span> : null}
        {failed.error ? <span className="min-w-0 text-muted-foreground">{failed.error}</span> : null}
      </p>
      {retried ? null : (
        <Button size="sm" className="shrink-0" disabled={running || status === "running"} onClick={retry}>
          Retry
        </Button>
      )}
    </section>
  )
}

/** A `rerank --use` in the chat: where the results went back to, never the command. */
function WentBackLine({ back }: { back: WentBack }) {
  const { run } = useSavedRun(back.runId)
  const step = run?.steps.find((saved) => saved.id === back.stepId)
  if (!run || !step) return null
  return (
    <p className="m-0 flex items-center gap-2 text-xs text-muted-foreground before:h-px before:flex-1 before:bg-line after:h-px after:flex-1 after:bg-line">
      Went back to {stepLabel(run.title, step)}
    </p>
  )
}

export function Transcript({
  entries,
  running,
  onOpenArtifact,
  activeArtifactPath,
}: {
  entries: Entry[]
  running: boolean
  onOpenArtifact?: (path: string) => void
  activeArtifactPath?: string | null
}) {
  // The app's own note to the agent after Run Search is not something the user said.
  const turns = group(entries.filter((entry) => !isRunNote(entry)))
  // Only the newest search card asks Execute or Modify, while the agent waits and until the
  // search ran after it (its run printed a result): then the card is the search's record. Other
  // commands after the card (logging an edit beside the prepare) leave it asking.
  const newest = turns.filter((turn) => turn.kind === "search").at(-1)
  const ranSince = turns
    .slice(newest ? turns.indexOf(newest) + 1 : turns.length)
    .some((turn) => turn.kind === "work" && turn.entries.some(ranSearch))
  const asking = !running && !ranSince
  // A search card goes back to its own run's search, once that run has saved steps.
  const searchAction = (search: PreparedSearch): ReactNode =>
    search.run !== null ? <StepAction runId={search.run} stepId="s1" running={running} /> : null
  return (
    <>
      {turns.map((turn, at) => {
        if (turn.kind === "say") {
          // The agent's question belongs to the card that is asking: it goes when its buttons go.
          if (turn.entry.kind !== "agent" || !turn.entry.text.includes(ASKS))
            return (
              <Say
                key={turn.entry.id}
                entry={turn.entry}
                onOpenArtifact={onOpenArtifact}
                activeArtifactPath={activeArtifactPath}
              />
            )
          if (asking && newest && at > turns.indexOf(newest))
            return (
              <Say
                key={turn.entry.id}
                entry={turn.entry}
                onOpenArtifact={onOpenArtifact}
                activeArtifactPath={activeArtifactPath}
              />
            )
          const text = turn.entry.text.replace(ASKS, "").trim()
          return text ? (
            <Say
              key={turn.entry.id}
              entry={{ ...turn.entry, text }}
              onOpenArtifact={onOpenArtifact}
              activeArtifactPath={activeArtifactPath}
            />
          ) : null
        }
        if (turn.kind === "search")
          return (
            <SearchCard
              key={turn.id}
              search={turn.search}
              actions={asking && turn === newest}
              step={searchAction(turn.search)}
            />
          )
        if (turn.kind === "step") return <StepCard key={turn.id} step={turn.step} running={running} />
        if (turn.kind === "back") return <WentBackLine key={turn.id} back={turn.back} />
        if (turn.kind === "failed")
          return <FailedCard key={turn.id} failed={turn.failed} retried={turn.retried} running={running} />
        const visibleEntries = turn.entries.filter(isVisibleWorkEntry)
        if (visibleEntries.length === 0) return null
        return (
          // Folded to one line until the reader asks for the commands behind it.
          <details key={turn.id} className="rise-in group/work">
            <summary className={WORK_LINE}>
              <TerminalIcon className="size-3.5 shrink-0 text-faint" />
              <span className="min-w-0 truncate">{workSummary(visibleEntries)}</span>
              {visibleEntries.some((entry) => "status" in entry && entry.status === "running") ? (
                <Spinner className="text-muted-foreground" />
              ) : null}
              <svg
                viewBox="0 0 16 16"
                aria-hidden="true"
                className="size-3 shrink-0 text-faint transition-transform duration-fast group-open/work:rotate-180"
              >
                <path
                  d="M4 6l4 4 4-4"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.6"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </summary>
            <ol
              aria-label="Work"
              className="m-0 mt-2 list-none divide-y divide-line overflow-hidden rounded-[var(--radius-m)] border border-line bg-card p-0"
            >
              {visibleEntries.map((entry) => (
                <li key={entry.id}>
                  <WorkRow entry={entry} />
                </li>
              ))}
            </ol>
          </details>
        )
      })}
    </>
  )
}
