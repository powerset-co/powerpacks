import { useQuery } from "@tanstack/react-query"
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react"
import { useSearchParams } from "react-router-dom"

import { EmptyState, PageHeader, Toast } from "@/components/shared"
import { Button } from "@/components/ui/button"
import { useSelection } from "@/hooks/useSelection"
import { recordActivity } from "@/lib/activity"
import { fetchPeopleIds, fetchPeoplePage } from "@/lib/api/people"
import { HIDES, type FacetSet, type HideKey } from "@/lib/people/facets"
import { LOGBOOK } from "@/lib/people/copy"
import { writeView, type Tab } from "@/lib/people/view"

import { BulkBar, type LogbookAction } from "./BulkBar"
import { PersonDrawer } from "./drawer/PersonDrawer"
import { FilterBar } from "./filters/FilterBar"
import { RefreshSignals } from "./head/RefreshSignals"
import { useDecisions } from "./hooks/useDecisions"
import { useDrawer } from "./hooks/useDrawer"
import { useFilters } from "./hooks/useFilters"
import type { useLogbook } from "./hooks/useLogbook"
import { PEOPLE_QUERY_KEY, usePeopleList } from "./hooks/usePeopleList"
import { usePeopleShortcuts } from "./hooks/usePeopleShortcuts"
import { PeopleLoading } from "./PeopleLoading"
import { PeopleShell } from "./PeopleShell"
import { entriesQuery } from "./logbook/queries"
import { EmptyText } from "./table/EmptyText"
import { PeopleTable, type PeopleTableHandle } from "./table/PeopleTable"

interface PeopleWorkspaceProps {
  // The Logbook reader covers the page: its keys are off.
  reading: boolean
  // The page's one Logbook build (PeoplePage), and opening saved logbooks in the reader.
  logbook: ReturnType<typeof useLogbook>
  onView: (slugs: readonly string[]) => void
  scopePicker?: ReactNode
  hideHeader?: boolean
}

// The page: the view's list read from the server a slice at a time (its filters, search and sort
// in SQL), with one write for the worth call.
export function PeopleWorkspace({
  reading,
  logbook,
  onView,
  scopePicker,
  hideHeader = false,
}: PeopleWorkspaceProps) {
  const [params, setParams] = useSearchParams()
  const initialParams = reading ? new URLSearchParams() : params
  const filters = useFilters(initialParams)
  const { view } = filters
  const list = usePeopleList(view)
  // The saved logbooks fill the Logbook column; while they can't be read the rows still show.
  const catalog = useQuery(entriesQuery)
  const matching = useMemo(() => {
    if (!catalog.data) return list.rows
    const saved = new Map(
      catalog.data.flatMap(({ parent_id, slug }) => (parent_id ? [[parent_id, slug] as const] : [])),
    )
    return list.rows.map((row) => row && { ...row, logbook: saved.get(row.parent_id) ?? "" })
  }, [list.rows, catalog.data])
  const { kinds, totals } = list
  // The switches as on: the owner's choice, else what the server applied.
  const hidden = useMemo(
    () => new Set(HIDES.map(({ key }) => key).filter((key) => view.hide.get(key) ?? list.hidden.has(key))),
    [view.hide, list.hidden],
  )
  const byId = useMemo(
    () => new Map(matching.flatMap((row) => (row ? [[row.parent_id, row] as const] : []))),
    [matching],
  )
  const { query } = list
  const selection = useSelection(
    list.matching,
    useCallback(() => fetchPeopleIds(query), [query]),
  )
  const drawer = useDrawer(initialParams)
  const { sections } = drawer
  useEffect(() => {
    if (reading) return
    const next = writeView(view, params)
    if (drawer.openId) next.set("person", drawer.openId)
    else next.delete("person")
    next.set("sections", [...sections].join(","))
    if (next.toString() !== params.toString()) setParams(next, { replace: true })
  }, [view, drawer.openId, sections, reading, params, setParams])
  const [focusAt, setFocus] = useState(-1)
  const focus = Math.min(focusAt, matching.length - 1)
  // The open person when their row is not in a loaded slice (a link to them, a later page).
  const openRow = useQuery({
    queryKey: [...PEOPLE_QUERY_KEY, "person", drawer.shownId, view.showDeleted],
    queryFn: () =>
      fetchPeoplePage(
        `id=${encodeURIComponent(drawer.shownId ?? "")}&show=linkedin_only${view.showDeleted ? "&show=deleted" : ""}`,
        0,
        1,
      ),
    enabled: drawer.shownId !== null && !byId.has(drawer.shownId),
    staleTime: Infinity,
  })
  const table = useRef<PeopleTableHandle>(null)
  const search = useRef<HTMLInputElement>(null)

  const { clear: clearSelection } = selection
  const { openId, refresh, close: closeOpen } = drawer
  const onWritten = useCallback(
    (ids: readonly string[]) => {
      clearSelection()
      if (openId && ids.includes(openId)) refresh()
    },
    [clearSelection, openId, refresh],
  )
  const onDeleted = useCallback(
    (ids: readonly string[]) => {
      clearSelection()
      if (openId && ids.includes(openId)) closeOpen()
    },
    [clearSelection, openId, closeOpen],
  )
  const shownRow = drawer.shownId ? (byId.get(drawer.shownId) ?? openRow.data?.rows[0] ?? null) : null
  const decisions = useDecisions(byId, onWritten, onDeleted, shownRow)

  // A decision leaves the drawer on the person it judged and the list where it was: the row
  // takes its new decision in place (or leaves a filtered tab) and nothing scrolls or advances.
  const { close: closeDrawer } = drawer
  const { keep, skip, restore } = decisions

  // The bar and the y / n / d keys act on the selection, else on the open person.
  const targets = selection.selected.size ? [...selection.selected] : openId ? [openId] : []
  const targetRows = targets.map((id) => byId.get(id) ?? (shownRow?.parent_id === id ? shownRow : undefined))
  // Unloaded select-all IDs (row === undefined) belong to the active view: deleted in showDeleted mode.
  const hasDeletedTarget =
    targets.length > 0 && targetRows.some((row) => (row ? row.deleted : view.showDeleted))
  const allDeletedTargets =
    targets.length > 0 && targetRows.every((row) => (row ? row.deleted : view.showDeleted))
  // A delete question is about the people it named: a new selection or open person drops it.
  const targetKey = targets.join("\n")
  const { cancelDelete } = decisions
  useEffect(() => cancelDelete(), [targetKey, cancelDelete])
  // The selection's one logbook action: View when everyone has a saved logbook, else Build.
  // The open person's is in the drawer. LinkedIn-only and deleted people have no messages to save.
  const messaged = targets.filter((id) => {
    const row = byId.get(id)
    return !row?.linkedin_only && !row?.deleted
  })
  const saved = messaged.map((id) => byId.get(id)?.logbook ?? "")
  const barLogbook: LogbookAction | null =
    !selection.selected.size || !messaged.length ? null : saved.every(Boolean) ? "view" : "build"
  const barLabel = selection.selected.size
    ? `${selection.selected.size.toLocaleString()} selected`
    : openId
      ? (byId.get(openId)?.name ?? (shownRow?.parent_id === openId ? shownRow.name : null))
      : null

  // A new tab, filter or search starts over: nothing selected, no focus, back at the top.
  // Each handler keeps one identity, so j/k and the drawer never re-render the bars.
  const {
    setTab: pickTab,
    setFilters: pickFilters,
    setHide: pickHide,
    setShowDeleted: pickShowDeleted,
    clearFilters: pickClear,
    setText: pickText,
  } = filters
  const startOver = useCallback(() => {
    clearSelection()
    setFocus(-1)
    table.current?.scrollToOffset(0)
  }, [clearSelection])
  // The tab already shown keeps its selection, focus and scroll; disabled in Show deleted mode.
  const setTab = useCallback(
    (tab: Tab) => {
      if (view.showDeleted || tab === view.tab) return
      pickTab(tab)
      startOver()
      recordActivity("tab_switch", tab, { surface: "people", tab })
    },
    [view.showDeleted, view.tab, pickTab, startOver],
  )
  const setFilters = useCallback(
    (set: FacetSet) => {
      pickFilters(set)
      startOver()
      const kind = set.relationship_kind?.[0] ?? ""
      recordActivity("search", kind || "all", { surface: "people_relationship", relationship: kind || "all" })
    },
    [pickFilters, startOver],
  )
  const setText = useCallback(
    (text: string) => {
      pickText(text)
      startOver()
      if (text.trim()) recordActivity("search", text.trim(), { surface: "people" })
    },
    [pickText, startOver],
  )
  const toggleHide = useCallback(
    (key: HideKey) => {
      const next = !hidden.has(key)
      pickHide(key, next)
      startOver()
      recordActivity("tab_switch", key, { surface: "people_hide", hidden: next })
    },
    [pickHide, hidden, startOver],
  )
  const toggleShowDeleted = useCallback(() => {
    pickShowDeleted(!view.showDeleted)
    closeDrawer()
    startOver()
  }, [pickShowDeleted, view.showDeleted, closeDrawer, startOver])
  const clearFilters = useCallback(() => {
    pickClear()
    startOver()
  }, [pickClear, startOver])
  const setRelationship = useCallback(
    (kind: string) => setFilters(kind ? { relationship_kind: [kind] } : {}),
    [setFilters],
  )

  const { toggle: toggleDrawer } = drawer
  const onOpen = useCallback(
    (id: string, index: number) => {
      setFocus(index)
      toggleDrawer(id)
    },
    [toggleDrawer],
  )

  usePeopleShortcuts({
    active: !reading,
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
    askDelete: decisions.askDelete,
    confirmDelete: decisions.confirmDelete,
    armed: decisions.armed,
    cancelDelete: decisions.cancelDelete,
    targets,
    hasDeletedTarget,
  })

  // The search line's right end; it changes with the selection, never with j/k.
  const actions = useMemo(() => {
    if (view.showDeleted) return null
    // Signals read messages: a selection refreshes its people with messages, and a selection of
    // only LinkedIn-only people has none to refresh. Nothing selected is All.
    const signaled = [...selection.selected].filter((id) => !byId.get(id)?.linkedin_only)
    return (
      <>
        {selection.selected.size && !signaled.length ? null : (
          <RefreshSignals people={signaled} onDone={refresh} />
        )}
      </>
    )
  }, [view.showDeleted, selection.selected, byId, refresh])
  const header = hideHeader ? undefined : (
    <PageHeader title="People" data-head>
      {scopePicker}
    </PageHeader>
  )
  if (list.loading) return <PeopleLoading hideHeader={hideHeader} />
  if (list.error) {
    return <PeopleShell header={header} main={<EmptyState data-empty>{list.error.message}</EmptyState>} />
  }
  return (
    <PeopleShell
      header={header}
      main={
        <>
          <FilterBar
            ref={search}
            text={view.text}
            tab={view.tab}
            totals={totals}
            relationship={[...(view.filters.get("relationship_kind") ?? [])][0] ?? ""}
            kinds={kinds}
            shown={list.matching}
            onText={setText}
            onTab={setTab}
            onRelationship={setRelationship}
            hide={hidden}
            onHide={toggleHide}
            showDeleted={view.showDeleted}
            onShowDeleted={toggleShowDeleted}
            actions={actions}
            notice={
              catalog.error ? (
                <span className="bar-notice" data-logbook-unread>
                  {LOGBOOK.unread}
                  <Button variant="ghost" size="sm" onClick={() => void catalog.refetch()}>
                    {LOGBOOK.retry}
                  </Button>
                </span>
              ) : null
            }
          />
          <PeopleTable
            ref={table}
            matching={matching}
            sort={view.sort}
            selected={selection.selected}
            allSelected={selection.allSelected}
            someSelected={selection.someSelected}
            focus={focus}
            openId={openId}
            pending={decisions.pending}
            view={view}
            onRange={list.want}
            empty={
              <EmptyText
                hasPeople={totals.all > 0}
                filtered={view.filters.size > 0 || view.text !== "" || [...view.hide.values()].some(Boolean)}
                showDeleted={view.showDeleted}
                searching={view.text !== ""}
                tab={view.tab}
                onClear={clearFilters}
                onClearSearch={() => setText("")}
                onExitDeleted={toggleShowDeleted}
              />
            }
            onSort={filters.setSort}
            onSelectAll={selection.toggleAll}
            onSelect={selection.toggle}
            onOpen={onOpen}
          />
        </>
      }
      overlays={
        <>
          <PersonDrawer
            row={shownRow}
            open={openId !== null}
            detail={drawer.detail}
            section={drawer.section}
            saving={decisions.saving}
            building={logbook.building}
            onLogbook={() => {
              if (openId) {
                recordActivity("action", shownRow?.name ?? openId, {
                  action: "build_logbook",
                  person_id: openId,
                })
                void logbook.build([openId])
              }
            }}
            onView={onView}
            onClose={drawer.close}
            onRetry={refresh}
            onRestore={(ids) => void restore(ids)}
          />
          <BulkBar
            label={barLabel}
            selection={selection.selected.size > 0}
            disabled={
              decisions.saving ||
              (!allDeletedTargets &&
                (hasDeletedTarget || targetRows.some((row) => Boolean(row?.in_progress))))
            }
            building={logbook.building}
            logbook={hasDeletedTarget ? null : barLogbook}
            onLogbook={() => {
              recordActivity("action", barLogbook === "view" ? "view_logbook" : "build_logbook", {
                action: barLogbook === "view" ? "view_logbook" : "build_logbook",
                count: messaged.length,
              })
              if (barLogbook === "view") onView(saved)
              else void logbook.build(messaged)
            }}
            onKeep={() => {
              recordActivity("action", barLabel ?? "keep", { action: "keep", count: targets.length })
              void keep(targets)
            }}
            onSkip={() => {
              recordActivity("action", barLabel ?? "skip", { action: "skip", count: targets.length })
              void skip(targets)
            }}
            scrubbingLabel={decisions.scrubbingLabel}
            restoreOnly={allDeletedTargets}
            onRestore={() => {
              recordActivity("action", barLabel ?? "restore", { action: "restore", count: targets.length })
              void restore(targets)
            }}
            question={decisions.question}
            onDelete={() => decisions.askDelete(targets)}
            onConfirmDelete={() => {
              recordActivity("action", barLabel ?? "delete", { action: "delete", count: targets.length })
              decisions.confirmDelete()
            }}
            onCancelDelete={decisions.cancelDelete}
            onClear={selection.selected.size ? clearSelection : closeDrawer}
          />
          <Toast
            toast={decisions.toast}
            onDismiss={decisions.dismissToast}
            className="toast leading-[1.45]"
          />
        </>
      }
    />
  )
}
