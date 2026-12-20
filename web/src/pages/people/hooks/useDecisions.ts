import { useQueryClient, type QueryClient } from "@tanstack/react-query"
import { useCallback, useRef, useState } from "react"

import type { ToastMessage } from "@/components/shared"
import { errorText } from "@/lib/api/http"
import { deletePeople, writeWorth } from "@/lib/api/people"
import { plural } from "@/lib/copy"
import { EMPTY } from "@/lib/sets"
import type { Person, WorthResult } from "@/types/people"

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

/**
 * The human's Keep call for a set of people in one write, and the delete behind a confirm. Rows are marked pending while it
 * runs, patched from the server's answer, then the list is read again (a filtered tab, the order
 * and the counts follow the write). `byId` holds the loaded rows; a selection can name more.
 */
export function useDecisions(
  byId: ReadonlyMap<string, Person>,
  onWritten: (ids: readonly string[]) => void,
  onDeleted: (ids: readonly string[]) => void,
  shownRow?: Person | null,
) {
  const queryClient = useQueryClient()
  const [pending, setPending] = useState<ReadonlySet<string>>(EMPTY)
  const [toast, setToast] = useState<ToastMessage | null>(null)
  const saving = useRef(false)
  // The people a Delete press named; the bar asks, Enter deletes them, Escape forgets them.
  const [armed, setArmed] = useState<readonly string[]>([])

  const lookup = useCallback(
    (id: string): Person | undefined => byId.get(id) ?? (shownRow?.parent_id === id ? shownRow : undefined),
    [byId, shownRow],
  )

  /** Marks `ids` as kept; true when the server took it, false when skipped or failed. */
  const keep = useCallback(
    async (ids: readonly string[]): Promise<boolean> => {
      const targets = [...ids]
      if (saving.current || !targets.length || targets.some((id) => lookup(id)?.in_progress)) return false
      saving.current = true
      setPending(new Set(targets))
      try {
        const result = await writeWorth(targets, "yes")
        patchWorth(queryClient, result.rows)
        void refetchPeople(queryClient)
        onWritten(targets)
        setToast({ message: `Kept ${plural(result.rows.length, "person")}.` })
        return true
      } catch (error) {
        setToast({ message: `Couldn't save changes. ${errorText(error)}`, error: true })
        return false
      } finally {
        saving.current = false
        setPending(EMPTY)
      }
    },
    [lookup, queryClient, onWritten],
  )

  /** Deletes `ids` from the store for good and drops their rows. */
  const remove = useCallback(
    async (ids: readonly string[]) => {
      const targets = [...ids]
      if (saving.current || !targets.length) return
      saving.current = true
      setPending(new Set(targets))
      try {
        const deleted = await deletePeople(targets)
        await refetchPeople(queryClient)
        onDeleted(targets)
        setToast({ message: `Deleted ${plural(deleted, "person")} from this computer.` })
      } catch (error) {
        setToast({ message: `Couldn't delete. ${errorText(error)}`, error: true })
      } finally {
        saving.current = false
        setPending(EMPTY)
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
    keep,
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
