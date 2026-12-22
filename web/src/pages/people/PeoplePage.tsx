import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react"
import { Outlet, useLocation, useMatch, useNavigate, useSearchParams } from "react-router-dom"

import { PageHeader, Toast, type ToastMessage } from "@/components/shared"
import { ScopePicker } from "@/components/shared/ScopePicker"
import { useInert } from "@/hooks/useInert"
import { useSearchScope } from "@/lib/agent/useSearchScope"
import { HOME } from "@/lib/nav"
import { LOGBOOK_PATH, openedFromList, readerHref, readerScope, type ReaderState } from "@/lib/people/logbook"
import type { ChatScope } from "@/types/searches"

import { useLogbook } from "./hooks/useLogbook"
import type { ReaderContext } from "./logbook/LogbookReader"
import { PeopleWorkspace } from "./PeopleWorkspace"
import { SetPeopleView } from "./SetPeopleView"
import "./styles/page.css"

/**
 * /people and /people/logbook: the Logbook reader (the outlet) covers the People list without
 * unmounting it, so going back finds the same tab, filters, sort, selection, open drawer and
 * scroll. Covered, the list is hidden and inert, keeps its geometry, and takes no keys.
 * The page owns the one Logbook build, so the list and the reader start and follow the same
 * build; its toasts sit outside the list and read over either.
 */
export function PeoplePage() {
  const reading = useMatch(LOGBOOK_PATH) !== null
  const list = useRef<HTMLDivElement>(null)
  const returnTo = useRef<Element | null>(null)

  // The control that opened the reader gets focus back when the list shows again: noted
  // before the reader's own effect moves focus, restored after the list stops being inert.
  useLayoutEffect(() => {
    if (reading) returnTo.current = document.activeElement
  }, [reading])
  useInert(list, reading)
  useEffect(() => {
    if (reading) return
    const back = returnTo.current
    returnTo.current = null
    if (back instanceof HTMLElement && back.isConnected) back.focus({ preventScroll: true })
  }, [reading])

  // From People the reader opens as a new history entry, so Back returns to the list. A build
  // finishing while the reader is open adds what it saved to the scope in place (an unscoped
  // reader already shows everything).
  const navigate = useNavigate()
  const location = useLocation()
  const [params, setParams] = useSearchParams()
  const searchScope = useSearchScope()
  const selectedSet = params.get("set")
  const localDb = searchScope.data?.local_db ?? null
  const scopeValue: ChatScope | null = selectedSet
    ? { set_id: selectedSet }
    : localDb
      ? { local_db: localDb }
      : null
  const onPickScope = useCallback(
    (next: ChatScope) => {
      const updated = new URLSearchParams(params)
      if ("set_id" in next) {
        updated.set("set", next.set_id)
      } else {
        updated.delete("set")
      }
      setParams(updated, { replace: true })
    },
    [params, setParams],
  )
  const scopePicker = (
    <ScopePicker
      value={scopeValue}
      onChange={onPickScope}
      align="end"
      className="h-8 w-auto max-w-[280px] gap-2 rounded-sm border-line-strong bg-background pl-2.5 pr-2 text-[13px] text-foreground"
    />
  )
  const openLogbooks = useCallback(
    (slugs: readonly string[]) => {
      const state: ReaderState = { fromList: true }
      void navigate(readerHref(slugs), { state })
    },
    [navigate],
  )
  const openBuilt = useCallback(
    (slugs: readonly string[]) => {
      if (!reading) {
        openLogbooks(slugs)
        return
      }
      const scope = readerScope(params)
      if (!scope.length) return
      const state: ReaderState = { fromList: openedFromList(location.state) }
      void navigate(readerHref([...new Set([...scope, ...slugs])]), { state, replace: true })
    },
    [reading, params, location.state, navigate, openLogbooks],
  )
  const [toast, setToast] = useState<ToastMessage | null>(null)
  const dismiss = useCallback(() => setToast(null), [])
  const logbook = useLogbook(setToast, openBuilt)
  const context: ReaderContext = { building: logbook.building, build: logbook.build, list: HOME }

  return (
    <div className="people-page" data-reading={reading || undefined}>
      <div ref={list} className="people-page-list" aria-hidden={reading || undefined}>
        <PageHeader title="People" data-head>
          {scopePicker}
        </PageHeader>
        {selectedSet && !reading ? (
          <SetPeopleView key={selectedSet} setId={selectedSet} hideHeader />
        ) : (
          <PeopleWorkspace reading={reading} logbook={logbook} onView={openLogbooks} hideHeader />
        )}
      </div>
      <Outlet context={context} />
      <Toast toast={toast} onDismiss={dismiss} className="toast leading-[1.45]" />
    </div>
  )
}
