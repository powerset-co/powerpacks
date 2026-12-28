// The Agent page's open chat: one Codex thread, kept at module level so it survives switching
// pages. `reduce` folds Codex events into the transcript; the actions below are the only writers.

import { useEffect, useSyncExternalStore } from "react"

import {
  answerApproval,
  fetchDefaults,
  fetchModels,
  interruptTurn,
  onAgentEvent,
  onApproval,
  onCodexExit,
  openThread,
  runShellCommand,
  startThread,
  startTurn,
  type TurnChoice,
} from "@/lib/api/codex"
import { errorText } from "@/lib/api/http"
import { resolveChoice } from "@/lib/agent/models"
import { runNote } from "@/lib/agent/preparedSearch"
import { readStored, writeStored } from "@/lib/storage"
import type { AgentEvent, Approval, ApprovalChoice, Entry } from "@/types/agent"
import type { ChatScope } from "@/types/searches"

export interface AgentState {
  threadId: string | null
  turnId: string | null
  running: boolean
  /** True while a past chat's history loads. */
  loading: boolean
  entries: Entry[]
  approvals: Approval[]
  /** Commands run without asking; remembered on this Mac. */
  fullAccess: boolean
  /** A saved search opened from the sidebar; the chat's first message is about it. */
  searchRun: string | null
  /** The model and effort the next turn runs with; null is Codex's default. Remembered on this Mac. */
  model: string | null
  effort: string | null
  /** Where this chat searches, pinned at its first message: a set or this Mac's local index. Null
   *  until picked (a new chat takes the last pick), or for a chat from before scopes. */
  scope: ChatScope | null
}

export const EMPTY_AGENT: AgentState = {
  threadId: null,
  turnId: null,
  running: false,
  loading: false,
  entries: [],
  approvals: [],
  fullAccess: false,
  searchRun: null,
  model: null,
  effort: null,
  scope: null,
}

let localIds = 0
function localId(prefix: string): string {
  localIds += 1
  return `${prefix}-${localIds}`
}

function upsert(entries: Entry[], entry: Entry): Entry[] {
  const index = entries.findIndex(({ id }) => id === entry.id)
  if (index === -1) return [...entries, entry]
  return entries.map((current, at) => (at === index ? entry : current))
}

function appendDelta(entry: Entry, field: "text" | "output", delta: string): Entry {
  if (field === "output" && entry.kind === "command") return { ...entry, output: entry.output + delta }
  if (field === "text" && (entry.kind === "agent" || entry.kind === "reasoning"))
    return { ...entry, text: entry.text + delta }
  return entry
}

function failed(state: AgentState, text: string): AgentState {
  const last = state.entries.at(-1)
  // Codex reports a failed turn twice (an error, then the turn's end): show it once.
  if (last?.kind === "error" && last.text === text)
    return { ...state, running: false, loading: false, turnId: null }
  return {
    ...state,
    running: false,
    loading: false,
    turnId: null,
    entries: [...state.entries, { kind: "error", id: localId("error"), text }],
  }
}

/** The transcript after one Codex event; events for another thread change nothing. */
export function reduce(state: AgentState, event: AgentEvent): AgentState {
  if ("threadId" in event && (state.threadId === null || event.threadId !== state.threadId)) return state
  switch (event.type) {
    case "turnStarted":
      return { ...state, running: true, turnId: event.turnId }
    case "turnCompleted": {
      const done = { ...state, running: false, turnId: null, approvals: [] }
      return event.error === null ? done : failed(done, event.error)
    }
    case "item":
      return { ...state, entries: upsert(state.entries, event.entry) }
    case "delta":
      return {
        ...state,
        entries: state.entries.map((entry) =>
          entry.id === event.itemId ? appendDelta(entry, event.field, event.delta) : entry,
        ),
      }
    case "error":
      return event.willRetry ? state : failed(state, event.message)
    case "loginCompleted":
    case "accountUpdated":
      return state
  }
}

const FULL_ACCESS_KEY = "powerpacks.agent.fullAccess"
const MODEL_KEY = "powerpacks.agent.model"
const EFFORT_KEY = "powerpacks.agent.effort"
// The open chat, so leaving the page or relaunching the app reopens it.
const OPEN_CHAT_KEY = "powerpacks.agent.openChat"
// The last chat's scope, so a new chat starts where the last one searched.
const SCOPE_KEY = "powerpacks.agent.scope"

function recalledScope(): ChatScope | null {
  try {
    const raw: unknown = JSON.parse(recalled(SCOPE_KEY) || "null")
    if (raw && typeof raw === "object" && "set_id" in raw && typeof raw.set_id === "string")
      return { set_id: raw.set_id }
    if (raw && typeof raw === "object" && "local_db" in raw && typeof raw.local_db === "string")
      return { local_db: raw.local_db }
  } catch {
    // An unreadable pick is no pick.
  }
  return null
}

function remember(key: string, value: string): void {
  try {
    localStorage.setItem(key, value)
  } catch {
    // Storage can be unavailable; the value still holds for this session.
  }
}

function recalled(key: string): string {
  try {
    return localStorage.getItem(key) ?? ""
  } catch {
    return ""
  }
}

let state: AgentState = {
  ...EMPTY_AGENT,
  fullAccess: recalled(FULL_ACCESS_KEY) === "1",
  scope: recalledScope(),
  model: recalled(MODEL_KEY) || null,
  effort: recalled(EFFORT_KEY) || null,
}
let activeId: string | null = null
let draft: AgentState = state
let draftId = 0
let runningThreads: ReadonlySet<string> = new Set()
const threads = new Map<string, AgentState>()
const [loaded, direct, stopped] = [new Set<string>(), new Set<string>(), new Set<string>()]
const listeners = new Set<() => void>()

const prefs = () => ({ fullAccess: state.fullAccess, model: state.model, effort: state.effort })
const blank = (p: Partial<AgentState> = {}): AgentState => ({ ...EMPTY_AGENT, ...prefs(), ...p })
const onDraft = (id: number): boolean => activeId === null && draftId === id

function set(next: AgentState): void {
  state = next
  if (activeId === null) draft = next
  for (const listener of listeners) listener()
}

function sync(activeChanged: boolean): void {
  const next = new Set([...threads].filter(([, t]) => t.running).map(([id]) => id))
  const runningChanged = next.size !== runningThreads.size || [...next].some((id) => !runningThreads.has(id))
  if (activeChanged) state = { ...((activeId ? threads.get(activeId) : draft) ?? draft), ...prefs() }
  if (runningChanged) runningThreads = next
  if (activeChanged || runningChanged) for (const listener of listeners) listener()
}

function setThread(threadId: string, next: AgentState): void {
  if (threads.get(threadId) === next) return
  threads.set(threadId, next)
  sync(activeId === threadId)
}

function failThread(threadId: string, error: unknown): void {
  const cur = threads.get(threadId)
  if (cur) setThread(threadId, failed(cur, errorText(error)))
}

let wired = false
function wire(): void {
  if (wired) return
  wired = true
  const reopen = recalled(OPEN_CHAT_KEY)
  if (reopen && activeId === null && !draft.running) void openChat(reopen)
  onAgentEvent((event) => {
    if (!("threadId" in event) || !event.threadId) return
    const { threadId } = event
    const prev = threads.get(threadId) ?? blank({ threadId })
    const next = reduce(prev, event)
    if (next === prev && threads.has(threadId)) return
    setThread(threadId, next)
    // A search the app ran itself has no agent turn: when it ends, the agent is told so it replies.
    if (event.type !== "turnCompleted" || !direct.has(threadId) || next.running) return
    direct.delete(threadId)
    const note = event.error === null && !stopped.delete(threadId) ? runNote(next.entries.at(-1)) : null
    if (note) void send(note, threadId)
  })
  onApproval((approval) => {
    // A turn started before Full access was switched on still asks; approve it for the chat.
    // A change to the email archive always asks.
    if (state.fullAccess && approval.kind !== "tool") return void answerApproval(approval, "session")
    const owner =
      approval.threadId !== null && approval.threadId !== ""
        ? approval.threadId
        : runningThreads.size === 1
          ? ([...runningThreads][0] ?? null)
          : null
    if (!owner) return void answerApproval(approval, "decline")
    const cur = threads.get(owner) ?? blank({ threadId: owner })
    setThread(owner, { ...cur, approvals: [...cur.approvals, approval] })
  })
  onCodexExit(() => {
    const had = (activeId ? threads.get(activeId) : undefined) ?? (draft.running ? draft : undefined)
    for (const s of [threads, loaded, direct, stopped]) s.clear()
    if (had) {
      activeId = null
      draftId += 1
      const msg = "Codex stopped. Send again to start a new chat."
      draft = failed({ ...had, threadId: null, approvals: [] }, msg)
    }
    sync(Boolean(had))
  })
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

/** The open chat; listening to Codex starts with the first reader. */
export function useAgent(): AgentState {
  useEffect(wire, [])
  return useSyncExternalStore(subscribe, () => state)
}

/** Threads with a turn running right now, including ones continuing in the background. */
export function useRunningThreads(): ReadonlySet<string> {
  useEffect(wire, [])
  return useSyncExternalStore(subscribe, () => runningThreads)
}

/** What the model picker shows: every turn runs exactly that model and effort. */
async function pickerChoice(): Promise<TurnChoice> {
  const [list, defaults] = await Promise.all([fetchModels(), fetchDefaults()])
  const choice = resolveChoice(list, state, defaults)
  return { model: choice?.model.id ?? null, effort: choice?.effort ?? null }
}

export async function send(message: string, targetId: string | null = activeId): Promise<void> {
  const originId = draftId
  const cur = targetId ? threads.get(targetId) : draft
  if (!cur) return
  const { scope, searchRun } = cur
  // A chat opened from a saved search names its folder, so Codex reads it and the chat keeps it.
  const text =
    !targetId && searchRun
      ? `About the search saved in .powerpacks/deep-search/${searchRun}: ${message}`
      : message
  const seeded: Entry[] = [...cur.entries, { kind: "user", id: localId("user"), text }]
  if (targetId) setThread(targetId, { ...cur, running: true, entries: seeded })
  else set({ ...cur, running: true, entries: seeded })
  wire()
  let threadId = targetId
  try {
    if (!threadId) {
      threadId = await startThread(scope)
      loaded.add(threadId)
      const still = onDraft(originId)
      const prev = threads.get(threadId)
      const entries = [...(still ? draft.entries : seeded), ...(prev?.entries ?? [])]
      threads.set(threadId, { ...(prev ?? blank({ threadId })), running: true, scope, searchRun, entries })
      if (still) {
        activeId = threadId
        draftId += 1
        draft = blank({ scope: recalledScope() })
      }
      sync(still)
    }
    if (activeId === threadId) remember(OPEN_CHAT_KEY, threadId)
    if (searchRun) writeStored("local", `search-thread:${searchRun}`, threadId)
    await startTurn(threadId, text, state.fullAccess, await pickerChoice())
  } catch (error: unknown) {
    if (threadId) failThread(threadId, error)
    else if (onDraft(originId)) set(failed(draft, errorText(error)))
  }
}

/** A search pipeline command run on the open chat straight away, with no model turn; false when it did not start. */
export async function runCommand(command: string): Promise<boolean> {
  wire()
  const threadId = activeId
  if (threadId === null) return false
  try {
    await runShellCommand(threadId, command)
    direct.add(threadId)
    stopped.delete(threadId)
    return true
  } catch {
    return false
  }
}

export async function stop(): Promise<void> {
  const thread = activeId ? threads.get(activeId) : undefined
  if (!thread?.threadId || !thread.turnId) return
  stopped.add(thread.threadId)
  await interruptTurn(thread.threadId, thread.turnId)
}

export async function answer(approval: Approval, choice: ApprovalChoice): Promise<void> {
  const target =
    (approval.threadId && threads.has(approval.threadId) ? approval.threadId : null) ??
    [...threads.values()].find((t) => t.approvals.some((a) => a.requestId === approval.requestId))
      ?.threadId ??
    activeId
  const cur = target ? threads.get(target) : undefined
  const keep = ({ requestId }: Approval) => requestId !== approval.requestId
  if (target && cur) setThread(target, { ...cur, approvals: cur.approvals.filter(keep) })
  try {
    await answerApproval(approval, choice)
  } catch (error: unknown) {
    if (target) failThread(target, error)
  }
}

/** Turning it on also approves whatever is already waiting; it applies from the next message. */
/** The model for the next turns; the effort resets to that model's own default. */
export function setModel(model: string | null): void {
  set({ ...state, model, effort: null })
  remember(MODEL_KEY, model ?? "")
  remember(EFFORT_KEY, "")
}

export function setEffort(effort: string | null): void {
  set({ ...state, effort })
  remember(EFFORT_KEY, effort ?? "")
}

export async function setFullAccess(on: boolean): Promise<void> {
  const waiting = on ? state.approvals : []
  set({ ...state, fullAccess: on })
  remember(FULL_ACCESS_KEY, on ? "1" : "")
  for (const approval of waiting) await answer(approval, "session")
}

/** Where the next chat searches; a chat that has started (or is sending its first message) keeps its scope. */
export function setScope(scope: ChatScope): void {
  if (state.threadId !== null || state.running) return
  set({ ...state, scope })
  remember(SCOPE_KEY, JSON.stringify(scope))
}

/** Clears the screen; the next message starts a new thread. A running turn carries on in Codex. */
export function newChat(): void {
  activeId = null
  draftId += 1
  set(blank({ scope: recalledScope() }))
  remember(OPEN_CHAT_KEY, "")
}

/** Shows a saved search beside a new chat about it. */
export function openSearch(runId: string): void {
  activeId = null
  draftId += 1
  set(blank({ searchRun: runId, scope: recalledScope() }))
  remember(OPEN_CHAT_KEY, "")
  const saved = readStored("local", `search-thread:${runId}`, (value) =>
    typeof value === "string" ? value : null,
  )
  if (saved) void openChat(saved, runId)
}

/** Opens a past chat with its history; later messages continue it. */
export async function openChat(threadId: string, searchRun: string | null = null): Promise<void> {
  const cur = threads.get(threadId)
  if (threadId === activeId) {
    if (cur && searchRun && cur.searchRun !== searchRun) setThread(threadId, { ...cur, searchRun })
    return
  }
  remember(OPEN_CHAT_KEY, threadId)
  const cached = Boolean(cur && (loaded.has(threadId) || cur.running || cur.loading))
  const next = cur ?? blank({ threadId })
  threads.set(threadId, { ...next, searchRun: searchRun ?? next.searchRun, loading: !cached || next.loading })
  activeId = threadId
  wire()
  sync(true)
  if (cached) return
  try {
    const { entries, scope } = await openThread(threadId)
    const latest = threads.get(threadId)
    if (!latest) return
    loaded.add(threadId)
    const keep = latest.running
    setThread(threadId, {
      ...latest,
      entries: keep ? latest.entries : entries,
      scope: keep ? (latest.scope ?? scope) : scope,
      loading: false,
    })
  } catch (error: unknown) {
    failThread(threadId, error)
  }
}
