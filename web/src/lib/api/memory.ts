import { body, failure } from "@/lib/api/http"
import type {
  MemoryChannel,
  MemoryPersonDetail,
  MemoryScope,
  MemorySearchResponse,
  MemoryStatus,
  MemoryThreadDetail,
} from "@/types/memory"

export const MEMORY_STATUS_KEY = ["memory", "status"] as const

export async function fetchMemoryStatus(signal?: AbortSignal): Promise<MemoryStatus> {
  const response = await fetch("/api/memory", { signal })
  if (!response.ok) throw await failure(response, "Could not load Memory status.")
  return body<MemoryStatus>(response)
}

export async function startMemoryBuild(mode: "incremental" | "rebuild"): Promise<MemoryStatus> {
  const response = await fetch("/api/memory/build", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ mode }),
  })
  if (!response.ok) throw await failure(response, "Could not start Memory build.")
  return body<MemoryStatus>(response)
}

export async function stopMemoryBuild(): Promise<MemoryStatus> {
  const response = await fetch("/api/memory/stop", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({}),
  })
  if (!response.ok) throw await failure(response, "Could not stop Memory build.")
  return body<MemoryStatus>(response)
}

export interface MemorySearchParams {
  query: string
  scope: MemoryScope
  channel: MemoryChannel
  includeAutomated: boolean
  limit?: number
}

export async function searchMemory(
  params: MemorySearchParams,
  signal?: AbortSignal,
): Promise<MemorySearchResponse> {
  const qs = new URLSearchParams({
    q: params.query,
    scope: params.scope,
    channel: params.channel,
    include_automated: params.includeAutomated ? "1" : "0",
    limit: String(params.limit ?? 25),
  })
  const response = await fetch(`/api/memory/search?${qs.toString()}`, { signal })
  if (!response.ok) throw await failure(response, "Memory search failed.")
  return body<MemorySearchResponse>(response)
}

export async function fetchMemoryPerson(parentId: string, signal?: AbortSignal): Promise<MemoryPersonDetail> {
  const qs = new URLSearchParams({ id: parentId })
  const response = await fetch(`/api/memory/person?${qs.toString()}`, { signal })
  if (!response.ok) throw await failure(response, "Could not load person memory.")
  return body<MemoryPersonDetail>(response)
}

export async function fetchMemoryThread(threadId: string, signal?: AbortSignal): Promise<MemoryThreadDetail> {
  const qs = new URLSearchParams({ id: threadId })
  const response = await fetch(`/api/memory/thread?${qs.toString()}`, { signal })
  if (!response.ok) throw await failure(response, "Could not load conversation.")
  return body<MemoryThreadDetail>(response)
}
