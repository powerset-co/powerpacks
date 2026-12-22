import type { RefObject } from "react"

import type { useSelection } from "@/hooks/useSelection"
import { TABS, type Tab } from "@/lib/people/view"
import type { Person } from "@/types/people"

import type { PeopleTableHandle } from "../table/PeopleTable"
import type { useDrawer } from "./useDrawer"
import { useKeyboard } from "./useKeyboard"

interface ShortcutTargets {
  // Off while another view covers the page (the Logbook reader).
  active: boolean
  search: RefObject<HTMLInputElement>
  table: RefObject<PeopleTableHandle>
  // The view's rows; `null` where a slice is not loaded yet.
  matching: readonly (Person | null)[]
  focus: number
  setFocus: (index: number) => void
  setTab: (tab: Tab) => void
  selection: ReturnType<typeof useSelection>
  drawer: ReturnType<typeof useDrawer>
  keep: (targets: readonly string[]) => Promise<boolean>
  skip: (targets: readonly string[]) => Promise<boolean>
  // The delete question and its answer (useDecisions).
  askDelete: (targets: readonly string[]) => void
  confirmDelete: () => void
  armed: () => boolean
  cancelDelete: () => void
  // The selection, else the open person (PeopleWorkspace).
  targets: readonly string[]
  // True when any target is a deleted row (y/n/d do not apply to deleted rows).
  hasDeletedTarget: boolean
}

// The People page's keys wired to its state.
export function usePeopleShortcuts({
  active,
  search,
  table,
  matching,
  focus,
  setFocus,
  setTab,
  selection,
  drawer,
  keep,
  skip,
  askDelete,
  confirmDelete,
  armed,
  cancelDelete,
  targets,
  hasDeletedTarget,
}: ShortcutTargets) {
  const focused = matching[focus]

  useKeyboard(active, {
    focusSearch: () => {
      search.current?.focus()
      search.current?.select()
    },
    switchTab: (position) => setTab(TABS[position] ?? "all"),
    move: (step) => {
      if (!matching.length) return
      const next = Math.min(matching.length - 1, Math.max(0, focus + step))
      setFocus(next)
      table.current?.scrollToIndex(next, { align: "auto" })
    },
    toggleFocused: () => {
      if (!focused) return false
      selection.toggle(focused.parent_id)
      return true
    },
    selectAll: selection.toggleAll,
    worthYes: () => {
      if (targets.length && !hasDeletedTarget) void keep(targets)
    },
    worthNo: () => {
      if (targets.length && !hasDeletedTarget) void skip(targets)
    },
    askDelete: () => {
      if (targets.length && !hasDeletedTarget) askDelete(targets)
    },
    confirmDelete: () => {
      if (!armed()) return false
      confirmDelete()
      return true
    },
    openFocused: () => {
      if (focused) drawer.toggle(focused.parent_id)
    },
    escape: () => {
      if (armed()) cancelDelete()
      else if (drawer.openId) drawer.close()
      else if (selection.selected.size) selection.clear()
    },
  })
}
