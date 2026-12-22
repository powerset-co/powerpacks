// The Searches page's JSON routes and saved tags on the Python review server.

import { body, failure } from "@/lib/api/http"
import type {
  BadResultsPayload,
  CatalogPayload,
  PersonPayload,
  SearchRunPayload,
  SearchScope,
  SetDetail,
  Tagged,
  TagsPayload,
} from "@/types/searches"

const API = "/searches"
const SCOPE = "/api/search/scope"

export async function fetchCatalog(signal?: AbortSignal): Promise<CatalogPayload> {
  const response = await fetch(`${API}/api/catalog`, { signal })
  if (!response.ok) throw await failure(response, "Couldn't load searches.")
  return body<CatalogPayload>(response)
}

/** The run as it shows now. */
export async function fetchSearchRun(runId: string, signal?: AbortSignal): Promise<SearchRunPayload> {
  const response = await fetch(`${API}/api/search.json?run_id=${encodeURIComponent(runId)}`, { signal })
  if (!response.ok) throw await failure(response, "Couldn't load search.")
  return body<SearchRunPayload>(response)
}

/** The people the run's Powerset search turned down, once their download is in. */
export async function fetchBadResults(runId: string, signal?: AbortSignal): Promise<BadResultsPayload> {
  const response = await fetch(`${API}/api/bad.json?run_id=${encodeURIComponent(runId)}`, { signal })
  if (!response.ok) throw await failure(response, "Couldn't load bad results.")
  return body<BadResultsPayload>(response)
}

/** One person's full profile, for the drawer. */
export async function fetchPerson(
  runId: string,
  personId: string,
  signal?: AbortSignal,
): Promise<PersonPayload> {
  const query = `run_id=${encodeURIComponent(runId)}&person_id=${encodeURIComponent(personId)}`
  const response = await fetch(`${API}/api/search/person?${query}`, { signal })
  if (!response.ok) throw await failure(response, "Couldn't load this profile.")
  return body<PersonPayload>(response)
}

export async function fetchTags(runId: string): Promise<TagsPayload> {
  const response = await fetch(`${API}/tags?run_id=${encodeURIComponent(runId)}`)
  if (!response.ok) throw await failure(response, "Couldn't load tags.")
  return body<TagsPayload>(response)
}

export async function writeTags(runId: string, tagged: Tagged): Promise<{ ok: boolean }> {
  const response = await fetch(`${API}/tags`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({ run_id: runId, person_id: "", comment: "", tagged: JSON.stringify(tagged) }),
  })
  if (!response.ok) throw await failure(response, "Couldn't save tags.")
  return body<{ ok: boolean }>(response)
}

/** One Powerset set and its members, as the Powerset API shows it. */
export async function fetchSetDetail(setId: string): Promise<SetDetail> {
  const response = await fetch(`/api/search/set?set_id=${encodeURIComponent(setId)}`)
  if (!response.ok) throw await failure(response, "Couldn't load this workspace.")
  return body<SetDetail>(response)
}

/** A new set you own, with you as its one member. */
export async function createSet(name: string): Promise<{ id: string }> {
  const response = await fetch("/api/search/sets", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  })
  if (!response.ok) throw await failure(response, "Couldn't create the workspace.")
  return body<{ id: string }>(response)
}

/** Deletes a set you own, for everyone in it. */
export async function deleteSet(setId: string): Promise<void> {
  const response = await fetch("/api/search/set/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ set_id: setId }),
  })
  if (!response.ok) throw await failure(response, "Couldn't delete the workspace.")
}

/** A new invite link to a set you own, to send to whoever should join. */
export async function inviteToSet(setId: string): Promise<{ invite_url: string }> {
  const response = await fetch("/api/search/set/invite", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ set_id: setId }),
  })
  if (!response.ok) throw await failure(response, "Couldn't send the invite.")
  return body<{ invite_url: string }>(response)
}

/** Where chat can search: the signed-in user's Powerset sets, and this Mac's local index if any. */
export async function fetchSearchScope(signal?: AbortSignal): Promise<SearchScope> {
  const response = await fetch(SCOPE, { signal })
  if (!response.ok) throw await failure(response, "Couldn't load your workspaces.")
  return body<SearchScope>(response)
}
