import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, expect, it, vi } from "vitest"
import type { AccountsPayload } from "@/types/accounts"
import { AccountsSettings } from "./AccountsSettings"

const api = vi.hoisted(() => ({ fetchAccounts: vi.fn(), reconnectGmail: vi.fn(), removeGmail: vi.fn() }))
vi.mock("@/lib/api/accounts", () => api)
vi.mock("@/lib/desktop", () => ({ isDesktop: () => false }))
afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

const PAYLOAD: AccountsPayload = {
  accounts: [
    {
      source: "gmail",
      name: "casey@example.com",
      health: "ok",
      note: "Up to date.",
      messages: 120,
      contacts: 40,
      latest_message_at: null,
      last_sync_at: null,
    },
  ],
  jobs: {},
  scheduled: "daily at 6:00 AM",
}
function mount() {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter>
        <AccountsSettings />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
it("shows loading placeholders, then expandable account data", async () => {
  let resolve!: (payload: AccountsPayload) => void
  api.fetchAccounts.mockReturnValue(
    new Promise<AccountsPayload>((done) => {
      resolve = done
    }),
  )
  mount()
  expect(screen.getByLabelText("Loading accounts")).toBeTruthy()
  resolve(PAYLOAD)
  const title = await screen.findByText("Gmail")
  const details = title.closest("details")
  if (!details) throw new Error("Expected expandable account row")
  expect(details.open).toBe(false)
  fireEvent.click(title)
  expect(details.open).toBe(true)
  expect(screen.getByText("120")).toBeTruthy()
  expect(screen.getByText("Syncs daily at 6:00 AM.")).toBeTruthy()
  fireEvent.click(title)
  expect(details.open).toBe(false)
})
it("keeps each Gmail mailbox, reconnects an expired one in place, and removes any", async () => {
  api.fetchAccounts.mockResolvedValue({
    ...PAYLOAD,
    accounts: [PAYLOAD.accounts[0], { ...PAYLOAD.accounts[0], name: "jordan@example.com", health: "error" }],
  })
  api.reconnectGmail.mockResolvedValue(undefined)
  api.removeGmail.mockResolvedValue(undefined)
  mount()
  const gmailTitle = await screen.findByText("Gmail")
  const gmailSummary = gmailTitle.closest("summary")
  if (!gmailSummary) throw new Error("Expected Gmail summary row")
  expect(within(gmailSummary).getByText("Needs sign-in")).toBeTruthy()
  expect(within(gmailSummary).queryByText("Connected")).toBeNull()
  fireEvent.click(gmailTitle)
  expect(screen.getByText("casey@example.com")).toBeTruthy()
  expect(screen.getByText("jordan@example.com")).toBeTruthy()
  expect(screen.queryByRole("link", { name: /Scheduled tasks/ })).toBeNull()
  // Only the expired mailbox offers Reconnect; every mailbox offers Remove.
  expect(screen.getAllByRole("button", { name: "Reconnect" })).toHaveLength(1)
  expect(screen.getAllByRole("button", { name: "Remove" })).toHaveLength(2)
  fireEvent.click(screen.getByRole("button", { name: "Reconnect" }))
  expect(api.reconnectGmail).toHaveBeenCalledWith("jordan@example.com")
  const jordan = screen.getByText("jordan@example.com").closest("[data-account]")
  if (!(jordan instanceof HTMLElement)) throw new Error("Expected the expired mailbox")
  fireEvent.click(within(jordan).getByRole("button", { name: "Remove" }))
  expect(api.removeGmail).toHaveBeenCalledWith("jordan@example.com")
})
it("never syncs from a card, and shows a running sync's step", async () => {
  const account = {
    ...PAYLOAD.accounts[0],
    source: "whatsapp" as const,
    name: "WhatsApp data",
    health: "warning" as const,
  }
  api.fetchAccounts.mockResolvedValue({
    ...PAYLOAD,
    accounts: [account],
    jobs: { whatsapp: { state: "running", step: "Syncing messages" } },
  })
  mount()
  fireEvent.click(await screen.findByText("WhatsApp"))
  expect(await screen.findByText("Syncing messages")).toBeTruthy()
  expect(screen.queryByRole("button", { name: "Sync" })).toBeNull()
})
it("disables Reconnect on other Gmail mailboxes while one mailbox is signing in", async () => {
  api.fetchAccounts.mockResolvedValue({
    ...PAYLOAD,
    accounts: [
      { ...PAYLOAD.accounts[0], name: "first@example.com", health: "error" },
      { ...PAYLOAD.accounts[0], name: "second@example.com", health: "error" },
    ],
    jobs: { "first@example.com": { state: "running", step: "Finish signing in to Google in your browser…" } },
  })
  mount()
  fireEvent.click(await screen.findByText("Gmail"))
  expect(await screen.findByText("Finish signing in to Google in your browser…")).toBeTruthy()
  expect(screen.getByRole("button", { name: "Reconnect" }).hasAttribute("disabled")).toBe(true)
})
