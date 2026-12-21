import type { Account } from "@/lib/api/account"
import { body, failure } from "@/lib/api/http"

export const HILLCLIMB_ALLOWED_EMAIL = "arthur@powerset.co"
export const DEFAULT_HILLCLIMB_URL = "https://search.powerset.dev/admin/hillclimb"

export interface HillclimbTokenPayload {
  access_token: string
  email: string
}

export interface HillclimbUrls {
  embedUrl: string
  externalUrl: string
  targetOrigin: string
}

export function isHillclimbAuthorized(account: Account | undefined): boolean {
  return (
    account?.signed_in === true &&
    typeof account.email === "string" &&
    account.email.trim().toLowerCase() === HILLCLIMB_ALLOWED_EMAIL
  )
}

export const HILLCLIMB_ALLOWED_ORIGIN = "https://search.powerset.dev"

function isAllowedHillclimbTarget(parsed: URL): boolean {
  if (parsed.username || parsed.password) return false
  return parsed.origin === HILLCLIMB_ALLOWED_ORIGIN
}

function configuredHillclimbUrl(): string {
  const env: unknown = import.meta.env.VITE_HILLCLIMB_URL
  return typeof env === "string" ? env.trim() : ""
}

export function resolveHillclimbUrls(overrideUrl?: string): HillclimbUrls {
  const candidate = (overrideUrl ?? configuredHillclimbUrl()).trim()
  let parsed: URL
  try {
    parsed = new URL(candidate !== "" ? candidate : DEFAULT_HILLCLIMB_URL)
    if (!isAllowedHillclimbTarget(parsed)) {
      parsed = new URL(DEFAULT_HILLCLIMB_URL)
    }
  } catch {
    parsed = new URL(DEFAULT_HILLCLIMB_URL)
  }

  const external = new URL(parsed.toString())
  external.searchParams.delete("embed")

  const embed = new URL(external.toString())
  embed.searchParams.set("embed", "1")

  return {
    embedUrl: embed.toString(),
    externalUrl: external.toString(),
    targetOrigin: embed.origin,
  }
}

export async function fetchHillclimbToken(signal?: AbortSignal): Promise<HillclimbTokenPayload> {
  const response = await fetch("/api/powerset/hillclimb-token", {
    signal,
    cache: "no-store",
  })
  if (!response.ok) {
    throw await failure(response, "Couldn't authenticate Hill climb session.")
  }
  return body<HillclimbTokenPayload>(response)
}
