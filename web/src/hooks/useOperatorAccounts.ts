import { useQuery } from "@tanstack/react-query"
import { useMemo } from "react"

import { fetchLeaderboard, type LeaderboardSourceKey } from "@/lib/api/team"

export type OperatorLinkedAccounts = Partial<Record<LeaderboardSourceKey, readonly string[]>>

export interface OperatorAccountsDirectory {
  byId: ReadonlyMap<string, OperatorLinkedAccounts>
  byName: ReadonlyMap<string, OperatorLinkedAccounts>
  currentUserOperatorId?: string | null
}

const EMPTY_DIRECTORY: OperatorAccountsDirectory = {
  byId: new Map(),
  byName: new Map(),
  currentUserOperatorId: null,
}

function normalizeName(name: string): string {
  return name.trim().toLowerCase()
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null
}

function extractAccounts(payload: unknown): OperatorAccountsDirectory {
  if (!isRecord(payload) || !Array.isArray(payload.entries) || payload.entries.length === 0) {
    return EMPTY_DIRECTORY
  }
  const byId = new Map<string, OperatorLinkedAccounts>()
  const byName = new Map<string, OperatorLinkedAccounts>()
  let currentUserOperatorId: string | null = null
  for (const entry of payload.entries) {
    if (!isRecord(entry)) continue
    if (entry.is_current_user === true && typeof entry.operator_id === "string" && entry.operator_id) {
      currentUserOperatorId = entry.operator_id
    }
    if (!isRecord(entry.sources)) continue
    const record: OperatorLinkedAccounts = {}
    for (const key of ["gmail", "whatsapp", "imessage", "linkedin"] as const) {
      const status = entry.sources[key]
      if (!isRecord(status) || !Array.isArray(status.accounts)) continue
      const accounts = status.accounts
        .filter((item): item is string => typeof item === "string")
        .map((item) => item.trim())
        .filter(Boolean)
      if (accounts.length > 0) record[key] = accounts
    }
    if (Object.keys(record).length === 0) continue
    if (typeof entry.operator_id === "string" && entry.operator_id) byId.set(entry.operator_id, record)
    if (typeof entry.name === "string" && entry.name) byName.set(normalizeName(entry.name), record)
  }
  return { byId, byName, currentUserOperatorId }
}

/**
 * Shared cached lookup of teammate linked emails and phone numbers from `/api/team/leaderboard`.
 * Fails silently for non-team accounts or offline tests so attribution popovers never error.
 */
export function useOperatorAccounts(enabled = true): OperatorAccountsDirectory {
  const query = useQuery({
    queryKey: ["team", "leaderboard"],
    queryFn: ({ signal }) => fetchLeaderboard(signal),
    enabled,
    staleTime: 5 * 60_000,
    retry: false,
  })
  return useMemo(() => extractAccounts(query.data), [query.data])
}

export function lookupOperatorAccounts(
  directory: OperatorAccountsDirectory | undefined,
  operatorId: string,
  operatorName: string,
): OperatorLinkedAccounts | undefined {
  if (!directory) return undefined
  return directory.byId.get(operatorId) ?? directory.byName.get(normalizeName(operatorName))
}
