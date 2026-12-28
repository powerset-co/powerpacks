import { useQuery, useQueryClient } from "@tanstack/react-query"
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react"

import {
  buildOperatorAttribution,
  DirectoryPersonDrawer,
  EmptyState,
  OperatorBadges,
  PageHeader,
  ProxiedLinkedinAvatar,
  SearchField,
  Toast,
  WarmthCell,
  type ToastMessage,
} from "@/components/shared"
import { useOperatorAccounts } from "@/hooks/useOperatorAccounts"
import { recordActivity } from "@/lib/activity"
import { fetchCompanyAttribution } from "@/lib/api/companies"
import { errorText } from "@/lib/api/http"
import { suppressDirectoryPerson } from "@/lib/api/people"
import { fetchSetPeople, type SetPersonRow } from "@/lib/api/setPeople"
import { Pager } from "@/pages/companies/parts"
import { LinkedInLink } from "@/pages/searches/run/LinkedInLink"

import { deleteToastMessage, skipToastMessage } from "./hooks/useDecisions"
import { PEOPLE_QUERY_KEY } from "./hooks/usePeopleList"
import { PeopleShell } from "./PeopleShell"
import "./styles/table.css"

const PAGE_SIZE = 50
const TYPING_MS = 200

function linkedinSlugFromUrl(url: string | null | undefined): string {
  if (!url) return ""
  const match = /\/in\/([^/?#]+)/i.exec(url)
  return match?.[1]?.toLowerCase() ?? ""
}

export function SetPeopleView({
  setId,
  scopePicker,
  hideHeader = false,
}: {
  setId: string
  scopePicker?: ReactNode
  hideHeader?: boolean
}) {
  const queryClient = useQueryClient()
  const [text, setText] = useState("")
  const [query, setQuery] = useState("")
  const [page, setPage] = useState(0)
  const [selected, setSelected] = useState<SetPersonRow | null>(null)
  const [busyLabel, setBusyLabel] = useState<string | null>(null)
  const [toast, setToast] = useState<ToastMessage | null>(null)
  const viewportRef = useRef<HTMLDivElement>(null)
  const accountsDirectory = useOperatorAccounts()

  useEffect(() => {
    const timer = setTimeout(() => {
      const next = text.trim()
      setQuery(next)
      setPage(0)
      if (next) recordActivity("search", next, { surface: "set_people", scope: setId })
    }, TYPING_MS)
    return () => clearTimeout(timer)
  }, [text, setId])

  useEffect(() => {
    if (viewportRef.current) viewportRef.current.scrollTop = 0
  }, [page, query])

  const list = useQuery({
    queryKey: ["set-people", setId, query, page],
    queryFn: ({ signal }) => fetchSetPeople(setId, query, page, PAGE_SIZE, signal),
    // Keep previous page rows dimmed while paging, but clear stale rows immediately on a new search query.
    placeholderData: (previousData, previousQuery) => {
      const [, prevSetId, prevQuery] = previousQuery?.queryKey ?? []
      return prevSetId === setId && prevQuery === query ? previousData : undefined
    },
    retry: false,
  })

  const data = list.data ?? null
  const leads = data?.leads ?? []
  const personIds = leads.map((person) => person.person_id)
  const attributionQuery = useQuery({
    queryKey: ["set-people-attribution", setId, personIds],
    queryFn: ({ signal }) => fetchCompanyAttribution(setId, personIds, signal),
    enabled: personIds.length > 0,
    retry: false,
  })

  const total = data?.totalCount ?? 0
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const start = page * PAGE_SIZE

  const selectedAttribution = selected
    ? buildOperatorAttribution(
        attributionQuery.data?.attribution[selected.person_id] ?? null,
        selected.operators,
        accountsDirectory,
      )
    : null

  const isOwnContact = Boolean(
    (selected?.is_own_contact ?? false) ||
    (accountsDirectory.currentUserOperatorId &&
      selectedAttribution?.operators.some(
        (op) => op.operator_id === accountsDirectory.currentUserOperatorId,
      )),
  )

  const handleOwnNetworkAction = useCallback(
    async (action: "skip" | "delete") => {
      if (!selected || busyLabel) return
      const target = selected
      setBusyLabel(
        action === "delete"
          ? `Scrubbing ${target.name} from local search and Powerset cloud…`
          : `Removing ${target.name} from local search and Powerset cloud…`,
      )
      try {
        const result = await suppressDirectoryPerson({
          action,
          person_id: target.person_id,
          public_identifier: linkedinSlugFromUrl(target.linkedin_url),
          name: target.name,
          headline: target.title ?? "",
          company: target.company ?? "",
          location: target.location ?? "",
          avatar_url: target.profile_picture_url ?? "",
        })
        // Close the drawer and mark cached details stale without triggering an active refetch on
        // the person we just removed (which would 404).
        setSelected(null)
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ["set-people", setId] }),
          queryClient.invalidateQueries({ queryKey: ["set-people-attribution", setId] }),
          queryClient.invalidateQueries({
            queryKey: ["directory-person-detail"],
            refetchType: "none",
          }),
          queryClient.invalidateQueries({ queryKey: PEOPLE_QUERY_KEY }),
        ])
        setToast({
          message:
            action === "delete"
              ? deleteToastMessage(1, result.cloud_sync)
              : skipToastMessage(1, result.cloud_sync),
        })
      } catch (error) {
        setToast({
          message: `Couldn't ${action === "delete" ? "delete" : "skip"}. ${errorText(error)}`,
          error: true,
        })
      } finally {
        setBusyLabel(null)
      }
    },
    [selected, busyLabel, queryClient, setId],
  )

  const countText = !data
    ? null
    : leads.length > 0
      ? `Showing ${start + 1}–${start + leads.length} of ${total.toLocaleString()}${query ? ` matching “${query}”` : ""}`
      : `${total.toLocaleString()} ${total === 1 ? "person" : "people"}`

  return (
    <PeopleShell
      header={
        hideHeader ? undefined : (
          <PageHeader title="People" data-head>
            {scopePicker}
          </PageHeader>
        )
      }
      main={
        <>
          <section className="bar" data-bar>
            <SearchField
              className="bar-search bar-search-wide"
              placeholder="Search by name, headline, handle, or company:name"
              aria-label="Search people in workspace"
              value={text}
              onChange={(event) => setText(event.target.value)}
            />
            {countText ? (
              <span className="bar-count min-w-0 max-w-full overflow-hidden text-ellipsis" title={countText}>
                {countText}
              </span>
            ) : null}
          </section>

          <section className="set-people-grid" data-set-people-grid aria-label="Workspace people">
            {list.error ? (
              <p className="m-0 shrink-0 border-b border-line px-5 py-2.5 text-[13px] text-bad">
                {errorText(list.error)}
              </p>
            ) : null}

            {list.isPending && !data ? (
              <div className="grid-viewport flex-1">
                <EmptyState className="my-10">Loading people…</EmptyState>
              </div>
            ) : !leads.length ? (
              <div className="grid-viewport flex-1">
                <EmptyState className="my-10">
                  {query ? `No people matched “${query}”.` : "No people in this workspace yet."}
                </EmptyState>
              </div>
            ) : (
              <>
                <div
                  ref={viewportRef}
                  className="set-people-table"
                  role="table"
                  aria-label="Workspace people"
                  aria-rowcount={leads.length + 1}
                >
                  <div className="set-people-head" role="row">
                    <span role="columnheader">Name</span>
                    <span role="columnheader">Headline</span>
                    <span role="columnheader" className="c-loc">
                      Location
                    </span>
                    <span role="columnheader" className="c-conn">
                      Connected
                    </span>
                    <span role="columnheader" className="c-warmth right">
                      Warmth
                    </span>
                  </div>
                  <div
                    role="rowgroup"
                    className={list.isPlaceholderData ? "pointer-events-none opacity-60" : undefined}
                  >
                    {leads.map((person) => {
                      const attr = attributionQuery.data?.attribution[person.person_id] ?? null
                      const { operators, topWarmth } = buildOperatorAttribution(
                        attr,
                        person.operators,
                        accountsDirectory,
                      )
                      return (
                        <div
                          key={person.person_id}
                          role="row"
                          data-open={selected?.person_id === person.person_id ? "true" : undefined}
                          className="set-people-row focus-bar"
                        >
                          <div role="cell" className="min-w-0">
                            <span className="inline-flex min-w-0 max-w-full items-center gap-2.5">
                              <ProxiedLinkedinAvatar
                                name={person.name}
                                src={person.profile_picture_url ?? undefined}
                                size={26}
                              />
                              <button
                                type="button"
                                className="set-people-name min-w-0 cursor-pointer truncate border-0 bg-transparent p-0 text-left text-[13px] font-semibold leading-[1.25] text-foreground no-underline after:absolute after:inset-0"
                                onClick={() =>
                                  setSelected((current) =>
                                    current?.person_id === person.person_id ? null : person,
                                  )
                                }
                              >
                                {person.name}
                              </button>
                              {person.linkedin_url ? (
                                <span className="relative z-10 shrink-0">
                                  <LinkedInLink
                                    row={{ name: person.name, linkedin_url: person.linkedin_url }}
                                  />
                                </span>
                              ) : null}
                            </span>
                          </div>
                          <div role="cell" className="min-w-0 break-words">
                            <span className="line-clamp-2 break-words text-xs text-muted-foreground">
                              {person.title ?? "—"}
                            </span>
                          </div>
                          <div role="cell" className="c-loc min-w-0 text-xs text-muted-foreground">
                            <span className="block truncate" title={person.location ?? undefined}>
                              {person.location ?? "—"}
                            </span>
                          </div>
                          <div role="cell" className="c-conn min-w-0">
                            <OperatorBadges operators={operators} personName={person.name} />
                          </div>
                          <div role="cell" className="c-warmth right min-w-0 tabular-nums">
                            {attributionQuery.isPending && topWarmth === null ? (
                              <span className="block text-right text-xs text-muted-foreground">…</span>
                            ) : (
                              <WarmthCell warmth={topWarmth} operators={operators} personName={person.name} />
                            )}
                          </div>
                        </div>
                      )
                    })}
                  </div>
                </div>
                <div className="shrink-0">
                  <Pager
                    page={page}
                    pages={pages}
                    hasNext={data?.hasMore ?? start + leads.length < total}
                    disabled={list.isPlaceholderData}
                    onPage={setPage}
                  />
                </div>
              </>
            )}
          </section>
        </>
      }
      overlays={
        <>
          <DirectoryPersonDrawer
            scope={setId}
            selected={selected}
            operators={selectedAttribution?.operators ?? []}
            onClose={() => setSelected(null)}
            ownNetworkActions={
              selected && isOwnContact
                ? {
                    onSkip: () => void handleOwnNetworkAction("skip"),
                    onDelete: () => void handleOwnNetworkAction("delete"),
                    busy: busyLabel !== null,
                    busyLabel,
                  }
                : undefined
            }
          />
          <Toast toast={toast} onDismiss={() => setToast(null)} className="toast leading-[1.45]" />
        </>
      }
    />
  )
}
