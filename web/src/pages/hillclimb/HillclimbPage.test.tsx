import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, cleanup, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, expect, it, vi } from "vitest"

import type * as HillclimbModule from "@/lib/api/hillclimb"
import { HillclimbPage } from "./HillclimbPage"

const accountApi = vi.hoisted(() => ({ fetchAccount: vi.fn() }))
const hillclimbApi = vi.hoisted(() => ({ fetchHillclimbToken: vi.fn() }))

vi.mock("@/lib/api/account", () => ({ ...accountApi, ACCOUNT_KEY: ["account"] }))
vi.mock("@/lib/api/hillclimb", async () => {
  const actual = await vi.importActual<typeof HillclimbModule>("@/lib/api/hillclimb")
  return { ...actual, fetchHillclimbToken: hillclimbApi.fetchHillclimbToken }
})

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <HillclimbPage />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
})

afterEach(() => {
  cleanup()
})

it("blocks non-Arthur accounts and never loads the iframe or fetches a token", async () => {
  accountApi.fetchAccount.mockResolvedValue({
    signed_in: true,
    email: "teammate@powerset.co",
    name: "Teammate",
    picture: null,
  })

  mount()

  expect(await screen.findByText("Restricted")).toBeTruthy()
  expect(document.querySelector("iframe")).toBeNull()
  expect(hillclimbApi.fetchHillclimbToken).not.toHaveBeenCalled()
})

it("renders the Hill climb iframe for arthur@powerset.co and completes origin-pinned postMessage handoff", async () => {
  accountApi.fetchAccount.mockResolvedValue({
    signed_in: true,
    email: "arthur@powerset.co",
    name: "Arthur",
    picture: null,
  })
  hillclimbApi.fetchHillclimbToken.mockResolvedValue({
    access_token: "test-jwt-token",
    email: "arthur@powerset.co",
  })

  mount()

  const iframe = await screen.findByTitle("Hill climb")
  expect(iframe.getAttribute("src")).toBe("https://search.powerset.dev/admin/hillclimb?embed=1")
  expect(iframe.getAttribute("referrerpolicy")).toBe("origin")

  const link = screen.getByRole("link", { name: /Open in browser/i })
  expect(link.getAttribute("href")).toBe("https://search.powerset.dev/admin/hillclimb")

  if (!(iframe instanceof HTMLIFrameElement)) {
    throw new Error("expected iframe element")
  }
  const contentWindow = iframe.contentWindow
  if (!contentWindow) {
    throw new Error("expected iframe contentWindow")
  }
  const postMessage = vi.spyOn(contentWindow, "postMessage").mockImplementation(() => undefined)

  await waitFor(() => expect(hillclimbApi.fetchHillclimbToken).toHaveBeenCalledOnce())

  // Untrusted origin must be ignored
  act(() => {
    window.dispatchEvent(
      new MessageEvent("message", {
        origin: "https://evil.example.com",
        source: contentWindow,
        data: { type: "HILLCLIMB_EMBED_READY" },
      }),
    )
  })
  expect(postMessage).not.toHaveBeenCalled()

  // Trusted search.powerset.dev origin receives token pinned to exact targetOrigin
  act(() => {
    window.dispatchEvent(
      new MessageEvent("message", {
        origin: "https://search.powerset.dev",
        source: contentWindow,
        data: { type: "HILLCLIMB_EMBED_READY" },
      }),
    )
  })

  await waitFor(() => {
    expect(postMessage).toHaveBeenCalledWith(
      { type: "POWERPACKS_AUTH_TOKEN", accessToken: "test-jwt-token" },
      "https://search.powerset.dev",
    )
  })
  expect(await screen.findByText("Connected")).toBeTruthy()
})

it("strictly pins resolveHillclimbUrls to https://search.powerset.dev and rejects unsafe overrides", async () => {
  const { resolveHillclimbUrls } = await import("@/lib/api/hillclimb")
  expect(resolveHillclimbUrls("https://search.powerset.dev/admin/hillclimb").targetOrigin).toBe(
    "https://search.powerset.dev",
  )
  // Non-default port, HTTP localhost, and arbitrary third-party hosts fall back to pinned prod origin
  for (const bad of [
    "https://search.powerset.dev:8443/admin/hillclimb",
    "http://localhost:5173/admin/hillclimb",
    "http://127.0.0.1:5173/admin/hillclimb",
    "https://evil.example.com/admin/hillclimb",
  ]) {
    const resolved = resolveHillclimbUrls(bad)
    expect(resolved.targetOrigin).toBe("https://search.powerset.dev")
    expect(resolved.embedUrl).toBe("https://search.powerset.dev/admin/hillclimb?embed=1")
  }
})
