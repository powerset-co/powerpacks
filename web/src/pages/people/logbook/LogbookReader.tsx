import { useQuery } from "@tanstack/react-query"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { Link, useLocation, useNavigate, useOutletContext, useSearchParams } from "react-router-dom"

import { EmptyState, SearchField, SourcePill } from "@/components/shared"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { isTyping, useKeys } from "@/hooks/useKeys"
import { recordActivity } from "@/lib/activity"
import { CHANNELS, toChannels, type Channel } from "@/lib/channels"
import { plural } from "@/lib/copy"
import { useFeedbackScope, type FeedbackFocus } from "@/lib/feedbackContext"
import type { Page } from "@/lib/nav"
import { LOGBOOK } from "@/lib/people/copy"
import {
  LOGBOOK_LIST_PATH,
  channelCounts,
  filterConversations,
  openedFromList,
  readerScope,
  scopedEntries,
  type ReaderState,
} from "@/lib/people/logbook"

import "../styles/logbook.css"
import { ConversationPane } from "./ConversationPane"
import { EntrySection, type Picked } from "./EntrySection"
import { entriesQuery, entryQuery } from "./queries"

// Names the scope under the title; past this many it counts them instead.
const NAMED_UP_TO = 3
// Preferred display order for the channel filter tabs.
const CHANNEL_ORDER: readonly Channel[] = ["whatsapp", "gmail", "imessage"]

/** What the page the reader covers lends it: its one Logbook build, and the page itself
 *  (People or Logbook), which Back returns to. */
export interface ReaderContext {
  building: boolean
  build: (people: readonly string[]) => Promise<void>
  list: Page
}

/**
 * /people/logbook?entry=<slug>…: the saved logbooks of those entries (every saved entry when
 * none is named), read from disk; /logbook/read the same over the Logbook page. The rail (the
 * People rail's width, under the brand) lists people, groups and their conversations; the pane
 * reads the picked one. Back (the button, Escape or the browser's) returns to the page it covers
 * as it was; opened from anywhere else, the button goes to that page. A new scope starts fresh.
 */
export function LogbookReader() {
  const [params] = useSearchParams()
  const scope = useMemo(() => readerScope(params), [params])
  return <Reader key={scope.join("\n")} scope={scope} />
}

function Reader({ scope }: { scope: string[] }) {
  const location = useLocation()
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const { building, build, list } = useOutletContext<ReaderContext>()
  const fromList = openedFromList(location.state)
  const allState: ReaderState = { fromList }
  const back = useCallback(() => {
    if (fromList) void navigate(-1)
    else void navigate(list.href)
  }, [fromList, list.href, navigate])

  // The list's filter: conversation names, and the selected channel (empty: All channels).
  const [text, setText] = useState("")
  const [channels, setChannels] = useState<ReadonlySet<string>>(new Set())

  const entries = useQuery(entriesQuery)
  const shown = useMemo(() => (entries.data ? scopedEntries(entries.data, scope) : []), [entries.data, scope])
  const counts = useMemo(() => channelCounts(shown), [shown])
  const available = useMemo(() => {
    const present = toChannels([...new Set(shown.flatMap((entry) => entry.channels))])
    return [...present].sort((a, b) => {
      const ai = CHANNEL_ORDER.indexOf(a)
      const bi = CHANNEL_ORDER.indexOf(b)
      return (ai === -1 ? CHANNEL_ORDER.length : ai) - (bi === -1 ? CHANNEL_ORDER.length : bi)
    })
  }, [shown])
  const totalConversations = useMemo(
    () => available.reduce((sum, channel) => sum + (counts[channel] ?? 0), 0),
    [available, counts],
  )
  const selectChannel = (channel: Channel | null) => {
    if (channel === null) {
      setChannels(new Set())
      return
    }
    setChannels((current) => (current.size === 1 && current.has(channel) ? new Set() : new Set([channel])))
  }

  const matchingEntries = useMemo(
    () =>
      channels.size
        ? shown.filter((entry) => entry.channels.some((channel) => channels.has(channel)))
        : shown,
    [shown, channels],
  )
  const selectedPath = params.get("conversation")
  const selectedSlug = selectedPath?.split("/")[0]
  const entrySlug =
    matchingEntries.find((entry) => entry.slug === selectedSlug)?.slug ??
    matchingEntries[0]?.slug ??
    shown.find((entry) => entry.slug === selectedSlug)?.slug ??
    shown[0]?.slug ??
    ""
  const detail = useQuery({ ...entryQuery(entrySlug), enabled: !!entrySlug })
  const channelFiltered = useMemo(
    () => (detail.data ? filterConversations(detail.data.conversations, "", channels) : []),
    [detail.data, channels],
  )
  const conversation = channelFiltered.find((row) => row.path === selectedPath) ?? channelFiltered[0] ?? null
  const open = detail.data && conversation ? { slug: detail.data.slug, conversation } : null
  const pick = ({ conversation }: Picked) => {
    recordActivity("link_open", conversation.path, {
      surface: "logbook",
      channel: conversation.channel,
      slug: entrySlug,
    })
    const next = new URLSearchParams(params)
    next.set("conversation", conversation.path)
    setParams(next, { replace: true, state: allState })
  }
  const openEntry = shown.find((entry) => entry.slug === open?.slug) ?? null

  const openSlug = open?.slug ?? null
  const openConvPath = open?.conversation.path ?? null
  const openConvChannel = open?.conversation.channel ?? null
  const logbookFocus = useMemo<FeedbackFocus | null>(() => {
    if (!openSlug || !openConvPath || !openEntry) return null
    return {
      kind: "logbook",
      label: openEntry.name,
      detail: openConvChannel ?? undefined,
      logbook: {
        slug: openSlug,
        name: openEntry.name,
        conversation_path: openConvPath,
        channel: openConvChannel,
      },
    }
  }, [openSlug, openConvPath, openConvChannel, openEntry])
  useFeedbackScope("logbook", logbookFocus)

  const heading = useRef<HTMLHeadingElement>(null)
  useEffect(() => heading.current?.focus({ preventScroll: true }), [])
  useKeys((event, target) => {
    if (event.key === "Escape" && !isTyping(target)) back()
  })

  const names = shown.map((entry) => entry.name)
  const scopeLine =
    scope.length && names.length <= NAMED_UP_TO ? names.join(", ") : plural(shown.length, "logbook")
  const loadingDetail = Boolean(entrySlug && !detail.data && !detail.error)

  let pane
  if (entries.error) {
    pane = (
      <EmptyState>
        {entries.error.message}{" "}
        <Button variant="ghost" size="sm" onClick={() => void entries.refetch()}>
          {LOGBOOK.retry}
        </Button>
      </EmptyState>
    )
  } else if (!entries.data || loadingDetail) {
    pane = (
      <div className="logbook-row logbook-loading" aria-busy="true">
        <Skeleton className="h-3 w-[30%]" />
        <Skeleton className="h-3 w-[60%]" />
      </div>
    )
  } else if (detail.error) {
    pane = <EmptyState>{detail.error.message}</EmptyState>
  } else if (open && openEntry) {
    const parent = openEntry.parent_id
    pane = (
      <ConversationPane
        key={`${open.slug}/${open.conversation.path}`}
        entry={openEntry}
        conversation={open.conversation}
        building={building}
        onRefresh={parent ? () => void build([parent]) : null}
      />
    )
  } else if (shown.length && channels.size > 0) {
    pane = (
      <EmptyState>
        {LOGBOOK.emptyFiltered}{" "}
        <Button variant="ghost" size="sm" onClick={() => setChannels(new Set())}>
          {LOGBOOK.allChannels}
        </Button>
      </EmptyState>
    )
  } else if (shown.length) {
    pane = <EmptyState>{LOGBOOK.empty}</EmptyState>
  } else {
    pane = <EmptyState>{scope.length ? LOGBOOK.gone : LOGBOOK.none}</EmptyState>
  }

  return (
    <section className="logbook" data-logbook aria-labelledby="logbook-title">
      <aside className="logbook-rail">
        <div className="logbook-rail-head">
          <Button variant="ghost" size="sm" className="logbook-back" data-back onClick={back}>
            {list.label}
          </Button>
          {/* Over the Logbook page, Back is already the list of every logbook. */}
          {scope.length && list.href !== LOGBOOK_LIST_PATH ? (
            <Link className="logbook-all" to={location.pathname} replace state={allState}>
              {LOGBOOK.all}
            </Link>
          ) : null}
        </div>
        <h1 id="logbook-title" className="logbook-title" ref={heading} tabIndex={-1}>
          {LOGBOOK.title}
          {entries.data ? <span className="logbook-scope">{scopeLine}</span> : null}
        </h1>
        {shown.length ? (
          <div className="logbook-filter">
            <SearchField
              className="logbook-search"
              value={text}
              placeholder={LOGBOOK.filter}
              aria-label={LOGBOOK.filter}
              onChange={(event) => setText(event.target.value)}
            />
            {available.length > 0 ? (
              <div className="logbook-channels" role="group" aria-label="Channels">
                <button
                  type="button"
                  className="logbook-channel"
                  aria-pressed={channels.size === 0}
                  onClick={() => selectChannel(null)}
                >
                  <span>{LOGBOOK.allChannels}</span>
                  <span className="logbook-channel-count" aria-hidden="true">
                    {totalConversations.toLocaleString()}
                  </span>
                </button>
                {available.map((channel) => (
                  <button
                    key={channel}
                    type="button"
                    className="logbook-channel"
                    aria-pressed={channels.has(channel)}
                    onClick={() => selectChannel(channel)}
                  >
                    <span className="logbook-channel-icon" aria-hidden="true">
                      <SourcePill channel={channel} size="sm" />
                    </span>
                    <span>{CHANNELS[channel].title}</span>
                    <span className="logbook-channel-count" aria-hidden="true">
                      {(counts[channel] ?? 0).toLocaleString()}
                    </span>
                  </button>
                ))}
              </div>
            ) : null}
          </div>
        ) : null}
        <nav className="logbook-list" aria-label="Saved logbooks">
          {shown.map((entry, position) => (
            <EntrySection
              key={entry.slug}
              entry={entry}
              initiallyOpen={scope.length > 0 || entry.slug === entrySlug || position === 0}
              selected={open}
              text={text}
              channels={channels}
              onPick={pick}
            />
          ))}
        </nav>
      </aside>
      <div className="logbook-main">{pane}</div>
    </section>
  )
}
