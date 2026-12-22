import { useQuery } from "@tanstack/react-query"
import { useCallback, useMemo, useRef, useState } from "react"
import { Outlet, useMatch, useNavigate } from "react-router-dom"

import {
  Avatar,
  EmptyState,
  Page,
  SearchField,
  SourcePills,
  Toast,
  type ToastMessage,
} from "@/components/shared"
import { Button } from "@/components/ui/button"
import { useInert } from "@/hooks/useInert"
import { recordActivity } from "@/lib/activity"
import type { LogbookEntry } from "@/lib/api/logbook"
import { toChannels } from "@/lib/channels"
import { countOf } from "@/lib/copy"
import { pageAt } from "@/lib/nav"
import { LOGBOOK } from "@/lib/people/copy"
import {
  LOGBOOK_LIST_PATH,
  LOGBOOK_READ_PATH,
  readerHref,
  scopedEntries,
  type ReaderState,
} from "@/lib/people/logbook"
import { PageTable } from "@/pages/companies/parts"
import { CARD, WIDE_ONLY } from "@/pages/companies/table"
import { useLogbook } from "@/pages/people/hooks/useLogbook"
import type { ReaderContext } from "@/pages/people/logbook/LogbookReader"
import { entriesQuery } from "@/pages/people/logbook/queries"

import { AddLogbook } from "./AddLogbook"
// The People page's cover: the reader over the list in one grid cell, the list kept laid out.
import "@/pages/people/styles/page.css"

const DAY = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  timeZone: "UTC",
})

function lastMessage(entry: LogbookEntry): string {
  const date = entry.last_at ? new Date(entry.last_at) : null
  return date && !Number.isNaN(date.getTime()) ? DAY.format(date) : "–"
}

/**
 * /logbook: every saved logbook, most recent first, laid out as Companies is; a row opens the
 * reader on that person or group at /logbook/read, which covers the list as it covers People
 * (kept mounted and laid out, so Back finds the same search and scroll).
 */
export function LogbookPage() {
  const reading = useMatch(LOGBOOK_READ_PATH) !== null
  const list = useRef<HTMLDivElement>(null)
  useInert(list, reading)
  const navigate = useNavigate()
  const [toast, setToast] = useState<ToastMessage | null>(null)
  const dismiss = useCallback(() => setToast(null), [])
  const open = useCallback(
    (slugs: readonly string[]) => {
      recordActivity("link_open", slugs.join(","), { surface: "logbook" })
      const state: ReaderState = { fromList: true }
      void navigate(readerHref(slugs, LOGBOOK_READ_PATH), { state })
    },
    [navigate],
  )
  // A build from Add opens what it saved, as People's does; a refresh from the reader rewrites
  // the entry already open, and the saved reads refetch.
  const opened = useCallback(
    (slugs: readonly string[]) => {
      if (!reading) open(slugs)
    },
    [reading, open],
  )
  const logbook = useLogbook(setToast, opened)
  const context: ReaderContext = { ...logbook, list: pageAt(LOGBOOK_LIST_PATH) }

  return (
    <div className="people-page" data-reading={reading || undefined}>
      <div ref={list} className="people-page-list" aria-hidden={reading || undefined}>
        <List
          building={logbook.building}
          onAdd={(id) => void logbook.build([id])}
          onOpen={(slug) => open([slug])}
        />
      </div>
      <Outlet context={context} />
      <Toast toast={toast} onDismiss={dismiss} className="toast leading-[1.45]" />
    </div>
  )
}

function List({
  building,
  onAdd,
  onOpen,
}: {
  building: boolean
  onAdd: (parentId: string) => void
  onOpen: (slug: string) => void
}) {
  const entries = useQuery(entriesQuery)
  const saved = useMemo(
    () =>
      new Map(
        (entries.data ?? []).flatMap((entry) => (entry.parent_id ? [[entry.parent_id, entry.slug]] : [])),
      ),
    [entries.data],
  )
  const [text, setText] = useState("")
  const all = useMemo(() => (entries.data ? scopedEntries(entries.data, []) : []), [entries.data])
  const needle = text.trim().toLowerCase()
  const shown = needle ? all.filter((entry) => entry.name.toLowerCase().includes(needle)) : all

  let body
  if (entries.error) {
    body = (
      <EmptyState className="my-6">
        {entries.error.message}{" "}
        <Button variant="ghost" size="sm" onClick={() => void entries.refetch()}>
          {LOGBOOK.retry}
        </Button>
      </EmptyState>
    )
  } else if (!entries.data) {
    body = null
  } else if (!shown.length) {
    body = (
      <EmptyState className="my-6">
        {needle ? `No logbooks matched ${text.trim()}.` : LOGBOOK.none}
      </EmptyState>
    )
  } else {
    body = (
      <PageTable
        label="Saved logbooks"
        columns={[
          { label: "Name" },
          { label: "Sources", className: WIDE_ONLY },
          { label: "Messages", className: "text-right tabular-nums" },
          { label: "Last message", className: `text-right tabular-nums ${WIDE_ONLY}` },
        ]}
        grid="grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)_96px_120px] max-[680px]:grid-cols-[minmax(0,1fr)_80px]"
        rowClassName="relative hover:bg-secondary"
        items={shown}
        getKey={(entry) => entry.slug}
        cells={(entry) => [
          // The name's button covers the row, so a click anywhere on it opens the logbook.
          <button
            key="name"
            type="button"
            data-logbook-row={entry.slug}
            className="flex min-w-0 cursor-pointer items-center gap-2.5 border-0 bg-transparent p-0 text-left font-semibold text-foreground after:absolute after:inset-0 hover:underline"
            onClick={() => onOpen(entry.slug)}
          >
            <Avatar name={entry.name} />
            <span className="min-w-0 truncate">{entry.name}</span>
            {entry.kind === "group" ? (
              <span className="shrink-0 font-normal text-muted-foreground">Group</span>
            ) : null}
          </button>,
          <SourcePills key="sources" channels={toChannels(entry.channels)} />,
          entry.messages.toLocaleString(),
          lastMessage(entry),
        ]}
      />
    )
  }

  return (
    <Page
      title={LOGBOOK.title}
      actions={<AddLogbook saved={saved} building={building} onAdd={onAdd} onOpen={onOpen} />}
    >
      <div className="flex flex-wrap items-center gap-2">
        <SearchField
          className="w-full sm:w-[300px]"
          placeholder="Search names"
          aria-label="Search logbooks"
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        {entries.data ? (
          <span className="ml-auto text-[13px] text-muted-foreground">
            {countOf(shown.length, all.length, "logbook")}
          </span>
        ) : null}
      </div>
      <section className={CARD} aria-label="Saved logbooks">
        {body}
      </section>
    </Page>
  )
}
