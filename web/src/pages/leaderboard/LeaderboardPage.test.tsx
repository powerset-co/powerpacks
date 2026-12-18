import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeEach, expect, it, vi } from "vitest"

import { motionMedia } from "@/testing/review-fixture"

import { LeaderboardPage } from "./LeaderboardPage"

const auth = vi.hoisted(() => ({ fetchAccount: vi.fn() }))
vi.mock("@/lib/api/account", () => ({ ACCOUNT_KEY: ["account"], ...auth }))

const teamApi = vi.hoisted(() => ({ fetchLeaderboard: vi.fn() }))
vi.mock("@/lib/api/team", () => teamApi)

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <LeaderboardPage />
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.stubGlobal("matchMedia", motionMedia())
  auth.fetchAccount.mockReset()
  teamApi.fetchLeaderboard.mockReset()
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it("blocks non-@powerset.co accounts and never fetches the leaderboard", async () => {
  auth.fetchAccount.mockResolvedValue({
    signed_in: true,
    email: "casey@example.com",
    name: "Casey Example",
    picture: null,
  })
  mount()
  expect(await screen.findByText("Powerset Team Only")).toBeTruthy()
  expect(teamApi.fetchLeaderboard).not.toHaveBeenCalled()
})

it("renders summary cards, source adoption, and ranked members for @powerset.co accounts", async () => {
  auth.fetchAccount.mockResolvedValue({
    signed_in: true,
    email: "jordan@powerset.co",
    name: "Jordan Bravo",
    picture: null,
  })
  teamApi.fetchLeaderboard.mockResolvedValue({
    sources: ["linkedin", "gmail", "whatsapp", "imessage"],
    generated_at: "2026-12-17T20:00:00Z",
    summary: {
      total_members: 2,
      fully_linked_members: 1,
      avg_sources_linked: 3.0,
      team_unique_contacts: 12345,
      source_adoption: { linkedin: 2, gmail: 2, whatsapp: 1, imessage: 1 },
    },
    entries: [
      {
        rank: 1,
        operator_id: "op-1",
        user_id: "u-1",
        name: "Jordan Bravo",
        email: "jordan@powerset.co",
        is_current_user: true,
        sources_linked_count: 4,
        total_sources: 4,
        total_contacts: 8900,
        last_synced_at: new Date().toISOString(),
        sources: {
          linkedin: { linked: true, contacts: 4200 },
          gmail: {
            linked: true,
            contacts: 5100,
            accounts: ["jordan@powerset.co", "jordan@gmail.com"],
          },
          whatsapp: { linked: true, contacts: 800, accounts: ["+14155550101"] },
          imessage: { linked: true, contacts: 600, accounts: ["+14155550101"] },
        },
      },
      {
        rank: 2,
        operator_id: "op-2",
        user_id: "u-2",
        name: "Sam Rivera",
        email: "sam@powerset.co",
        is_current_user: false,
        sources_linked_count: 2,
        total_sources: 4,
        total_contacts: 3445,
        last_synced_at: null,
        sources: {
          linkedin: { linked: true, contacts: 2000 },
          gmail: { linked: true, contacts: 1445 },
          whatsapp: { linked: false, contacts: 0 },
          imessage: { linked: false, contacts: 0 },
        },
      },
    ],
  })

  mount()
  expect(await screen.findByText("Jordan Bravo")).toBeTruthy()
  expect(screen.getByText("You")).toBeTruthy()
  expect(screen.getByText("Sam Rivera")).toBeTruthy()
  expect(screen.getByText("12,345")).toBeTruthy()
  expect(screen.getByText("8,900")).toBeTruthy()
  expect(screen.getByText("3,445")).toBeTruthy()
  expect(screen.getByText("4/4")).toBeTruthy()
  expect(screen.getByText("2/4")).toBeTruthy()
  expect(screen.getByText("Not synced")).toBeTruthy()
  // Linked accounts stay hidden until hovered or clicked, matching operator attribution.
  expect(screen.queryByText("jordan@gmail.com")).toBeNull()
  fireEvent.click(screen.getByRole("button", { name: "Gmail accounts for Jordan Bravo" }))
  expect(screen.getByText("jordan@gmail.com")).toBeTruthy()
  fireEvent.click(screen.getByRole("button", { name: "WhatsApp accounts for Jordan Bravo" }))
  expect(screen.getByText("+1 (415) 555-0101")).toBeTruthy()
  await waitFor(() => expect(teamApi.fetchLeaderboard).toHaveBeenCalledTimes(1))
})
