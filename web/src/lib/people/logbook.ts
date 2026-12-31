// The Logbook reader's route and its reading of saved messages: days, times, senders.

import type { LogbookConversation, LogbookEntry, LogbookMessage, LogbookParticipant } from "@/lib/api/logbook"
import { plural } from "@/lib/copy"
import { isRecord } from "@/lib/utils"
import type { RefreshSettings } from "@/types/refresh"

import { LOGBOOK, sentence } from "./copy"

/** Nested under /people so the People list stays mounted behind the reader. */
export const LOGBOOK_PATH = "/people/logbook"
/** The Logbook page's list, and the reader nested under it the same way. */
export const LOGBOOK_LIST_PATH = "/logbook"
export const LOGBOOK_READ_PATH = "/logbook/read"
const ENTRY_PARAM = "entry"

/** The reader at `path` over these saved entries; none reads every saved entry. */
export function readerHref(slugs: readonly string[], path: string = LOGBOOK_PATH): string {
  const query = new URLSearchParams(slugs.map((slug) => [ENTRY_PARAM, slug])).toString()
  return query ? `${path}?${query}` : path
}

/** The history state a reader opened from the list it covers carries: Back returns there. */
export interface ReaderState {
  fromList: boolean
}

export function openedFromList(state: unknown): boolean {
  return isRecord(state) && state.fromList === true
}

export function readerScope(params: URLSearchParams): string[] {
  return params.getAll(ENTRY_PARAM)
}

/** The entries in scope in the order asked; every entry, most recent first, when unscoped. */
export function scopedEntries(entries: readonly LogbookEntry[], scope: readonly string[]): LogbookEntry[] {
  if (scope.length) {
    const bySlug = new Map(entries.map((entry) => [entry.slug, entry]))
    return scope.flatMap((slug) => bySlug.get(slug) ?? [])
  }
  return [...entries].sort((a, b) => (b.last_at ?? "").localeCompare(a.last_at ?? ""))
}

// The producer's sender for the owner's own messages (logbook_sources.py).
const OWNER_SENDER = "me"

// Every item carries its month ("2024-09", or UNDATED) so the timeline can follow the scroll.
export type ReaderItem =
  | { kind: "day"; key: string; month: string; label: string }
  | {
      kind: "message"
      key: string
      month: string
      message: LogbookMessage
      time: string
      sender: string | null
    }

const UNDATED = "undated"

const DAY = new Intl.DateTimeFormat("en-US", {
  weekday: "short",
  month: "short",
  day: "numeric",
  year: "numeric",
  timeZone: "UTC",
})
const TIME = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", timeZone: "UTC" })

// "YYYY-MM-DD HH:MM" as the archive saved it, read as written: no timezone is converted.
const SAVED_AT = /^(\d{4})-(\d{2})-(\d{2})(?: (\d{2}):(\d{2}))?$/

function savedDate(at: string): { day: string; date: Date; timed: boolean } | null {
  const parts = SAVED_AT.exec(at)
  if (!parts) return null
  const [, year, month, day, hour, minute] = parts
  const date = new Date(
    Date.UTC(Number(year), Number(month) - 1, Number(day), Number(hour ?? 0), Number(minute ?? 0)),
  )
  return { day: at.slice(0, 10), date, timed: hour !== undefined }
}

export function senderName(sender: string): string {
  return sender === OWNER_SENDER ? "You" : sender
}

export type MessageOrder = "newest" | "oldest"

/**
 * The conversation as the reader lists it: a day line before each new day, and the sender
 * named only when it changes within a day. Undated messages keep their place under "No date"
 * (at the end when ordered newest-first).
 */
export function readerItems(
  messages: readonly LogbookMessage[],
  order: MessageOrder = "oldest",
): ReaderItem[] {
  const ordered =
    order === "newest"
      ? messages
          .map((message, position) => ({ message, position }))
          .sort((a, b) => {
            const aAt = a.message.at
            const bAt = b.message.at
            if (!aAt && !bAt) return b.position - a.position
            if (!aAt) return 1
            if (!bAt) return -1
            if (aAt !== bAt) return bAt > aAt ? 1 : -1
            return b.position - a.position
          })
      : messages.map((message, position) => ({ message, position }))
  const items: ReaderItem[] = []
  let lastDay: string | null = null
  let lastSender: string | null = null
  for (const { message, position } of ordered) {
    const saved = savedDate(message.at)
    const day = saved?.day ?? UNDATED
    const month = saved ? day.slice(0, 7) : UNDATED
    if (day !== lastDay) {
      items.push({
        kind: "day",
        key: `day-${position}`,
        month,
        label: saved ? DAY.format(saved.date) : "No date",
      })
      lastDay = day
      lastSender = null
    }
    items.push({
      kind: "message",
      key: `message-${position}`,
      month,
      message,
      time: saved?.timed ? TIME.format(saved.date) : "",
      sender: message.sender === lastSender ? null : senderName(message.sender),
    })
    lastSender = message.sender
  }
  return items
}

/** One month of a conversation on the timeline, where it first appears in the reader's items. */
export interface ReaderMonth {
  key: string
  // "2024", or "" for undated messages.
  year: string
  // "Sep", or "No date".
  label: string
  // The item the jump lands on: the month's first day line.
  index: number
  messages: number
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

/** Each month the saved messages fall in, in reading order; a month appended out of date order
 *  (sync adds backfilled history at the end) keeps its first position and counts every message. */
export function readerMonths(items: readonly ReaderItem[]): ReaderMonth[] {
  const months = new Map<string, ReaderMonth>()
  items.forEach((item, index) => {
    let month = months.get(item.month)
    if (!month) {
      const undated = item.month === UNDATED
      month = {
        key: item.month,
        year: undated ? "" : item.month.slice(0, 4),
        label: undated ? "No date" : (MONTHS[Number(item.month.slice(5, 7)) - 1] ?? item.month),
        index,
        messages: 0,
      }
      months.set(item.month, month)
    }
    if (item.kind === "message") month.messages += 1
  })
  return [...months.values()]
}

/** The months under their years, in reading order. */
export function monthsByYear(months: readonly ReaderMonth[]): [string, ReaderMonth[]][] {
  const years = new Map<string, ReaderMonth[]>()
  for (const month of months) years.set(month.year, [...(years.get(month.year) ?? []), month])
  return [...years]
}

// Full dates of saved timestamps in UTC, as the messages' own days are read.
const FULL_DATE = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  timeZone: "UTC",
})
const UPDATED_AT = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  hour: "numeric",
  minute: "2-digit",
})

function savedFullDate(value: string): string {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : FULL_DATE.format(date)
}

/** "Sep 12, 2023 – Dec 30, 2026", one date when both ends share the same day, "" with no dates. */
export function span(first: string | null, last: string | null): string {
  const from = first ? savedFullDate(first) : ""
  const to = last ? savedFullDate(last) : ""
  if (!from || !to || from === to) return from || to
  return `${from} – ${to}`
}

/** Per-channel conversation totals summed across the given logbook entries. */
export function channelCounts(entries: readonly LogbookEntry[]): Record<string, number> {
  const counts: Record<string, number> = {}
  for (const entry of entries) {
    for (const [channel, count] of Object.entries(entry.channel_counts)) {
      if (count > 0) counts[channel] = (counts[channel] ?? 0) + count
    }
  }
  return counts
}

/** "Updated Dec 30, 2026, 2:15 PM", or "" when missing or unparseable. */
export function formatUpdatedAt(value: string | null | undefined): string {
  if (!value) return ""
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ""
  return `${LOGBOOK.updatedPrefix} ${UPDATED_AT.format(date)}`
}

/** "Auto-refreshes daily at 9:00 AM", "Auto-refresh off", or "" when refresh settings are unavailable. */
export function formatRefreshCadence(settings: RefreshSettings | null | undefined): string {
  if (!settings) return ""
  if (!settings.enabled) return LOGBOOK.autoRefreshOff
  return `${LOGBOOK.autoRefreshPrefix} ${settings.summary.trim() || settings.frequency}`
}

/** A conversation's name: the thread subject, the group's name, or "WhatsApp direct messages". */
export function conversationTitle({ kind, title, channel }: LogbookConversation): string {
  if (kind === "dm") return `${sentence(channel)} direct messages`
  if (title) return title
  return kind === "group" ? "Group chat" : "No subject"
}

/** "312 messages · Mar 2019 – Sep 2026". */
export function conversationMeta(conversation: LogbookConversation): string {
  const when = span(conversation.first_at, conversation.last_at)
  return [plural(conversation.messages, "message"), when].filter(Boolean).join(" · ")
}

/** The conversations whose name holds the text and whose channel is picked (none picked: any). */
export function filterConversations(
  conversations: readonly LogbookConversation[],
  text: string,
  channels: ReadonlySet<string>,
): LogbookConversation[] {
  const needle = text.trim().toLowerCase()
  return conversations.filter(
    (conversation) =>
      (!channels.size || channels.has(conversation.channel)) &&
      (!needle || conversationTitle(conversation).toLowerCase().includes(needle)),
  )
}

const ROLES = [
  ["from", "From"],
  ["to", "To"],
  ["cc", "Cc"],
  ["bcc", "Bcc"],
] as const

/** A thread's people by role, as the mail store lists them: From, To, Cc, Bcc; empty roles left out. */
export function participantRoles(
  participants: readonly LogbookParticipant[],
): { role: string; people: LogbookParticipant[] }[] {
  return ROLES.map(([role, label]) => ({
    role: label,
    people: participants.filter((person) => person.roles.includes(role)),
  })).filter(({ people }) => people.length)
}

/** Everyone who wrote in the saved messages, once each in first-seen order. */
export function messageSenders(messages: readonly LogbookMessage[]): string[] {
  return [...new Set(messages.map((message) => senderName(message.sender)))]
}

/** "Person · 1,204 messages" / "Group · 88 messages". */
export function entryMeta(entry: LogbookEntry): string {
  return `${entry.kind === "group" ? "Group" : "Person"} · ${plural(entry.messages, "message")}`
}
