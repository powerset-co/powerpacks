import { keepPreviousData, useQuery, useQueryClient } from "@tanstack/react-query"
import { useCallback, useEffect, useState, type ReactNode } from "react"

import {
  buildOperatorAttribution,
  DirectoryPersonDrawer,
  EmptyState,
  OperatorBadges,
  Page,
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
import { PageTable, Pager } from "@/pages/companies/parts"
import { CARD, WIDE_ONLY } from "@/pages/companies/table"
import { LinkedInLink } from "@/pages/searches/run/LinkedInLink"

import { deleteToastMessage, skipToastMessage } from "./hooks/useDecisions"
import { PEOPLE_QUERY_KEY } from "./hooks/usePeopleList"

const PAGE_SIZE = 50
const TYPING_MS = 200

function linkedinSlugFromUrl(url: string | null | undefined): string {
  if (!url) return ""
  const match = /\/in\/([^/?#]+)/i.exec(url)
  return match?.[1]?.toLowerCase() ?? ""
}

export function SetPeopleView({ setId, scopePicker }: { setId: string; scopePicker: ReactNode }) {
  const queryClient = useQueryClient()
  const [text, setText] = useState("")
  const [query, setQuery] = useState("")
  const [page, setPage] = useState(0)
  const [selected, setSelected] = useState<SetPersonRow | null>(null)
  const [busyLabel, setBusyLabel] = useState<string | null>(null)
  const [toast, setToast] = useState<ToastMessage | null>(null)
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

  const list = useQuery({
    queryKey: ["set-people", setId, query, page],
    queryFn: ({ signal }) => fetchSetPeople(setId, query, page, PAGE_SIZE, signal),
    placeholderData: keepPreviousData,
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
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ["set-people", setId] }),
          queryClient.invalidateQueries({ queryKey: ["set-people-attribution", setId] }),
          queryClient.invalidateQueries({ queryKey: ["directory-person-detail"] }),
          queryClient.invalidateQueries({ queryKey: PEOPLE_QUERY_KEY }),
        ])
        setSelected(null)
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

  return (
    <>
      <Page title="People" actions={scopePicker}>
        <div className="flex flex-wrap items-center gap-2">
          <SearchField
            className="w-full sm:w-[360px]"
            placeholder="Search by name, headline, handle, or company:name"
            aria-label="Search people in set"
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
          {data ? (
            <span className="ml-auto text-[13px] text-muted-foreground">
              {total.toLocaleString()} {total === 1 ? "person" : "people"}
            </span>
          ) : null}
        </div>

        {list.error ? <p className="m-0 text-[13px] text-bad">{errorText(list.error)}</p> : null}

        <section
          className={`${CARD} ${list.isPlaceholderData ? "pointer-events-none opacity-60" : ""}`}
          aria-label="Set people"
        >
          {list.isPending && !data ? (
            <EmptyState className="my-6">Loading people…</EmptyState>
          ) : !leads.length ? (
            <EmptyState className="my-6">
              {query ? `No people matched “${query}”.` : "No people in this set yet."}
            </EmptyState>
          ) : (
            <>
              <p className="m-0 px-5 pt-3 text-xs text-muted-foreground">
                Showing {start + 1}–{start + leads.length} of {total.toLocaleString()}
                {query ? ` matching “${query}”` : ""}
              </p>
              <PageTable
                label="Set people"
                columns={[
                  { label: "Name", className: "font-medium" },
                  { label: "Headline", className: "break-words" },
                  { label: "Location", className: `text-muted-foreground ${WIDE_ONLY}` },
                  { label: "Connected", className: WIDE_ONLY },
                  { label: "Warmth", className: `text-right tabular-nums ${WIDE_ONLY}` },
                ]}
                grid="grid-cols-[minmax(0,1.15fr)_minmax(0,1.35fr)_minmax(0,0.95fr)_minmax(120px,0.75fr)_88px] max-[680px]:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]"
                rowClassName="relative hover:bg-secondary"
                items={leads}
                getKey={(person) => person.person_id}
                cells={(person) => {
                  const attr = attributionQuery.data?.attribution[person.person_id] ?? null
                  const { operators, topWarmth } = buildOperatorAttribution(
                    attr,
                    person.operators,
                    accountsDirectory,
                  )
                  return [
                    <span key="name" className="inline-flex min-w-0 max-w-full items-center gap-2">
                      <ProxiedLinkedinAvatar
                        name={person.name}
                        src={person.profile_picture_url ?? undefined}
                        size={26}
                      />
                      <button
                        type="button"
                        className="min-w-0 cursor-pointer truncate border-0 bg-transparent p-0 text-left font-medium text-foreground after:absolute after:inset-0 hover:underline"
                        onClick={() => setSelected(person)}
                      >
                        {person.name}
                      </button>
                      {person.linkedin_url ? (
                        <span className="relative z-10 shrink-0">
                          <LinkedInLink row={{ name: person.name, linkedin_url: person.linkedin_url }} />
                        </span>
                      ) : null}
                    </span>,
                    <span key="title" className="line-clamp-2 break-words text-muted-foreground">
                      {person.title ?? "—"}
                    </span>,
                    <span
                      key="loc"
                      className="block truncate text-muted-foreground"
                      title={person.location ?? undefined}
                    >
                      {person.location ?? "—"}
                    </span>,
                    <OperatorBadges key="connected" operators={operators} personName={person.name} />,
                    attributionQuery.isPending && topWarmth === null ? (
                      <span key="warmth" className="block text-right text-muted-foreground">
                        …
                      </span>
                    ) : (
                      <WarmthCell
                        key="warmth"
                        warmth={topWarmth}
                        operators={operators}
                        personName={person.name}
                      />
                    ),
                  ]
                }}
              />
              <Pager
                page={page}
                pages={pages}
                hasNext={data?.hasMore ?? start + leads.length < total}
                disabled={list.isPlaceholderData}
                onPage={setPage}
              />
            </>
          )}
        </section>
      </Page>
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
  )
}
