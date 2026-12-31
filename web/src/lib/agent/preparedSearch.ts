// The search a chat's `search_network_pipeline.py prepare` made, before it runs: the last JSON
// object the command printed (emit, indent=2, so only it opens a line with `{`), known by its
// `primitive` rather than by the command line, which the agent may wrap in a script. The query is
// at its top; the filters, the role intent and the traits sit under `preview`; the local index adds
// the runtime notes. A prepare blocked on its extraction (`blocked_user_action`) carries its
// `runtime_blockers`.

import { isRecord } from "@/lib/utils"
import type { Entry } from "@/types/agent"
import type { FilterValue, SearchStep } from "@/types/searches"

const PRIMITIVE = "search_network_pipeline"

export interface SearchFilter {
  /** The payload's key, as an edit names it back to the agent: `metro_areas`. */
  key: string
  value: FilterValue
}

/** One of the expand step's traits: `VP of Finance`, `current` (or `past`, `all`), `role` when the step said. */
export interface SearchTrait {
  value: string
  temporal: string
  meaning?: string
  /** A filter shown as a trait (a hard trait): written from the filters, never LLM-scored. */
  hard?: boolean
  /** A hard trait's filter keys: removing the trait removes them. */
  keys?: string[]
}

export interface PreparedSearch {
  query: string
  /** The preview's filters, then its role intent (`semantic_query`, `bm25_queries`, …), in order. */
  filters: SearchFilter[]
  /** Empty when the preview carries none, as replies from older builds. */
  traits: SearchTrait[]
  notes: string[]
  /** Why the search cannot run as prepared; set only on a blocked prepare, which is never executed. */
  blockers: string[]
  /** Prepared on the local index (`mode: local_duckdb`): no investors and no set interactions. */
  local: boolean
  /** How many people the hard filters match, when the prepare counted them (the local index's pool estimate). */
  estimate: number | null
  /** The prepare's folder under `.powerpacks/search/`, where the card saves its edits; null elsewhere. */
  run: string | null
  /** The prepare's folder as printed, and the command that runs it; null when it printed none. */
  runDir: string | null
  executeCommand: string | null
}

/** The value as the payload holds it, or null for anything empty or of another shape. */
function filterValue(value: unknown): FilterValue | null {
  if (Array.isArray(value)) {
    const names = value.filter((item): item is string => typeof item === "string" && item.trim() !== "")
    return names.length > 0 ? names : null
  }
  if (typeof value === "string") return value.trim() === "" ? null : value
  if (typeof value === "number" || typeof value === "boolean") return value
  return null
}

function searchFilters(...sources: unknown[]): SearchFilter[] {
  const filters: SearchFilter[] = []
  for (const source of sources) {
    if (!isRecord(source)) continue
    for (const [key, raw] of Object.entries(source)) {
      const value = filterValue(raw)
      if (value !== null) filters.push({ key, value })
    }
  }
  return filters
}

/** The traits that carry a value and a temporal, with the meaning when the step gave one, and a
 *  hard trait's flag and filter keys. */
function searchTraits(value: unknown): SearchTrait[] {
  const traits: SearchTrait[] = []
  if (!Array.isArray(value)) return traits
  for (const trait of value) {
    if (isRecord(trait) && typeof trait.value === "string" && typeof trait.temporal === "string") {
      const parsed: SearchTrait = { value: trait.value, temporal: trait.temporal }
      if (typeof trait.meaning === "string") parsed.meaning = trait.meaning
      if (trait.hard === true) {
        parsed.hard = true
        parsed.keys = Array.isArray(trait.keys)
          ? trait.keys.filter((key): key is string => typeof key === "string")
          : []
      }
      traits.push(parsed)
    }
  }
  return traits
}

/** One line per item: the runtime notes, the blockers. */
function lines(value: unknown): string[] {
  return Array.isArray(value) ? value.map(String) : []
}

/** The last printed search-primitive JSON object and its character span in `output`, or null. */
function printedRange(output: string): [number, number, Record<string, unknown>] | null {
  // The object runs from its `{` line to its `}` line (nested ones are indented); the command's
  // stderr can land after it ("search: the first 172 are on the results page; …").
  const start = output.lastIndexOf("\n{") + 1
  const end = output.indexOf("\n}", start)
  const sliceEnd = end === -1 ? output.length : end + 2
  let value: unknown
  try {
    value = JSON.parse(output.slice(start, sliceEnd))
  } catch {
    return null
  }
  return isRecord(value) && value.primitive === PRIMITIVE ? [start, sliceEnd, value] : null
}

/** What the search primitive printed last, or null for any other command or output still arriving. */
function printed(entry: Entry): Record<string, unknown> | null {
  if (entry.kind !== "command") return null
  return printedRange(entry.output)?.[2] ?? null
}

/** True once the command that ran the search printed its result (its summary; a prepare prints a preview). */
export function ranSearch(entry: Entry): boolean {
  const value = printed(entry)
  return value !== null && !("preview" in value) && "summary" in value
}

// What the app tells the agent when a search it ran itself (Run Search, with no agent turn) ends,
// so the agent answers as it does after running one. The transcript never shows these as the user's.
const FINISHED = "Run Search finished: "
const FAILED = "Run Search failed: "

/** True for the app's own note to the agent after Run Search, which is not the user's message. */
export function isRunNote(entry: Entry): boolean {
  return entry.kind === "user" && (entry.text.startsWith(FINISHED) || entry.text.startsWith(FAILED))
}

/**
 * The note for the agent once this command, a search the app ran itself, has ended: how many people
 * it saved (its summary's `rows`), or that it failed. Null for any other command or one still running.
 */
export function runNote(entry: Entry | undefined): string | null {
  if (entry?.kind !== "command" || entry.status === "running") return null
  if (ranSearch(entry) && entry.status === "done") {
    const summary = printed(entry)?.summary
    const rows = isRecord(summary) && typeof summary.rows === "number" ? summary.rows : null
    const found = rows === null ? "" : ` and saved ${rows} ${rows === 1 ? "person" : "people"}`
    return `${FINISHED}the search above ran${found}; the results are open beside the chat. Reply briefly, as you do after running a search yourself. Do not run it again.`
  }
  const failed = entry.status === "failed" || (entry.exitCode ?? 0) !== 0
  if (!failed || !entry.command.includes("search_network_pipeline.py") || RERANK.test(entry.command))
    return null
  return `${FAILED}the search command above ended with an error. Tell me briefly what went wrong and what to do next. Do not run it again unless I ask.`
}

/** The question the agent asks under a prepared search's card. */
export const ASKS = "Search prepared. Execute or modify?"

/** The command's search, or null for any other command or output still arriving. */
export function preparedSearch(entry: Entry): PreparedSearch | null {
  const value = printed(entry)
  if (value === null || typeof value.query !== "string" || !isRecord(value.preview)) return null
  const preview = value.preview
  if (!isRecord(preview.filters)) return null

  const blockers = value.status === "blocked_user_action" ? lines(preview.runtime_blockers) : []
  return {
    query: value.query,
    filters: searchFilters(preview.filters, preview.role_title_intent),
    traits: searchTraits(preview.traits),
    notes: lines(preview.runtime_notes),
    blockers,
    local: value.mode === "local_duckdb",
    estimate:
      isRecord(preview.pool_estimate) && typeof preview.pool_estimate.matched_people === "number"
        ? preview.pool_estimate.matched_people
        : null,
    run:
      typeof value.payload_json === "string"
        ? (/\.powerpacks\/search\/([^/]+)\/[^/]+$/.exec(value.payload_json)?.[1] ?? null)
        : null,
    runDir: typeof value.payload_json === "string" ? value.payload_json.replace(/\/[^/]+$/, "") : null,
    executeCommand: typeof value.execute_command === "string" ? value.execute_command : null,
  }
}

// A refinement of a finished quick search: `rerank` prints the step it made (or, with `--use`, the
// step it went back to) as `{"primitive": …, "step": {run_id, id, parent, criteria, …}}`.
const RERANK = /search_network_pipeline\.py['"]?\s+rerank\b/
// Quoted any way the shell wrapper leaves it (`'"'"'`), the run dir relative or absolute.
const RUN_DIR = /--run-dir\s+\S*?\.powerpacks\/search\/([A-Za-z0-9._-]+)/
const USE = /\s--use\s+[^\w\s]*(\w+)/

/** The step a `rerank --use` command went back to; the command's output is not a card. */
export interface WentBack {
  runId: string
  stepId: string
}

/** The command's `rerank --use`, or null for any other command. */
export function wentBack(entry: Entry): WentBack | null {
  if (entry.kind !== "command" || !RERANK.test(entry.command)) return null
  const runId = RUN_DIR.exec(entry.command)?.[1]
  const stepId = USE.exec(entry.command)?.[1]
  return runId && stepId ? { runId, stepId } : null
}

/**
 * The step a finished `rerank --criteria` printed (a saved step, without its time, and its run), or
 * null for any other command or output still arriving.
 */
export function refineStep(entry: Entry): (Omit<SearchStep, "created_at"> & { run_id: string }) | null {
  if (wentBack(entry) !== null) return null
  const step = printed(entry)?.step
  if (
    !isRecord(step) ||
    typeof step.run_id !== "string" ||
    typeof step.id !== "string" ||
    typeof step.shown !== "number" ||
    typeof step.cost_usd !== "number"
  )
    return null
  return {
    run_id: step.run_id,
    id: step.id,
    parent: typeof step.parent === "string" ? step.parent : null,
    criteria: typeof step.criteria === "string" ? step.criteria : null,
    sql: typeof step.sql === "string" ? step.sql : null,
    query_type: typeof step.query_type === "string" ? step.query_type : null,
    shown: step.shown,
    scored: typeof step.scored === "number" ? step.scored : null,
    cost_usd: step.cost_usd,
  }
}

/** The card's verb: the search itself, a narrowing (filter) or a new order. */
export function stepVerb(step: Omit<SearchStep, "created_at">): string {
  if (step.parent === null) return "Searched"
  return step.query_type === "filter" ? "Narrowed" : "Re-ranked"
}

/** "N people", or "N of M people" for a filter step: those kept of those scored. */
export function stepCount(step: Omit<SearchStep, "created_at">): string {
  return step.query_type === "filter" && step.scored !== null
    ? `${step.shown} of ${step.scored} people`
    : `${step.shown} people`
}

// Quoted plainly or inside the shell wrapper's `'"'"'`; a bare word is the criteria too.
const CRITERIA = /\s--criteria\s+(?:'([^']*)'|"([^"]*)"|([^\s'"]+))/
const SHELL = /^\/bin\/(?:z|ba)?sh -lc '([\s\S]*)'$/

/** The command a `/bin/zsh -lc '…'` wrapper runs, so running it again does not nest a shell. */
export function unwrapped(command: string): string {
  const inner = SHELL.exec(command)?.[1]
  return inner === undefined ? command : inner.replaceAll(`'"'"'`, "'")
}

/** A `rerank --criteria` that failed or was stopped: its run, what it tried, why, and the command to run again. */
export interface FailedRefine {
  runId: string
  criteria: string | null
  error: string | null
  command: string
}

const MAX_FALLBACK_ERROR_CHARS = 200
const PURE_PUNCTUATION = /^[{}[\],^~`'"\\-]+$/
const PYTHON_EXCEPTION_LINE =
  /^(?:[A-Za-z_][\w.]*(?:Error|Exception)|SystemExit|KeyboardInterrupt|BaseException)\b(?::.*)?$/
const TRACEBACK_NOISE = /^(?:Traceback \(most recent call last\):|File ".*", line \d+|LINE \d+:)/

function stripAnsi(text: string): string {
  return text
    .split("\u001b[")
    .map((part, index) => (index === 0 ? part : part.replace(/^[0-9;]*[a-zA-Z]/, "")))
    .join("")
}

function isJsonContainer(text: string): boolean {
  if (!(text.startsWith("{") && text.endsWith("}")) && !(text.startsWith("[") && text.endsWith("]"))) {
    return false
  }
  try {
    const parsed: unknown = JSON.parse(text)
    return isRecord(parsed) || Array.isArray(parsed)
  } catch {
    return false
  }
}

function clampError(line: string): string {
  const compact = line.replace(/\s+/g, " ").trim()
  return compact.length <= MAX_FALLBACK_ERROR_CHARS
    ? compact
    : `${compact.slice(0, MAX_FALLBACK_ERROR_CHARS - 1).trimEnd()}…`
}

/** Concise non-JSON error line from command output when no structured `error` string was printed. */
function fallbackError(output: string): string | null {
  const range = printedRange(output)
  const withoutPrinted = range ? `${output.slice(0, range[0])}\n${output.slice(range[1])}` : output
  const cleaned = stripAnsi(withoutPrinted).trim()
  if (!cleaned || isJsonContainer(cleaned)) return null

  const reversed = cleaned
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line !== "" && !PURE_PUNCTUATION.test(line) && !isJsonContainer(line))
    .reverse()
  const chosen =
    reversed.find((line) => PYTHON_EXCEPTION_LINE.test(line)) ??
    reversed.find((line) => !TRACEBACK_NOISE.test(line)) ??
    reversed[0]
  return chosen === undefined ? null : clampError(chosen)
}

/** The command's failed refinement, or null for any other command or one still running. */
export function failedRefine(entry: Entry): FailedRefine | null {
  if (entry.kind !== "command" || !RERANK.test(entry.command) || USE.test(entry.command)) return null
  const failed = entry.status === "failed" || (entry.status === "done" && (entry.exitCode ?? 0) !== 0)
  const runId = RUN_DIR.exec(entry.command)?.[1]
  if (!failed || !runId) return null
  const command = unwrapped(entry.command)
  const match = CRITERIA.exec(command)
  const rawError = printed(entry)?.error
  const printedError = typeof rawError === "string" && rawError.trim() !== "" ? rawError.trim() : null
  return {
    runId,
    criteria: match?.[1] ?? match?.[2] ?? match?.[3] ?? null,
    error: printedError ?? fallbackError(entry.output),
    command,
  }
}
