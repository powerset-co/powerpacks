import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, expect, it, vi } from "vitest"

import type { AccountsPayload } from "@/types/accounts"
import type { RefreshRun, RefreshState } from "@/types/refresh"

import { pick } from "@/testing/select"

import { clock, when } from "./format"
import { RefreshPage } from "./RefreshPage"

const run: RefreshRun = {
  id: 7,
  trigger: "daily",
  status: "needs_you",
  started_at: "2026-11-03T06:00:04-08:00",
  finished_at: "2026-11-03T06:11:20-08:00",
  pid: 0,
  missed_days: 1,
  sources: [
    { source: "gmail", status: "skipped", accounts: [] },
    { source: "whatsapp", status: "synced", accounts: [] },
  ],
  people_before: 12,
  people_after: 26,
  index_rebuilt: true,
  problems: [
    {
      source: "gmail",
      title: "Gmail sign-in expired for casey@example.com",
      detail: "Reconnect it here; it syncs right after, with all the mail since.",
      action: "Reconnect Gmail",
      href: "/tasks",
    },
    {
      source: "whatsapp",
      title: "WhatsApp unlinked this Mac",
      detail: "Scan the QR code again on Accounts to keep WhatsApp in sync.",
      action: "Link WhatsApp",
      href: "/accounts?source=whatsapp",
    },
  ],
  message: "Search is ready.",
  error: "",
  log: "",
}

const state: RefreshState = {
  settings: {
    enabled: false,
    time: "06:00",
    label: "6:00 AM",
    frequency: "daily",
    weekday: 0,
    day: 1,
    summary: "daily at 6:00 AM",
  },
  next_run_at: null,
  running: null,
  runs: [run],
}

function mount(element: React.ReactElement, path = "/tasks") {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[path]}>{element}</MemoryRouter>
    </QueryClientProvider>,
  )
}

// GET /accounts/api/accounts: one mailbox expired, one healthy.
const mailbox = { messages: 1, contacts: 1, latest_message_at: null, last_sync_at: null }
let accounts: AccountsPayload = {
  accounts: [
    { ...mailbox, source: "gmail", name: "casey@example.com", health: "error", note: "Sign-in expired." },
    { ...mailbox, source: "gmail", name: "work@example.com", health: "ok", note: "Signed in." },
  ],
  jobs: {},
  scheduled: null,
}

function serve(answer: (url: string, options?: RequestInit) => RefreshState) {
  const fetch = vi.fn((url: string, options?: RequestInit) =>
    Promise.resolve(
      new Response(
        url === "/accounts/api/accounts" ? JSON.stringify(accounts) : JSON.stringify(answer(url, options)),
        {
          status: 200,
        },
      ),
    ),
  )
  vi.stubGlobal("fetch", fetch)
  return fetch
}

/** Whether the page asked for this URL. */
function fetchCalled(url: string): boolean {
  return vi.mocked(globalThis.fetch).mock.calls.some(([called]) => called === url)
}

/** Whether the page posted exactly this settings form. */
function sent(fetch: { mock: { calls: [string, RequestInit?][] } }, form: string): boolean {
  return fetch.mock.calls.some(
    ([url, options]) =>
      url === "/tasks/api/refresh/settings" &&
      options?.body instanceof URLSearchParams &&
      options.body.toString() === form,
  )
}

/** The settings form the page posted. */
function posted(fetch: { mock: { calls: [string, RequestInit?][] } }): string {
  const sent = fetch.mock.calls.find(([url]) => url === "/tasks/api/refresh/settings")?.[1]?.body
  return sent instanceof URLSearchParams ? sent.toString() : ""
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  window.localStorage.clear()
})

it("turns the scheduled refresh on before the server answers, then saves it", async () => {
  let answer: (response: Response) => void = () => undefined
  const fetch = vi.fn((url: string, options?: RequestInit) =>
    options?.method === "POST"
      ? new Promise<Response>((resolve) => (answer = resolve))
      : Promise.resolve(new Response(JSON.stringify(url === "/accounts/api/accounts" ? accounts : state))),
  )
  vi.stubGlobal("fetch", fetch)
  mount(<RefreshPage />)
  const toggle = await screen.findByRole("switch", { name: "Refresh automatically" })
  expect(toggle.getAttribute("aria-checked")).toBe("false")
  fireEvent.click(toggle)
  await waitFor(() => expect(toggle.getAttribute("aria-checked")).toBe("true"))
  expect(posted(fetch)).toBe("enabled=true")
  answer(
    new Response(
      JSON.stringify({
        ...state,
        settings: { ...state.settings, enabled: true },
        next_run_at: "2026-11-04T06:00:00-08:00",
      }),
    ),
  )
  expect(await screen.findByText(/Next run/)).toBeTruthy()
  expect(toggle.getAttribute("aria-checked")).toBe("true")
})

it("changes the time from the picker", async () => {
  const fetch = serve((_url, options) =>
    options?.method === "POST"
      ? { ...state, settings: { ...state.settings, time: "07:00", label: "7:00 AM" } }
      : state,
  )
  mount(<RefreshPage />)
  await screen.findByRole("combobox", { name: "Time of day" })
  pick("Time of day", "7:00 AM")
  await waitFor(() => {
    expect(posted(fetch)).toBe("time=07%3A00")
  })
})

it("picks weekly on a day, then monthly on a date", async () => {
  let saved = state.settings
  const fetch = serve((_url, options) => {
    if (options?.method === "POST" && options.body instanceof URLSearchParams)
      for (const [name, value] of options.body)
        saved = { ...saved, [name]: name === "frequency" ? value : Number(value) }
    return { ...state, settings: saved }
  })
  mount(<RefreshPage />)
  await screen.findByRole("combobox", { name: "Repeat" })
  expect(screen.queryByRole("combobox", { name: "Day of the week" })).toBeNull()
  pick("Repeat", "Weekly")
  await waitFor(() => expect(posted(fetch)).toBe("frequency=weekly"))
  pick("Day of the week", "Friday")
  await waitFor(() => expect(sent(fetch, "weekday=4")).toBe(true))
  pick("Repeat", "Monthly")
  expect(await screen.findByRole("combobox", { name: "Day of the month" })).toBeTruthy()
  expect(screen.queryByRole("combobox", { name: "Day of the week" })).toBeNull()
  pick("Day of the month", "15th")
  await waitFor(() => expect(sent(fetch, "day=15")).toBe(true))
})

it("starts a refresh now and shows it running", async () => {
  const running = { ...run, id: 8, status: "running" as const, finished_at: "", problems: [] }
  serve((_url, options) => (options?.method === "POST" ? { ...state, running, runs: [running, run] } : state))
  mount(<RefreshPage />)
  fireEvent.click(await screen.findByRole("button", { name: "Refresh now" }))
  expect(await screen.findByRole("button", { name: /Refreshing/ })).toHaveProperty("disabled", true)
  expect(screen.getByRole("link", { name: "See progress" }).getAttribute("href")).toBe("/accounts?view=sync")
})

it("lists runs with people change and what to do", async () => {
  serve(() => state)
  mount(<RefreshPage />)
  expect(await screen.findByText("+14")).toBeTruthy()
  expect(screen.getByRole("columnheader", { name: "People change" })).toBeTruthy()
  expect(screen.getByText("· Scheduled · caught up 2 days", { exact: false })).toBeTruthy()
  // The time shows the duration on hover; no line repeats when it started.
  expect(screen.getByRole("tooltip", { hidden: true }).textContent).toBe("Duration 11 min")
  expect(screen.queryByText(/Started /)).toBeNull()
  // The latest run needs you, so what to do shows under it.
  expect(screen.queryByText("Nothing needs you.")).toBeNull()
  // A skipped source is a yellow warning badge, a synced one a green check; no slow native tooltip.
  expect(screen.getByLabelText("Gmail: Skipped: not signed in").dataset.sourceStatus).toBe("skipped")
  expect(screen.getByLabelText("WhatsApp: Synced").dataset.sourceStatus).toBe("synced")
  expect(screen.getByRole("link", { name: "Link WhatsApp" }).getAttribute("href")).toBe(
    "/accounts?source=whatsapp",
  )
  // Nothing to click: rows don't expand.
  expect(screen.queryByRole("button", { expanded: true })).toBeNull()
})

it("reconnects an expired Gmail mailbox on the page and lists only the expired ones", async () => {
  const fetch = serve(() => state)
  mount(<RefreshPage />)
  fireEvent.click(await screen.findByRole("button", { name: "Reconnect" }))
  expect(screen.queryByText("work@example.com")).toBeNull()
  await waitFor(() => {
    const sent = fetch.mock.calls.find(([url]) => url === "/accounts/api/reconnect")?.[1]?.body
    expect(sent instanceof URLSearchParams ? sent.toString() : "").toBe("email=casey%40example.com")
  })
})

it("shows Gmail's sign-in block only while a mailbox is expired, from the live accounts", async () => {
  serve(() => ({ ...state, runs: [] }))
  mount(<RefreshPage />)
  // No run has flagged it: the expired mailbox still has its Reconnect, at the top of the page.
  expect(await screen.findByRole("region", { name: "Gmail sign-in" })).toBeTruthy()
  expect(screen.getByRole("button", { name: "Reconnect" })).toBeTruthy()
  cleanup()
  const saved = accounts
  accounts = { ...accounts, accounts: accounts.accounts.map((account) => ({ ...account, health: "ok" })) }
  serve(() => state)
  mount(<RefreshPage />)
  expect(await screen.findByText("Gmail sign-in expired for casey@example.com")).toBeTruthy()
  expect(screen.queryByRole("region", { name: "Gmail sign-in" })).toBeNull()
  expect(screen.queryByRole("button", { name: "Reconnect" })).toBeNull()
  accounts = saved
})

it("hides Gmail's sign-in block once every mailbox is signed in, even after an earlier job", async () => {
  const saved = accounts
  // A sync or reconnect from earlier stays in the server's jobs until it restarts.
  accounts = {
    ...accounts,
    accounts: accounts.accounts.map((account) => ({ ...account, health: "ok" })),
    jobs: { "casey@example.com": { state: "done", step: "Synced." } },
  }
  serve(() => state)
  mount(<RefreshPage />)
  await screen.findByRole("heading", { name: "Scheduled tasks" })
  await waitFor(() => expect(fetchCalled("/accounts/api/accounts")).toBe(true))
  await new Promise((resolve) => setTimeout(resolve, 50))
  expect(screen.queryByRole("region", { name: "Gmail sign-in" })).toBeNull()
  expect(screen.queryByText("Signed in")).toBeNull()
  accounts = saved
})

it("closes Gmail's sign-in block with × once the reconnected mailbox is signed in", async () => {
  const saved = accounts
  serve(() => state)
  mount(<RefreshPage />)
  // Nothing signed in yet: no ×, the expired mailbox can't be hidden.
  fireEvent.click(await screen.findByRole("button", { name: "Reconnect" }))
  expect(screen.queryByRole("button", { name: "Dismiss" })).toBeNull()
  accounts = { ...accounts, accounts: accounts.accounts.map((account) => ({ ...account, health: "ok" })) }
  expect(await screen.findByText("Signed in")).toBeTruthy()
  fireEvent.click(screen.getByRole("button", { name: "Dismiss" }))
  expect(screen.queryByRole("region", { name: "Gmail sign-in" })).toBeNull()
  accounts = saved
})

it("is named Scheduled tasks", async () => {
  serve(() => state)
  mount(<RefreshPage />)
  expect(await screen.findByRole("heading", { name: "Scheduled tasks" })).toBeTruthy()
})

it("formats times the way the page reads", () => {
  expect(clock("06:00")).toBe("6:00 AM")
  expect(clock("18:30")).toBe("6:30 PM")
  const now = new Date(2026, 10, 3, 12)
  expect(when(new Date(2026, 10, 3, 6).toISOString(), now)).toBe("Today 6:00 AM")
  expect(when(new Date(2026, 10, 4, 6).toISOString(), now)).toBe("Tomorrow 6:00 AM")
})

it("shows what went wrong under every run that has a problem, and nothing under a fine one", async () => {
  const fine = { ...run, id: 4, status: "ok" as const, problems: [], error: "" }
  const failed = { ...run, id: 3, status: "failed" as const, problems: [], error: "The refresh stopped." }
  serve(() => ({ ...state, runs: [run, fine, failed] }))
  mount(<RefreshPage />)
  await screen.findByText("The refresh stopped.")
  expect(screen.getAllByRole("article", { name: "Run details" })).toHaveLength(2)
})

it("shows negative people change cleanly under People change", async () => {
  const shrunk = { ...run, id: 9, status: "ok" as const, people_before: 509, people_after: 508, problems: [] }
  serve(() => ({ ...state, runs: [shrunk] }))
  mount(<RefreshPage />)
  expect(await screen.findByRole("columnheader", { name: "People change" })).toBeTruthy()
  expect(screen.getByText("-1")).toBeTruthy()
})
