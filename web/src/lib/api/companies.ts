// The Companies page's routes on the local server: company search and per-person network
// attribution, for one scope (the local index or a Powerset set). No name lists every company in
// the scope.

import { body, failure } from "@/lib/api/http"
import type {
  CompanyAttributionResponse,
  CompanyScope,
  CompanySearchRequest,
  CompanySearchResponse,
} from "@/types/companies"

export async function searchCompanies(request: CompanySearchRequest): Promise<CompanySearchResponse> {
  const response = await fetch("/api/companies/search", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  })
  if (!response.ok) throw await failure(response, "Couldn't search companies.")
  return body<CompanySearchResponse>(response)
}

export async function fetchCompanyAttribution(
  scope: CompanyScope,
  personIds: string[],
  signal?: AbortSignal,
): Promise<CompanyAttributionResponse> {
  const response = await fetch("/api/companies/attribution", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scope, person_ids: personIds }),
    signal,
  })
  if (!response.ok) throw await failure(response, "Couldn't load network attribution.")
  return body<CompanyAttributionResponse>(response)
}
