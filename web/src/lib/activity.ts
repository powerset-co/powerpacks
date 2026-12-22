// Semantic user activity trail for the Powerpacks app: captures high-signal actions (page views,
// searches, drawer opens, tab switches, outbound links, mutations, errors) in an in-memory ring
// buffer and flushes batches to `POST /api/activity` (`.powerpacks/desktop/activity.jsonl`).
//
// Identifiers and actions only — never raw mouse coordinates or message contents. Background
// flushing starts only when `startActivityFlush()` is mounted in App.tsx, so isolated component
// unit tests never emit unsolicited network requests.

import { outboundLink } from "@/lib/externalLinks"

export type ActivityKind =
  "page_view" | "search" | "drawer_open" | "drawer_close" | "tab_switch" | "link_open" | "action" | "error"

export type ActivityScalar = string | number | boolean | null
export type ActivityDetail = Record<string, ActivityScalar | undefined>

export interface ActivityEvent {
  at: string
  kind: ActivityKind
  page: string
  target?: string
  detail?: Record<string, ActivityScalar>
}

const ENDPOINT = "/api/activity"
const MAX_BUFFER = 200
const MAX_PENDING = 100
const FLUSH_BATCH_SIZE = 10
const FLUSH_INTERVAL_MS = 5_000
const MAX_FIELD_CHARS = 300
const DEDUPE_MS = 1_500
const SEARCH_COALESCE_MS = 3_000

interface StoredEvent {
  event: ActivityEvent
  ms: number
}

let buffer: StoredEvent[] = []
let pending: ActivityEvent[] = []
let autoFlushActive = false

function clip(value: string): string {
  return value.trim().slice(0, MAX_FIELD_CHARS)
}

function sanitizeDetail(raw?: ActivityDetail): Record<string, ActivityScalar> | undefined {
  if (!raw) return undefined
  const clean: Record<string, ActivityScalar> = {}
  let count = 0
  for (const [key, value] of Object.entries(raw)) {
    if (value === undefined) continue
    const name = clip(key)
    if (!name) continue
    if (typeof value === "string") {
      const text = clip(value)
      if (!text) continue
      clean[name] = text
    } else {
      clean[name] = value
    }
    count += 1
    if (count >= 16) break
  }
  return count > 0 ? clean : undefined
}

function currentPage(): string {
  if (typeof window === "undefined") return "/"
  return clip(`${window.location.pathname}${window.location.search}`) || "/"
}

function shouldCoalesce(previous: StoredEvent | undefined, next: ActivityEvent, nowMs: number): boolean {
  if (!previous) return false
  const prev = previous.event
  const elapsed = nowMs - previous.ms
  if (
    prev.kind === next.kind &&
    prev.page === next.page &&
    prev.target === next.target &&
    elapsed < DEDUPE_MS
  ) {
    return true
  }
  if (
    next.kind === "search" &&
    prev.kind === "search" &&
    prev.page === next.page &&
    prev.detail?.surface === next.detail?.surface &&
    elapsed < SEARCH_COALESCE_MS
  ) {
    return true
  }
  return false
}

/** Record one semantic user action. Coalesces rapid duplicates and debounced searches. */
export function recordActivity(
  kind: ActivityKind,
  target?: string,
  detail?: ActivityDetail,
  page?: string,
): void {
  const nowMs = Date.now()
  const at = new Date(nowMs).toISOString().replace(/\.\d{3}Z$/, "Z")
  const resolvedPage = page ? clip(page) : currentPage()
  if (!resolvedPage) return
  const cleanTarget = target ? clip(target) : ""
  const cleanDetail = sanitizeDetail(detail)
  const event: ActivityEvent = {
    at,
    kind,
    page: resolvedPage,
    ...(cleanTarget ? { target: cleanTarget } : {}),
    ...(cleanDetail ? { detail: cleanDetail } : {}),
  }

  const last = buffer.at(-1)
  if (shouldCoalesce(last, event, nowMs)) {
    buffer[buffer.length - 1] = { event, ms: nowMs }
    if (pending.length > 0 && pending[pending.length - 1] === last?.event) {
      pending[pending.length - 1] = event
    } else {
      pending.push(event)
    }
  } else {
    buffer.push({ event, ms: nowMs })
    if (buffer.length > MAX_BUFFER) buffer = buffer.slice(-MAX_BUFFER)
    pending.push(event)
    if (pending.length > MAX_PENDING) pending = pending.slice(-MAX_PENDING)
  }

  if (autoFlushActive && pending.length >= FLUSH_BATCH_SIZE) {
    void flushActivity()
  }
}

/** Take all unflushed events (used by feedback submission so the latest click rides immediately). */
export function drainPendingActivity(): ActivityEvent[] {
  if (pending.length === 0) return []
  const batch = pending
  pending = []
  return batch
}

/** Read the newest `limit` events from the in-memory session buffer. */
export function recentActivity(limit = 20): ActivityEvent[] {
  return buffer.slice(-limit).map(({ event }) => event)
}

/** Flush queued activity events to `POST /api/activity`. Quiet on failure. */
export async function flushActivity(options?: { beacon?: boolean }): Promise<void> {
  const events = drainPendingActivity()
  if (events.length === 0) return
  const payload = JSON.stringify({ events })
  try {
    if (options?.beacon && typeof navigator !== "undefined" && typeof navigator.sendBeacon === "function") {
      const ok = navigator.sendBeacon(ENDPOINT, new Blob([payload], { type: "application/json" }))
      if (ok) return
    }
    if (typeof fetch !== "function") return
    await fetch(ENDPOINT, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: payload,
      keepalive: true,
    })
  } catch {
    // Best-effort telemetry: never surface an error or block the user.
  }
}

/** Start periodic/pagehide flushing and global outbound-link tracking (mount once in App). */
export function startActivityFlush(): () => void {
  if (typeof window === "undefined") return () => undefined
  autoFlushActive = true
  const timer = window.setInterval(() => void flushActivity(), FLUSH_INTERVAL_MS)
  const onHide = () => {
    if (document.visibilityState === "hidden") void flushActivity({ beacon: true })
  }
  const onPageHide = () => void flushActivity({ beacon: true })
  const onLinkClick = (event: MouseEvent) => {
    if (event.button !== 0) return
    const anchor = outboundLink(event)
    if (!anchor) return
    const label = clip(anchor.getAttribute("aria-label") ?? anchor.textContent)
    recordActivity("link_open", anchor.href, label ? { label } : undefined)
  }
  document.addEventListener("visibilitychange", onHide)
  window.addEventListener("pagehide", onPageHide)
  // Capture phase so outbound links handled by routeExternalLinks (which calls preventDefault) still log.
  document.addEventListener("click", onLinkClick, true)
  return () => {
    autoFlushActive = false
    window.clearInterval(timer)
    document.removeEventListener("visibilitychange", onHide)
    window.removeEventListener("pagehide", onPageHide)
    document.removeEventListener("click", onLinkClick, true)
    void flushActivity({ beacon: true })
  }
}

/** Reset in-memory state (tests only). */
export function resetActivityForTest(): void {
  buffer = []
  pending = []
  autoFlushActive = false
}
