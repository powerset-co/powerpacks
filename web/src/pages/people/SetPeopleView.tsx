import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { useEffect, useState, type ReactNode } from "react"

import { Drawer, DrawerClose, EmptyState, Page, SearchField } from "@/components/shared"
import { Badge } from "@/components/ui/badge"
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

function connectedSummary(person: SetPersonRow): string {
  const ops = person.operators ?? []
  if (!ops.length) return "—"
  const names = ops.map((op) => op.operator_name).filter(Boolean)
  if (names.length <= 2) return names.join(", ")
  return `${names.slice(0, 2).join(", ")} +${names.length - 2}`
}

function SetPersonDrawer({ selected, onClose }: { selected: SetPersonRow | null; onClose: () => void }) {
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
  const operators = selected?.operators ?? []

  return (
    <Drawer
      open={selected !== null}
      label={name || "Person details"}
      contentKey={selected?.person_id ?? null}
      leaving={false}
      onTransitionEnd={() => undefined}
    >
      <div className="flex flex-col gap-5 p-5">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <h2 className="m-0 break-words text-base font-semibold text-foreground">{name}</h2>
              {linkedin ? <LinkedInLink row={{ name, linkedin_url: linkedin }} /> : null}
            </div>
            {headline ? <p className="m-0 mt-1 text-[13px] text-muted-foreground">{headline}</p> : null}
            {location ? <p className="m-0 mt-0.5 text-xs text-muted-foreground">{location}</p> : null}
          </div>
          <DrawerClose onClose={onClose} />
        </div>

        {operators.length > 0 ? (
          <section className="flex flex-col gap-1.5">
            <h3 className="m-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Connected via
            </h3>
            <div className="flex flex-wrap gap-1.5">
              {operators.map((op) => (
                <Badge key={op.operator_id} variant="muted" className="text-xs font-normal">
                  {op.operator_name}
                  {op.source_channels.length ? ` (${op.source_channels.join(", ")})` : ""}
                </Badge>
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
                          <span className="text-[13px] font-medium text-foreground">
                            {pos.title ?? "Position"}
                            {company ? ` · ${company}` : ""}
                          </span>
                          <Badge variant={pos.is_current ? "ok" : "muted"}>
                            {pos.is_current ? "Current" : "Past"}
                          </Badge>
                        </div>
                        {span ? <span className="text-xs text-muted-foreground">{span}</span> : null}
                        {pos.description ? (
                          <p className="m-0 whitespace-pre-line text-xs leading-relaxed text-muted-foreground">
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
                <p className="m-0 whitespace-pre-line text-xs leading-relaxed text-muted-foreground">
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
                    <li key={`${edu.school_name ?? edu.school ?? ""}-${idx}`}>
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
  const total = data?.totalCount ?? 0
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE))
  const start = page * PAGE_SIZE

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
                  { label: "Activity", className: `text-right tabular-nums ${WIDE_ONLY}` },
                ]}
                grid="grid-cols-[minmax(0,1.1fr)_minmax(0,1.4fr)_minmax(0,1fr)_minmax(140px,1fr)_76px] max-[680px]:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]"
                rowClassName="relative hover:bg-secondary"
                items={leads}
                getKey={(person) => person.person_id}
                cells={(person) => [
                  <span key="name" className="inline-flex min-w-0 items-center gap-1.5">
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
                  <span key="title" className="text-muted-foreground">
                    {person.title ?? "—"}
                  </span>,
                  <span key="loc" className="truncate text-muted-foreground">
                    {person.location ?? "—"}
                  </span>,
                  <span key="ops" className="truncate text-xs text-muted-foreground">
                    {connectedSummary(person)}
                  </span>,
                  <span key="act" className="text-right text-xs text-muted-foreground">
                    {person.interaction_level ?? "—"}
                  </span>,
                ]}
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
      <SetPersonDrawer selected={selected} onClose={() => setSelected(null)} />
    </>
  )
}
