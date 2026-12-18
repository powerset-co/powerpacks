import { lookupOperatorAccounts, type OperatorAccountsDirectory } from "@/hooks/useOperatorAccounts"
import type { SetPersonOperator } from "@/lib/api/setPeople"
import { toChannel, type Channel } from "@/lib/channels"
import type { PersonAttribution } from "@/types/searches"

const CHANNEL_ORDER: readonly Channel[] = ["gmail", "whatsapp", "imessage", "linkedin", "x", "csv_import"]

export interface OperatorAttributionItem {
  operator_id: string
  operator_name: string
  channels: readonly Channel[]
  warmth: number | null
  emails: readonly string[]
  whatsapp_accounts: readonly string[]
  imessage_accounts: readonly string[]
}

/** Formats phone handles for WhatsApp/iMessage cleanly; leaves email addresses untouched. */
export function formatSourceAccount(channel: string, value: string): string {
  if (channel !== "whatsapp" && channel !== "imessage") return value
  const digits = value.replace(/\D/g, "")
  if (digits.length === 11 && digits.startsWith("1")) {
    return `+1 (${digits.slice(1, 4)}) ${digits.slice(4, 7)}-${digits.slice(7)}`
  }
  if (digits.length === 10) {
    return `+1 (${digits.slice(0, 3)}) ${digits.slice(3, 6)}-${digits.slice(6)}`
  }
  return value
}

function dedupeStrings(values: readonly (string | null | undefined)[]): string[] {
  const seen = new Set<string>()
  const out: string[] = []
  for (const raw of values) {
    const trimmed = (raw ?? "").trim()
    if (!trimmed) continue
    const key = trimmed.toLowerCase()
    if (seen.has(key)) continue
    seen.add(key)
    out.push(trimmed)
  }
  return out
}

function normalizeChannelList(rawChannels: readonly string[]): Channel[] {
  const present = new Set<Channel>()
  for (const raw of rawChannels) {
    const ch = toChannel(raw)
    if (ch) present.add(ch)
  }
  return CHANNEL_ORDER.filter((ch) => present.has(ch))
}

/** Sort operators warmest -> coolest, breaking ties by channel breadth then name. */
export function sortOperatorsByWarmth(
  operators: readonly OperatorAttributionItem[],
): OperatorAttributionItem[] {
  return [...operators].sort((a, b) => {
    const aw = a.warmth ?? -1
    const bw = b.warmth ?? -1
    if (bw !== aw) return bw - aw
    if (b.channels.length !== a.channels.length) return b.channels.length - a.channels.length
    return a.operator_name.localeCompare(b.operator_name)
  })
}

/**
 * Normalizes attribution data from `/api/companies/attribution`, search results, or SetPeople
 * fallback rows into one sorted list of operators with their channels, emails, and phone numbers.
 */
export function buildOperatorAttribution(
  attribution: PersonAttribution | null | undefined,
  fallbackOperators?: readonly SetPersonOperator[] | null,
  accountsDirectory?: OperatorAccountsDirectory,
): { operators: OperatorAttributionItem[]; topWarmth: number | null } {
  const byId = new Map<string, OperatorAttributionItem>()

  for (const op of attribution?.operators ?? []) {
    const linked = lookupOperatorAccounts(accountsDirectory, op.operator_id, op.operator_name)
    const channels = normalizeChannelList(op.channels)
    const emailsFromAttr = op.gmail_account_details.map((item) => item.email)
    const emails =
      emailsFromAttr.length > 0
        ? dedupeStrings(emailsFromAttr)
        : channels.includes("gmail")
          ? dedupeStrings(linked?.gmail ?? [])
          : []
    const whatsapp = channels.includes("whatsapp") ? dedupeStrings(linked?.whatsapp ?? []) : []
    const imessage = channels.includes("imessage") ? dedupeStrings(linked?.imessage ?? []) : []
    byId.set(op.operator_id, {
      operator_id: op.operator_id,
      operator_name: op.operator_name,
      channels,
      warmth: typeof op.warmth === "number" ? op.warmth : null,
      emails,
      whatsapp_accounts: whatsapp,
      imessage_accounts: imessage,
    })
  }

  for (const op of fallbackOperators ?? []) {
    const existing = byId.get(op.operator_id)
    const linked = lookupOperatorAccounts(accountsDirectory, op.operator_id, op.operator_name)
    const fallbackChannels = normalizeChannelList(op.source_channels)
    const fallbackEmails = dedupeStrings(op.gmail_accounts ?? [])
    if (existing) {
      const mergedChannels = normalizeChannelList([...existing.channels, ...fallbackChannels])
      const emails =
        existing.emails.length > 0
          ? existing.emails
          : fallbackEmails.length > 0
            ? fallbackEmails
            : mergedChannels.includes("gmail")
              ? dedupeStrings(linked?.gmail ?? [])
              : []
      byId.set(op.operator_id, {
        ...existing,
        channels: mergedChannels,
        emails,
        whatsapp_accounts:
          existing.whatsapp_accounts.length > 0
            ? existing.whatsapp_accounts
            : mergedChannels.includes("whatsapp")
              ? dedupeStrings(linked?.whatsapp ?? [])
              : [],
        imessage_accounts:
          existing.imessage_accounts.length > 0
            ? existing.imessage_accounts
            : mergedChannels.includes("imessage")
              ? dedupeStrings(linked?.imessage ?? [])
              : [],
      })
    } else {
      const emails =
        fallbackEmails.length > 0
          ? fallbackEmails
          : fallbackChannels.includes("gmail")
            ? dedupeStrings(linked?.gmail ?? [])
            : []
      byId.set(op.operator_id, {
        operator_id: op.operator_id,
        operator_name: op.operator_name,
        channels: fallbackChannels,
        warmth: null,
        emails,
        whatsapp_accounts: fallbackChannels.includes("whatsapp") ? dedupeStrings(linked?.whatsapp ?? []) : [],
        imessage_accounts: fallbackChannels.includes("imessage") ? dedupeStrings(linked?.imessage ?? []) : [],
      })
    }
  }

  const operators = sortOperatorsByWarmth([...byId.values()])
  const highestOperatorWarmth = operators.find((op) => op.warmth !== null)?.warmth ?? null
  const topWarmth = typeof attribution?.warmth === "number" ? attribution.warmth : highestOperatorWarmth
  return { operators, topWarmth }
}
