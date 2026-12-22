// Set-scoped and local directory person browsing & profile hydration via the local server.

import { body, failure } from "@/lib/api/http"

export interface SetPersonOperator {
  operator_id: string
  operator_name: string
  source_channels: string[]
  gmail_accounts?: string[] | null
}

export interface SetPersonRow {
  person_id: string
  name: string
  title: string | null
  company: string | null
  location: string | null
  linkedin_url: string | null
  profile_picture_url: string | null
  interaction_level: string | null
  is_own_contact?: boolean
  operators?: SetPersonOperator[]
}

export interface SetPeopleResponse {
  totalCount: number
  resultsReturned: number
  hasMore: boolean
  leads: SetPersonRow[]
}

export interface SetPersonPosition {
  title?: string | null
  position_title?: string | null
  company_name?: string | null
  company?: string | null
  company_id?: string | null
  company_logo_url?: string | null
  logo_url?: string | null
  company_linkedin_url?: string | null
  company_domain?: string | null
  company_headcount?: number | null
  company_stage?: string | null
  company_funding_total?: number | null
  is_current?: boolean | null
  start_date?: string | null
  end_date?: string | null
  location?: string | null
  description?: string | null
}

export interface SetPersonEducation {
  school_name?: string | null
  school?: string | null
  degree?: string | null
  field_of_study?: string | null
  start_year?: number | null
  end_year?: number | null
  start_date?: string | null
  end_date?: string | null
}

export interface HydratedPersonContext {
  person_id?: string | null
  name?: string | null
  headline?: string | null
  location?: string | null
  summary?: string | null
  linkedin_url?: string | null
  profile_picture_url?: string | null
  positions?: SetPersonPosition[]
  education?: SetPersonEducation[]
}

export interface LocalRelationshipEvent {
  date: string
  summary: string
}

export interface LocalRelationshipContext {
  parent_id: string
  linkedin_only?: boolean
  relationship_kind?: string
  relationship_kind_source?: string
  relationship_to_owner?: string
  warmth?: number | null
  tags?: string[]
  note?: string
  events?: LocalRelationshipEvent[]
  shared_context?: string[]
  topics?: string[]
  employers?: string[]
  school?: string
  location?: string
  aliases?: string[]
  emails?: string[]
  phones?: string[]
}

export function hasLocalRelationshipContent(context?: LocalRelationshipContext | null): boolean {
  if (!context) return false
  const kind = (context.relationship_kind ?? "").trim()
  return Boolean(
    (context.relationship_to_owner ?? "").trim() ||
    (kind && kind !== "unknown") ||
    typeof context.warmth === "number" ||
    (context.events?.length ?? 0) > 0 ||
    (context.shared_context?.length ?? 0) > 0 ||
    (context.topics?.length ?? 0) > 0 ||
    (context.tags?.length ?? 0) > 0 ||
    (context.note ?? "").trim() ||
    (context.emails?.length ?? 0) > 0 ||
    (context.phones?.length ?? 0) > 0,
  )
}

export interface SetPersonDetail {
  id: string
  full_name?: string | null
  headline?: string | null
  location_raw?: string | null
  summary?: string | null
  public_profile_url?: string | null
  public_identifier?: string | null
  profile_picture_url?: string | null
  hydrated_context?: HydratedPersonContext | null
  local_context?: LocalRelationshipContext | null
}

export async function fetchSetPeople(
  setId: string,
  search: string,
  page: number,
  pageSize = 50,
  signal?: AbortSignal,
): Promise<SetPeopleResponse> {
  const params = new URLSearchParams({
    set_id: setId,
    page: String(page),
    page_size: String(pageSize),
  })
  if (search.trim()) params.set("search", search.trim())
  const response = await fetch(`/api/set-people?${params.toString()}`, { signal })
  if (!response.ok) throw await failure(response, "Couldn't load people for this workspace.")
  return body<SetPeopleResponse>(response)
}

export interface PersonDetailOptions {
  scope?: string
  publicIdentifier?: string | null
}

export async function fetchSetPersonDetail(
  personId: string,
  signal?: AbortSignal,
  options?: PersonDetailOptions,
): Promise<SetPersonDetail> {
  const params = new URLSearchParams()
  if (personId.trim()) params.set("person_id", personId.trim())
  const scope = options?.scope?.trim()
  if (scope) params.set("scope", scope)
  const slug = options?.publicIdentifier?.trim()
  if (slug) params.set("public_identifier", slug)
  const response = await fetch(`/api/set-people/person?${params.toString()}`, { signal })
  if (!response.ok) throw await failure(response, "Couldn't load this person's profile.")
  return body<SetPersonDetail>(response)
}
