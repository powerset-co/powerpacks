import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { useEffect, useState, type ReactNode } from "react"

import {
  buildOperatorAttribution,
  Drawer,
  DrawerClose,
  EmptyState,
  OperatorBadges,
  OperatorSourceList,
  Page,
  ProxiedLinkedinAvatar,
  SearchField,
  WarmthBar,
  WarmthCell,
  type OperatorAttributionItem,
} from "@/components/shared"
import { Badge } from "@/components/ui/badge"
import { useOperatorAccounts } from "@/hooks/useOperatorAccounts"
import { fetchCompanyAttribution } from "@/lib/api/companies"
import { errorText } from "@/lib/api/http"
import {
  fetchSetPeople,
  fetchSetPersonDetail,
  type SetPersonDetail,
  type SetPersonPosition,
  type SetPersonRow,
} from "@/lib/api/setPeople"
import { PageTable, Pager } from "@/pages/companies/parts"
import { CARD, WIDE_ONLY } from "@/pages/companies/table"
import { LinkedInLink } from "@/pages/searches/run/LinkedInLink"

const PAGE_SIZE = 50
const TYPING_MS = 200

function dateSpan(start?: string | null, end?: string | null, isCurrent?: boolean | null): string {
  const fmt = (raw?: string | null) => (raw ? raw.slice(0, 7) : "")
  const s = fmt(start)
  const e = isCurrent ? "Present" : fmt(end)
  if (s && e) return `${s} – ${e}`
  return s || e
}

function positionCompany(pos: SetPersonPosition): string {
  return (pos.company_name ?? pos.company ?? "").trim()
}

function SetPersonDrawer({
  selected,
  operators,
  onClose,
}: {
  selected: SetPersonRow | null
  operators: readonly OperatorAttributionItem[]
  onClose: () => void
}) {
  const detail = useQuery({
    queryKey: ["set-person-detail", selected?.person_id],
    queryFn: ({ signal }) => fetchSetPersonDetail(selected?.person_id ?? "", signal),
    enabled: selected !== null,
    retry: false,
  })

  useEffect(() => {
    if (!selected) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [selected, onClose])

  const data: SetPersonDetail | undefined = detail.data
  const hc = data?.hydrated_context ?? null
  const name = hc?.name ?? data?.full_name ?? selected?.name ?? ""
  const headline = hc?.headline ?? data?.headline ?? selected?.title ?? ""
  const location = hc?.location ?? data?.location_raw ?? selected?.location ?? ""
  const summary = hc?.summary ?? data?.summary ?? ""
  const linkedin = hc?.linkedin_url ?? data?.public_profile_url ?? selected?.linkedin_url ?? ""
  const positions = hc?.positions ?? []
  const education = hc?.education ?? []

  return (
    <Drawer
      open={selected !== null}
      label={name || "Person details"}
      contentKey={selected?.person_id ?? null}
      leaving={false}
      onTransitionEnd={() => undefined}
    >
      <div className="flex min-w-0 max-w-full flex-col gap-5 overflow-hidden">
        <div className="drawer-top flex min-w-0 items-start justify-between gap-3">
          <div className="flex min-w-0 flex-1 items-start gap-3">
            {name ? (
              <ProxiedLinkedinAvatar name={name} src={selected?.profile_picture_url ?? undefined} size={40} />
            ) : null}
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <h2 className="m-0 break-words text-base font-semibold text-foreground">{name}</h2>
                {linkedin ? <LinkedInLink row={{ name, linkedin_url: linkedin }} /> : null}
              </div>
              {headline ? (
                <p className="m-0 mt-1 break-words text-[13px] text-muted-foreground">{headline}</p>
              ) : null}
              {location ? (
                <p className="m-0 mt-0.5 break-words text-xs text-muted-foreground">{location}</p>
              ) : null}
            </div>
          </div>
          <DrawerClose onClose={onClose} />
        </div>

        {operators.length > 0 ? (
          <section className="flex flex-col gap-2">
            <h3 className="m-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Connected via
            </h3>
            <div className="flex flex-col gap-2">
              {operators.map((op) => (
                <div
                  key={op.operator_id}
                  className="flex flex-col gap-2 rounded-md border border-line bg-surface-1 p-3"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-xs font-semibold text-foreground">{op.operator_name}</span>
                    {op.warmth !== null ? (
                      <span className="inline-flex shrink-0 items-center gap-1.5 font-mono text-xs tabular-nums text-foreground">
                        <WarmthBar value={op.warmth} />
                        <span>{op.warmth.toFixed(1)}</span>
                      </span>
                    ) : null}
                  </div>
                  <OperatorSourceList operator={op} />
                </div>
              ))}
            </div>
          </section>
        ) : null}

        {detail.isPending ? (
          <p className="m-0 text-[13px] text-muted-foreground">Loading full profile…</p>
        ) : detail.error ? (
          <p className="m-0 text-[13px] text-bad">{errorText(detail.error)}</p>
        ) : (
          <>
            {positions.length > 0 ? (
              <section className="flex flex-col gap-2.5">
                <h3 className="m-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  Experience
                </h3>
                <ul className="m-0 flex list-none flex-col gap-3 p-0">
                  {positions.map((pos, idx) => {
                    const company = positionCompany(pos)
                    const span = dateSpan(pos.start_date, pos.end_date, pos.is_current)
                    return (
                      <li
                        key={`${pos.title ?? ""}-${company}-${idx}`}
                        className="flex flex-col gap-1 border-b border-line pb-2.5 last:border-b-0 last:pb-0"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="break-words text-[13px] font-medium text-foreground">
                            {pos.title ?? "Position"}
                            {company ? ` · ${company}` : ""}
                          </span>
                          <Badge variant={pos.is_current ? "ok" : "muted"}>
                            {pos.is_current ? "Current" : "Past"}
                          </Badge>
                        </div>
                        {span ? <span className="text-xs text-muted-foreground">{span}</span> : null}
                        {pos.description ? (
                          <p className="m-0 whitespace-pre-line break-words text-xs leading-relaxed text-muted-foreground">
                            {pos.description}
                          </p>
                        ) : null}
                      </li>
                    )
                  })}
                </ul>
              </section>
            ) : null}

            {summary ? (
              <section className="flex flex-col gap-1.5">
                <h3 className="m-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  About
                </h3>
                <p className="m-0 whitespace-pre-line break-words text-xs leading-relaxed text-muted-foreground">
                  {summary}
                </p>
              </section>
            ) : null}

            {education.length > 0 ? (
              <section className="flex flex-col gap-1.5">
                <h3 className="m-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  Education
                </h3>
                <ul className="m-0 flex list-none flex-col gap-1.5 p-0 text-xs text-muted-foreground">
                  {education.map((edu, idx) => (
                    <li key={`${edu.school_name ?? edu.school ?? ""}-${idx}`} className="break-words">
                      <span className="font-medium text-foreground">{edu.school_name ?? edu.school}</span>
                      {[edu.degree, edu.field_of_study].filter(Boolean).length
                        ? ` — ${[edu.degree, edu.field_of_study].filter(Boolean).join(", ")}`
                        : ""}
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}
          </>
        )}
      </div>
    </Drawer>
  )
}

export function SetPeopleView({ setId, scopePicker }: { setId: string; scopePicker: ReactNode }) {
  const [text, setText] = useState("")
  const [query, setQuery] = useState("")
  const [page, setPage] = useState(0)
  const [selected, setSelected] = useState<SetPersonRow | null>(null)
  const accountsDirectory = useOperatorAccounts()

  useEffect(() => {
    const timer = setTimeout(() => {
      setQuery(text.trim())
      setPage(0)
    }, TYPING_MS)
    return () => clearTimeout(timer)
  }, [text])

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
      <SetPersonDrawer
        selected={selected}
        operators={selectedAttribution?.operators ?? []}
        onClose={() => setSelected(null)}
      />
    </>
  )
}
