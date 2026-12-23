import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter, useLocation } from "react-router-dom"
import { afterEach, beforeEach, expect, it, vi } from "vitest"

import { Sidebar } from "./Sidebar"

const auth = vi.hoisted(() => ({ fetchAccount: vi.fn(), signIn: vi.fn() }))
const accountsApi = vi.hoisted(() => ({ fetchAccounts: vi.fn() }))
vi.mock("@/lib/api/account", () => ({ ...auth, ACCOUNT_KEY: ["account"] }))
vi.mock("@/lib/api/accounts", () => accountsApi)
vi.mock("@/lib/api/feedback", () => ({ signIn: auth.signIn }))
vi.mock("@/lib/desktop", () => ({ isDesktop: () => true }))
vi.mock("@/lib/api/update", () => ({
  dismissedVersion: () => null,
  checkUpdate: () => Promise.resolve(null),
  UPDATE_INTERVAL_MS: 60_000,
}))
vi.mock("@/lib/api/relay", () => ({ connectRelay: vi.fn() }))
vi.mock("@/lib/features", () => ({ useFeatures: () => ({ support: false, team: false }) }))
vi.mock("@/hooks/useSetupDone", () => ({ useSetupDone: vi.fn(() => false) }))
const install = vi.hoisted(() => ({ fetchInstall: vi.fn() }))
vi.mock("@/lib/api/install", () => install)
vi.mock("@/pages/agent/Chats", () => ({ Chats: () => null }))
vi.mock("./RelayDot", () => ({ RelayDot: () => null }))

function Path() {
  return <span data-testid="path">{useLocation().pathname}</span>
}

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/agent"]}>
        <Sidebar />
        <Path />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  auth.fetchAccount.mockResolvedValue({ signed_in: false, email: null, name: null, picture: null })
  accountsApi.fetchAccounts.mockResolvedValue({ accounts: [], jobs: {}, scheduled: null })
  install.fetchInstall.mockResolvedValue({
    status: "waiting",
    message: "Connect Gmail in your browser",
    steps: {},
  })
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: false,
    media: query,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }))
})
afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.unstubAllGlobals()
})

it("lists the pages, Searches heading the chats instead of a page link", async () => {
  mount()
  await waitFor(() => expect(screen.getByRole("link", { name: "People" })).toBeTruthy())
  expect(screen.queryByRole("link", { name: "Searches" })).toBeNull()
  expect(screen.queryByRole("link", { name: "Setup" })).toBeNull()
  const navOrder = Array.from(document.querySelectorAll("nav a[data-nav]")).map((el) =>
    el.getAttribute("data-nav"),
  )
  expect(navOrder).toEqual(["people", "companies", "sets", "tasks", "logbook", "accounts"])
  const workspacesLink = screen.getByRole("link", { name: "Workspaces" })
  expect(workspacesLink.getAttribute("href")).toBe("/workspaces")
  expect(screen.queryByRole("link", { name: "Sets" })).toBeNull()
})

it("shows the import while it runs, with no dismiss, opening the Import screen", async () => {
  install.fetchInstall.mockResolvedValue({
    status: "running",
    step: "index",
    message: "Building your search index",
    updated_at: "2026-10-30T07:32:12Z",
    steps: {},
  })
  mount()
  expect(await screen.findByText("Importing")).toBeTruthy()
  expect(screen.getByText("Building your search index")).toBeTruthy()
  expect(screen.queryByRole("button", { name: "Dismiss this import" })).toBeNull()
  fireEvent.click(screen.getByRole("button", { name: "View in Accounts" }))
  await waitFor(() => expect(screen.getByTestId("path").textContent).toBe("/accounts"))
})

it("keeps a stopped import, with no dismiss", async () => {
  install.fetchInstall.mockResolvedValue({
    status: "failed",
    step: "gmail_sync",
    message: "Gmail sync stopped",
    updated_at: "2026-10-30T07:32:12Z",
    steps: {},
  })
  mount()
  expect(await screen.findByText("Import stopped")).toBeTruthy()
  expect(screen.queryByRole("button", { name: "Dismiss this import" })).toBeNull()
})

it("lets a finished import be dismissed, and stays dismissed for that run", async () => {
  install.fetchInstall.mockResolvedValue({
    status: "completed",
    step: "ready",
    message: "Search is ready: 378 people searchable.",
    updated_at: "2026-10-30T07:37:30Z",
    steps: {},
  })
  mount()
  expect(await screen.findByText("Import done")).toBeTruthy()
  fireEvent.click(screen.getByRole("button", { name: "Dismiss this import" }))
  expect(screen.queryByText("Import done")).toBeNull()
  cleanup()
  mount()
  await waitFor(() => expect(screen.getByRole("link", { name: "People" })).toBeTruthy())
  expect(screen.queryByText("Import done")).toBeNull()
})

it("flags Accounts in the sidebar when a connected source needs sign-in, not on a fresh install", async () => {
  accountsApi.fetchAccounts.mockResolvedValue({
    accounts: [
      {
        source: "imessage",
        name: "iMessage",
        health: "error",
        note: "Needs Full Disk Access.",
        messages: 0,
        contacts: 0,
        latest_message_at: null,
        last_sync_at: null,
      },
    ],
    jobs: {},
    scheduled: null,
  })
  mount()
  const accountsLink = await screen.findByRole("link", { name: /Accounts/ })
  await waitFor(() => expect(accountsApi.fetchAccounts).toHaveBeenCalled())
  expect(accountsLink.getAttribute("data-needs-attention")).toBeNull()

  cleanup()
  accountsApi.fetchAccounts.mockResolvedValue({
    accounts: [
      {
        source: "linkedin",
        name: "LinkedIn",
        health: "error",
        note: "LinkedIn signed out.",
        messages: 0,
        contacts: 412,
        latest_message_at: null,
        last_sync_at: "2026-12-01T00:00:00Z",
      },
    ],
    jobs: {},
    scheduled: null,
  })
  mount()
  await waitFor(() =>
    expect(screen.getByRole("link", { name: /Accounts/ }).getAttribute("data-needs-attention")).toBe("true"),
  )
  expect(screen.getByLabelText("Needs sign-in")).toBeTruthy()
})

it("shows Leaderboard in the sidebar only for @powerset.co accounts", async () => {
  auth.fetchAccount.mockResolvedValue({
    signed_in: true,
    email: "casey@example.com",
    name: "Casey Example",
    picture: null,
  })
  mount()
  await waitFor(() => expect(screen.getByRole("link", { name: "People" })).toBeTruthy())
  expect(screen.queryByRole("link", { name: "Leaderboard" })).toBeNull()

  cleanup()
  auth.fetchAccount.mockResolvedValue({
    signed_in: true,
    email: "jordan@powerset.co",
    name: "Jordan Bravo",
    picture: null,
  })
  mount()
  expect(await screen.findByRole("link", { name: "Leaderboard" })).toBeTruthy()
})

it("publishes --sidebar-w on the document root and updates on collapse and unmount", () => {
  mount()
  expect(document.documentElement.style.getPropertyValue("--sidebar-w")).toBe("260px")
  fireEvent.click(screen.getByRole("button", { name: "Collapse sidebar" }))
  expect(document.documentElement.style.getPropertyValue("--sidebar-w")).toBe("56px")
  cleanup()
  expect(document.documentElement.style.getPropertyValue("--sidebar-w")).toBe("")
})
