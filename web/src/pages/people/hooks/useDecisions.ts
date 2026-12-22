import { useQueryClient, type QueryClient } from "@tanstack/react-query"
import { useCallback, useRef, useState } from "react"

import type { ToastMessage } from "@/components/shared"
import { errorText } from "@/lib/api/http"
import { deletePeople, unsuppressPeople, writeWorth } from "@/lib/api/people"
import { plural } from "@/lib/copy"
import type { WorthAction } from "@/lib/people/facets"
import { EMPTY } from "@/lib/sets"
import type { CloudSyncOutcome, Person, WorthResult } from "@/types/people"

import { patchPeople, refetchPeople } from "./usePeopleList"

/** The rows a worth write answered, patched in place on every loaded slice. */
export function patchWorth(client: QueryClient, results: readonly WorthResult[]): void {
  const byId = new Map(results.map((result) => [result.parent_id, result]))
  patchPeople(client, (row) => {
    const patch = byId.get(row.parent_id)
    if (!patch) return row
    return {
      ...row,
      worth: patch.worth,
      worth_source: patch.worth_source,
      reason: patch.reason,
      tags: patch.tags,
    }
  })
}

export function deleteToastMessage(count: number, cloudSync?: CloudSyncOutcome): string {
  const who = plural(count, "person")
  if (cloudSync === "synced") return `Deleted and scrubbed ${who} locally and from Powerset cloud.`
  if (cloudSync === "queued") return `Deleted ${who} locally — cloud scrub queued (will retry automatically).`
  return `Deleted ${who} from this computer.`
}

export function skipToastMessage(count: number, cloudSync?: CloudSyncOutcome): string {
  const who = plural(count, "person")
  if (cloudSync === "synced") return `Skipped ${who} (removed from search and Powerset cloud).`
  if (cloudSync === "queued") return `Skipped ${who} locally — cloud scrub queued (will retry automatically).`
  return `Skipped ${who} (removed from local search).`
}

export function restoreToastMessage(count: number, cloudSync?: CloudSyncOutcome): string {
  const who = plural(count, "person")
  if (cloudSync === "synced") return `Restored ${who} locally and in Powerset cloud.`
  if (cloudSync === "queued") return `Restored ${who} locally — cloud restore queued.`
  return `Restored ${who}.`
}

/**
 * The human's Keep / Skip calls for a set of people in one write, Delete behind a confirm, and
 * Restore for deleted rows. Shows visible scrubbing progress while local DuckDB + cloud removal runs.
 */
export function useDecisions(
  byId: ReadonlyMap<string, Person>,
  onWritten: (ids: readonly string[]) => void,
  onDeleted: (ids: readonly string[]) => void,
  shownRow?: Person | null,
) {
  const queryClient = useQueryClient()
  const [pending, setPending] = useState<ReadonlySet<string>>(EMPTY)
  const [scrubbingLabel, setScrubbingLabel] = useState<string | null>(null)
  const [toast, setToast] = useState<ToastMessage | null>(null)
  const saving = useRef(false)
  // The people a Delete press named; the bar asks, Enter deletes them, Escape forgets them.
  const [armed, setArmed] = useState<readonly string[]>([])

  const lookup = useCallback(
    (id: string): Person | undefined => byId.get(id) ?? (shownRow?.parent_id === id ? shownRow : undefined),
    [byId, shownRow],
  )

  /** Marks `ids` as kept ('yes') or skipped ('no'); true when the server took it. */
  const decide = useCallback(
    async (worth: WorthAction, ids: readonly string[]): Promise<boolean> => {
      const targets = [...ids]
      if (
        saving.current ||
        !targets.length ||
        targets.some((id) => {
          const row = lookup(id)
          return (row?.in_progress ?? false) || (row?.deleted ?? false)
        })
      ) {
        return false
      }
      saving.current = true
      setPending(new Set(targets))
      if (worth === "no") {
        setScrubbingLabel(
          `Removing ${plural(targets.length, "person")} from local search and Powerset cloud…`,
        )
      }
      try {
        const result = await writeWorth(targets, worth)
        patchWorth(queryClient, result.rows)
        void refetchPeople(queryClient)
        onWritten(targets)
        if (worth === "no") {
          setToast({ message: skipToastMessage(result.rows.length || targets.length, result.cloud_sync) })
        } else if (result.cloud_sync === "queued") {
          setToast({ message: `Kept ${plural(result.rows.length, "person")} locally — cloud sync queued.` })
        } else {
          setToast({ message: `Kept ${plural(result.rows.length, "person")}.` })
        }
        return true
      } catch (error) {
        setToast({ message: `Couldn't save changes. ${errorText(error)}`, error: true })
        return false
      } finally {
        saving.current = false
        setPending(EMPTY)
        setScrubbingLabel(null)
      }
    },
    [lookup, queryClient, onWritten],
  )

  const keep = useCallback((ids: readonly string[]) => decide("yes", ids), [decide])
  const skip = useCallback((ids: readonly string[]) => decide("no", ids), [decide])

  /** Deletes `ids` permanently and scrubs local DuckDB + Powerset cloud. */
  const remove = useCallback(
    async (ids: readonly string[]) => {
      const targets = [...ids]
      if (saving.current || !targets.length) return
      saving.current = true
      setPending(new Set(targets))
      setScrubbingLabel(`Scrubbing ${plural(targets.length, "person")} from local search and Powerset cloud…`)
      try {
        const result = await deletePeople(targets)
        await refetchPeople(queryClient)
        onDeleted(targets)
        setToast({ message: deleteToastMessage(result.deleted, result.cloud_sync) })
      } catch (error) {
        setToast({ message: `Couldn't delete. ${errorText(error)}`, error: true })
      } finally {
        saving.current = false
        setPending(EMPTY)
        setScrubbingLabel(null)
      }
    },
    [queryClient, onDeleted],
  )

  /** Restores deleted people from the suppression ledger. */
  const restore = useCallback(
    async (ids: readonly string[]) => {
      const targets = [...ids]
      if (saving.current || !targets.length) return
      saving.current = true
      setPending(new Set(targets))
      setScrubbingLabel(`Restoring ${plural(targets.length, "person")}…`)
      try {
        const result = await unsuppressPeople(targets)
        await refetchPeople(queryClient)
        onDeleted(targets)
        setToast({ message: restoreToastMessage(result.restored || targets.length, result.cloud_sync) })
      } catch (error) {
        setToast({ message: `Couldn't restore. ${errorText(error)}`, error: true })
      } finally {
        saving.current = false
        setPending(EMPTY)
        setScrubbingLabel(null)
      }
    },
    [queryClient, onDeleted],
  )

  /** Deletes what the last Delete press named, if the bar is still asking. */
  const confirmDelete = useCallback(() => {
    setArmed([])
    if (armed.length) void remove(armed)
  }, [armed, remove])

  /** The question before a delete: the action bar asks it, Enter or its Delete answers. */
  const askDelete = useCallback((ids: readonly string[]) => {
    if (saving.current || !ids.length) return
    setArmed([...ids])
  }, [])

  const cancelDelete = useCallback(() => setArmed([]), [])

  // What the bar asks while a delete is armed: "Delete Ada Park?", "Delete 3 people?".
  const singleName = armed.length === 1 ? (lookup(armed[0] ?? "")?.name ?? "this person") : ""
  const question = armed.length
    ? `Delete ${armed.length === 1 ? singleName : plural(armed.length, "person")}?`
    : null

  const dismissToast = useCallback(() => setToast(null), [])

  return {
    pending,
    saving: pending.size > 0,
    scrubbingLabel,
    keep,
    skip,
    restore,
    askDelete,
    confirmDelete,
    cancelDelete,
    armed: () => armed.length > 0,
    question,
    toast,
    showToast: setToast,
    dismissToast,
  }
}
