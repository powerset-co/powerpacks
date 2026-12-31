import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { useEffect, useMemo, useState } from "react"

import {
  buildOperatorAttribution,
  CompanyLogo,
  DirectoryPersonDrawer,
  EmptyState,
  OperatorBadges,
  ProxiedLinkedinAvatar,
  WarmthCell,
} from "@/components/shared"
import { EntityNotes, type AuthorWarmthEntry } from "@/components/shared/EntityNotes"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { lookupOperatorAccounts, useOperatorAccounts } from "@/hooks/useOperatorAccounts"
import { recordActivity } from "@/lib/activity"
import { fetchCompanyAttribution, searchCompanies } from "@/lib/api/companies"
import { errorText } from "@/lib/api/http"
import { useFeedbackScope, type FeedbackFocus } from "@/lib/feedbackContext"
import { LinkedInLink } from "@/pages/searches/run/LinkedInLink"
import type { Company, CompanyPerson, CompanyScope } from "@/types/companies"

import { CardHead, PageTable, Pager } from "./parts"
import { CARD, count, location, WIDE_ONLY } from "./table"

export const PEOPLE_PAGE_SIZE = 50
const TYPING_MS = 200

/** The person's LinkedIn profile; the cloud's placeholder people ("synth-…") have none. */
function profile(person: CompanyPerson): string {
  const handle = person.public_identifier
  return handle && !handle.startsWith("synth-") ? `https://www.linkedin.com/in/${handle}` : ""
}

function tenure(years: number | null): string {
  return years != null && years > 0 ? `${years}y` : "–"
}

/** One company: its header, then all people with a current or past position there, searched server-side. */
export function CompanyView({
  company,
  scope,
  onBack,
}: {
  company: Company
  scope: CompanyScope
  onBack: () => void
}) {
  const [page, setPage] = useState(0)
  const [query, setQuery] = useState("")
  const [settledQuery, setSettledQuery] = useState("")
  const [selection, setSelection] = useState<{
    scope: CompanyScope
    companyId: string
    person: CompanyPerson
  } | null>(null)
  const selected = selection?.scope === scope && selection.companyId === company.id ? selection.person : null
  const accountsDirectory = useOperatorAccounts()

  const companyFocus = useMemo<FeedbackFocus>(
    () => ({
      kind: "company",
      label: company.name,
      detail: location(company) || undefined,
      company: {
        id: company.id,
        name: company.name,
        scope,
        people_query: settledQuery || null,
      },
    }),
    [company, scope, settledQuery],
  )
  useFeedbackScope("company", companyFocus)

  useEffect(() => {
    const timer = setTimeout(() => {
      const next = query.trim()
      setSettledQuery(next)
      setPage(0)
      if (next) recordActivity("search", next, { surface: "company_people", company: company.name, scope })
    }, TYPING_MS)
    return () => clearTimeout(timer)
  }, [query, company.name, scope])

  const people_page = useQuery({
    queryKey: ["company-people", scope, company.id, settledQuery, page],
    queryFn: async () => {
      const response = await searchCompanies({
        scope,
        id: company.id,
        name: company.name,
        include_people: true,
        include_descriptions: false,
        position_type: "all",
        people_limit: PEOPLE_PAGE_SIZE,
        people_offset: page * PEOPLE_PAGE_SIZE,
        ...(settledQuery ? { people_query: settledQuery } : {}),
        people_sort: "current",
        people_dir: "desc",
        limit: 10,
      })
      return response.companies.find(({ id }) => id === company.id) ?? company
    },
    placeholderData: keepPreviousData,
    retry: false,
  })
  const loaded = people_page.data ?? null
  const error = people_page.error ? errorText(people_page.error) : null

  const shown = loaded ?? company
  const people = loaded?.people ?? []
  const personIds = people.map((person) => person.id)
  const attributionQuery = useQuery({
    queryKey: ["company-attribution", scope, personIds],
    queryFn: ({ signal }) => fetchCompanyAttribution(scope, personIds, signal),
    enabled: personIds.length > 0,
    retry: false,
  })
  const pages = Math.max(1, Math.ceil(shown.people_count / PEOPLE_PAGE_SIZE))
  const start = page * PEOPLE_PAGE_SIZE
  const where = location(shown)

  const companyAuthorWarmth = useMemo<AuthorWarmthEntry[]>(() => {
    const byOperator = new Map<
      string,
      { operator_id: string; operator_name: string; emails: Set<string>; warmth: number }
    >()
    for (const attr of Object.values(attributionQuery.data?.attribution ?? {})) {
      for (const op of attr.operators) {
        if (typeof op.warmth !== "number") continue
        const linked = lookupOperatorAccounts(accountsDirectory, op.operator_id, op.operator_name)
        const existing = byOperator.get(op.operator_id)
        if (existing) {
          existing.warmth = Math.max(existing.warmth, op.warmth)
          for (const d of op.gmail_account_details) existing.emails.add(d.email)
          for (const mail of linked?.gmail ?? []) existing.emails.add(mail)
        } else {
          const emails = new Set<string>([
            ...op.gmail_account_details.map((d) => d.email),
            ...(linked?.gmail ?? []),
          ])
          byOperator.set(op.operator_id, {
            operator_id: op.operator_id,
            operator_name: op.operator_name,
            emails,
            warmth: op.warmth,
          })
        }
      }
    }
    return [...byOperator.values()].map((item) => ({
      operator_id: item.operator_id,
      operator_name: item.operator_name,
      emails: [...item.emails],
      warmth: item.warmth,
    }))
  }, [attributionQuery.data?.attribution, accountsDirectory])

  const selectedAttribution = selected
    ? buildOperatorAttribution(
        attributionQuery.data?.attribution[selected.id] ?? null,
        (selected.network ?? []).map((item) => ({
          operator_id: item.operator_id,
          operator_name: item.operator_name,
          source_channels: [],
        })),
        accountsDirectory,
      )
    : null

  const selectedTarget = selected
    ? {
        person_id: selected.id,
        name: selected.name,
        title: selected.position_title,
        linkedin_url: profile(selected) || null,
        profile_picture_url: selected.profile_picture_url ?? null,
        public_identifier: selected.public_identifier,
      }
    : null

  return (
    <>
      <div>
        <Button variant="ghost" onClick={onBack}>
          ← Back to results
        </Button>
      </div>

      <section className={`${CARD} flex flex-wrap items-start gap-4 px-5 py-4`}>
        <CompanyLogo company={shown.name} src={shown.logo_url ?? undefined} size={24} className="mt-1" />
        <div className="min-w-0 flex-1">
          <h2 className="m-0 break-words text-lg font-semibold">{shown.name}</h2>
          {where ? <p className="m-0 mt-1 text-[13px] text-muted-foreground">{where}</p> : null}
        </div>
        <div className="text-[13px] text-muted-foreground sm:text-right">
          <div>Headcount: {count(shown.headcount)}</div>
          <div>People: {count(company.people_count)}</div>
        </div>
      </section>

      <EntityNotes
        entityType="company"
        entityId={company.id}
        entityName={shown.name}
        scope={scope}
        authorWarmth={companyAuthorWarmth}
        className={`${CARD} px-5 py-4`}
      />

      <section className={CARD} aria-label="People">
        <CardHead title={`People (${count(shown.people_count)})`}>
          <Input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="Search people by name or title..."
            aria-label="Search people by name"
            className="h-8 w-full sm:w-[320px]"
          />
        </CardHead>
        {error ? (
          <p className="m-0 px-5 py-4 text-[13px] text-bad">{error}</p>
        ) : !loaded ? (
          <EmptyState className="my-6">Loading people…</EmptyState>
        ) : !people.length ? (
          <EmptyState className="my-6">
            {settledQuery ? "No people matched that search." : "No people found for this company."}
          </EmptyState>
        ) : (
          <>
            <p className="m-0 px-5 pt-3 text-xs text-muted-foreground">
              Showing {start + 1}–{start + people.length} of {shown.people_count.toLocaleString()}
              {settledQuery ? ` matching “${settledQuery}”` : ""}
            </p>
            <PageTable
              label="People"
              columns={[
                { label: "Name", className: "font-medium" },
                { label: "Position", className: "break-words" },
                { label: "Connected", className: WIDE_ONLY },
                { label: "Warmth", className: `text-right tabular-nums ${WIDE_ONLY}` },
                { label: "Tenure", className: `text-right tabular-nums text-muted-foreground ${WIDE_ONLY}` },
                { label: "Current/Past" },
              ]}
              grid="grid-cols-[minmax(0,1.2fr)_minmax(0,1.35fr)_minmax(112px,0.75fr)_84px_56px_96px] max-[680px]:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_96px]"
              rowClassName="relative hover:bg-secondary"
              items={people}
              getKey={(person) => `${person.id}:${person.position_title}`}
              cells={(person) => {
                const attr = attributionQuery.data?.attribution[person.id] ?? null
                const fallbackOps = (person.network ?? []).map((item) => ({
                  operator_id: item.operator_id,
                  operator_name: item.operator_name,
                  source_channels: [],
                }))
                const { operators, topWarmth } = buildOperatorAttribution(
                  attr,
                  fallbackOps,
                  accountsDirectory,
                )
                const pending = attributionQuery.isPending && personIds.length > 0
                const linkedinUrl = profile(person)
                return [
                  <span
                    key="name"
                    className="inline-flex min-w-0 max-w-full items-center gap-2 [&_.result-linkedin]:ml-0 [&_.result-linkedin]:mr-0"
                  >
                    <ProxiedLinkedinAvatar
                      name={person.name}
                      src={person.profile_picture_url ?? undefined}
                      size={26}
                    />
                    <button
                      type="button"
                      className="min-w-0 cursor-pointer truncate border-0 bg-transparent p-0 text-left font-medium text-foreground after:absolute after:inset-0 hover:underline"
                      onClick={() => setSelection({ scope, companyId: company.id, person })}
                    >
                      {person.name}
                    </button>
                    {linkedinUrl ? (
                      <span className="relative z-10 shrink-0">
                        <LinkedInLink row={{ name: person.name, linkedin_url: linkedinUrl }} />
                      </span>
                    ) : null}
                  </span>,
                  <span key="position" className="line-clamp-2 break-words text-muted-foreground">
                    {person.position_title || "—"}
                  </span>,
                  pending && operators.length === 0 ? (
                    <span key="connected" className="text-muted-foreground">
                      …
                    </span>
                  ) : (
                    <OperatorBadges key="connected" operators={operators} personName={person.name} />
                  ),
                  pending && topWarmth === null ? (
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
                  <span key="tenure" className="block text-right">
                    {tenure(person.tenure_years)}
                  </span>,
                  <Badge key="status" variant={person.is_current ? "ok" : "muted"}>
                    {person.is_current ? "Current" : "Past"}
                  </Badge>,
                ]
              }}
            />
          </>
        )}
        <Pager
          page={page}
          pages={pages}
          hasNext={shown.people_has_more ?? start + people.length < shown.people_count}
          disabled={people_page.isPlaceholderData}
          onPage={setPage}
        />
      </section>

      <DirectoryPersonDrawer
        scope={scope}
        selected={selectedTarget}
        operators={selectedAttribution?.operators ?? []}
        company={{ id: company.id, name: shown.name }}
        onClose={() => setSelection(null)}
      />
    </>
  )
}
