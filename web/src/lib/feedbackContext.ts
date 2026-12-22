// Live focus context for the persistent bottom-right Feedback button: pages and drawers register
// what the user is currently looking at (a Person drawer, a Search candidate, a Search run, a
// Company, a Chat thread, a LinkedIn review card, or a Logbook entry) into prioritized slots.
// Closing a drawer automatically falls back to whatever is underneath without losing context.

import { useEffect, useId, useSyncExternalStore } from "react"

export type FeedbackSlot = "drawer" | "review" | "logbook" | "company" | "search" | "chat"

const PRIORITY: readonly FeedbackSlot[] = ["drawer", "review", "logbook", "company", "search", "chat"]

export interface PersonFocusData {
  parent_id: string
  name: string
  public_identifier: string
  linkedin_url?: string | null
  title: string
  company: string
  worth: string
  worth_source: string
  reason: string
  labels: readonly string[]
  confidence: number | null
  channels?: readonly string[]
  interactions?: number
  logbook?: string | null
}

export interface DirectoryPersonFocusData {
  scope: string
  person_id: string
  name: string
  title?: string | null
  location?: string | null
  linkedin_url?: string | null
  public_identifier?: string | null
  company_id?: string | null
  company_name?: string | null
  active_tab?: "profile" | "relationship"
  local_parent_id?: string | null
  operator_count?: number
}

export interface ReviewCardFocusData {
  parent_slug: string
  candidate_key: string
  person_name: string
  pending_linkedin_urls: readonly string[]
}

export interface ChatFocusData {
  thread_id: string | null
  title: string
  run_id: string | null
  artifact_path: string | null
  scope?: string | null
  model?: string | null
  effort?: string | null
  full_access?: boolean
  running?: boolean
  last_user_prompt?: string | null
  last_error?: string | null
}

export interface CompanyFocusData {
  id: string
  name: string
  scope: string
  people_query?: string | null
}

export interface LogbookFocusData {
  slug: string
  name: string
  conversation_path: string | null
  channel?: string | null
}

export type FeedbackFocus =
  | { kind: "person"; label: string; detail?: string; person: PersonFocusData }
  | { kind: "directory_person"; label: string; detail?: string; directory_person: DirectoryPersonFocusData }
  | {
      kind: "search_candidate"
      label: string
      detail?: string
      run_id: string
      run_title?: string
      person_id: string
      candidate_name: string
      linkedin_url?: string
    }
  | {
      kind: "search_run"
      label: string
      detail?: string
      run_id: string
      run_title: string
      pond_index?: number
      show_bad?: boolean
      filter_text?: string | null
    }
  | { kind: "company"; label: string; detail?: string; company: CompanyFocusData }
  | { kind: "review_card"; label: string; detail?: string; review: ReviewCardFocusData }
  | { kind: "chat"; label: string; detail?: string; chat: ChatFocusData }
  | { kind: "logbook"; label: string; detail?: string; logbook: LogbookFocusData }

export interface FeedbackContextPayload {
  kind: FeedbackFocus["kind"] | "page"
  page: string
  url: string
  label: string
  detail?: string
  person?: PersonFocusData
  directory_person?: DirectoryPersonFocusData
  run_id?: string
  run_title?: string
  pond_index?: number
  show_bad?: boolean
  filter_text?: string | null
  person_id?: string
  candidate_name?: string
  linkedin_url?: string
  company?: CompanyFocusData
  review?: ReviewCardFocusData
  chat?: ChatFocusData
  logbook?: LogbookFocusData
  active_scopes?: Record<string, { kind: FeedbackFocus["kind"]; label: string }>
}

interface SlotEntry {
  owner: string
  value: FeedbackFocus
}

let slots = new Map<FeedbackSlot, SlotEntry>()
const listeners = new Set<() => void>()

function emit(): void {
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => listeners.delete(listener)
}

function snapshot(): ReadonlyMap<FeedbackSlot, SlotEntry> {
  return slots
}

function clearSlot(slot: FeedbackSlot, owner: string): void {
  if (slots.get(slot)?.owner !== owner) return
  const next = new Map(slots)
  next.delete(slot)
  slots = next
  emit()
}

/** Register the active entity for `slot` while this component holds it open. */
export function useFeedbackScope(slot: FeedbackSlot, value: FeedbackFocus | null): void {
  const owner = useId()
  useEffect(() => {
    if (value === null) {
      clearSlot(slot, owner)
      return
    }
    const next = new Map(slots)
    next.set(slot, { owner, value })
    slots = next
    emit()
  }, [slot, owner, value])

  useEffect(() => {
    return () => clearSlot(slot, owner)
  }, [slot, owner])
}

/** Read the active feedback focus stack and build the payload sent to `POST /api/feedback`. */
export function useActiveFeedbackContext(pathname: string, search: string, pageLabel: string) {
  const current = useSyncExternalStore(subscribe, snapshot, snapshot)
  let primary: FeedbackFocus | null = null
  const activeScopes: Record<string, { kind: FeedbackFocus["kind"]; label: string }> = {}
  for (const slot of PRIORITY) {
    const entry = current.get(slot)?.value
    if (!entry) continue
    primary ??= entry
    activeScopes[slot] = { kind: entry.kind, label: entry.label }
  }
  const url = `${pathname}${search}`

  const buildPayload = (target: "primary" | "page"): FeedbackContextPayload => {
    const scopes = Object.keys(activeScopes).length > 0 ? { active_scopes: activeScopes } : {}
    if (target === "page" || primary === null) {
      return { kind: "page", page: pathname, url, label: pageLabel, ...scopes }
    }
    return {
      ...primary,
      page: pathname,
      url,
      ...scopes,
    }
  }

  return { primary, pageLabel, url, buildPayload }
}

/** Reset registered scopes (tests only). */
export function resetFeedbackContextForTest(): void {
  slots = new Map()
  emit()
}
