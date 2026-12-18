// Set-scoped People browsing and profile hydration via the local server's Powerset API proxy.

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
  company_name?: string | null
  company?: string | null
  is_current?: boolean | null
  start_date?: string | null
  end_date?: string | null
  description?: string | null
}

export interface SetPersonEducation {
  school_name?: string | null
  school?: string | null
  degree?: string | null
  field_of_study?: string | null
  start_date?: string | null
  end_date?: string | null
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
  hydrated_context?: {
    name?: string | null
    headline?: string | null
    location?: string | null
    summary?: string | null
    linkedin_url?: string | null
    positions?: SetPersonPosition[]
    education?: SetPersonEducation[]
  } | null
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
  if (!response.ok) throw await failure(response, "Couldn't load people for this set.")
  return body<SetPeopleResponse>(response)
}

export async function fetchSetPersonDetail(personId: string, signal?: AbortSignal): Promise<SetPersonDetail> {
  const params = new URLSearchParams({ person_id: personId })
  const response = await fetch(`/api/set-people/person?${params.toString()}`, { signal })
  if (!response.ok) throw await failure(response, "Couldn't load this person's profile.")
  return body<SetPersonDetail>(response)
}
