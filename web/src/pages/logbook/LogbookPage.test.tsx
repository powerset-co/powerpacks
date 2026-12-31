import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import type { LogbookConversation, LogbookEntry, LogbookMessage } from "@/lib/api/logbook"
import {
  DM,
  MESSAGES,
  THREAD,
  entryDetail,
  logbookStatus,
  monthlyMessages,
  savedEntry,
} from "@/testing/logbook-fixture"
import { LogbookReader } from "@/pages/people/logbook/LogbookReader"
import { PAYLOAD } from "@/testing/people-fixture"
import { pageResponse } from "@/testing/people-server"
import type { RefreshState } from "@/types/refresh"

import { LogbookPage } from "./LogbookPage"

const CASEY = savedEntry()
const FAMILY = savedEntry({
  slug: "family",
  name: "Family",
  kind: "group",
  parent_id: null,
  messages: 40,
  last_at: "2026-11-30T12:00:00Z",
})
const DAILY_REFRESH: RefreshState = {
  settings: {
    enabled: true,
    time: "09:00",
    label: "9:00 AM",
    frequency: "daily",
    weekday: 0,
    day: 1,
    summary: "daily at 9:00 AM",
  },
  next_run_at: "2026-12-31T09:00:00Z",
  running: null,
  runs: [],
}

function respond(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } })
}

// The bodies of POSTs to the build route.
let built: unknown[] = []
let entriesFixture: LogbookEntry[] = [CASEY, FAMILY]
let conversationsFixture: LogbookConversation[] = [DM]
let messagesFixture: LogbookMessage[] = MESSAGES
let refreshFixture: RefreshState = DAILY_REFRESH

function serve(url: string, init?: RequestInit): Promise<Response> {
  if (url.includes("/tasks/api/refresh")) return Promise.resolve(respond(refreshFixture))
  if (url.includes("/api/people/page")) return Promise.resolve(pageResponse(url, PAYLOAD))
  if (init?.method === "POST") {
    built.push(JSON.parse(typeof init.body === "string" ? init.body : ""))
    return Promise.resolve(respond(logbookStatus({ status: "building", people: ["p3"] })))
  }
  if (url.includes("/logbook/entries")) return Promise.resolve(respond({ entries: entriesFixture }))
  if (url.includes("/logbook/entry?")) {
    const slug = new URL(url, "http://localhost").searchParams.get("slug")
    const entry = entriesFixture.find((row) => row.slug === slug) ?? entriesFixture[0] ?? CASEY
    return Promise.resolve(respond(entryDetail(entry, conversationsFixture)))
  }
  if (url.includes("/logbook/conversation?")) {
    return Promise.resolve(respond({ messages: messagesFixture, participants: null }))
  }
  return Promise.resolve(respond(logbookStatus()))
}

function must<T>(value: T | null): T {
  if (value === null) throw new Error("Expected element")
  return value
}

function Where() {
  const location = useLocation()
  return <output hidden data-at={`${location.pathname}${location.search}`} />
}
const at = () => document.querySelector("[data-at]")?.getAttribute("data-at")

function renderAt(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/logbook" element={<LogbookPage />}>
            <Route index element={null} />
            <Route path="read" element={<LogbookReader />} />
          </Route>
        </Routes>
        <Where />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  built = []
  entriesFixture = [CASEY, FAMILY]
  conversationsFixture = [DM]
  messagesFixture = MESSAGES
  refreshFixture = DAILY_REFRESH
  vi.stubGlobal("fetch", vi.fn(serve))
  Element.prototype.scrollTo = vi.fn()
  HTMLElement.prototype.animate = vi.fn()
  HTMLElement.prototype.getAnimations = () => []
  vi.stubGlobal("matchMedia", (media: string) => ({
    matches: true,
    media,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }))
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {
        // jsdom has no layout.
      }
      unobserve() {
        // See observe.
      }
      disconnect() {
        // See observe.
      }
    },
  )
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", { configurable: true, get: () => 600 })
  Object.defineProperty(HTMLElement.prototype, "offsetWidth", { configurable: true, get: () => 1200 })
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe("LogbookPage", () => {
  it("lists saved logbooks most recent first and filters by name", async () => {
    renderAt("/logbook")
    const rows = await screen.findAllByRole("button", { name: /Casey Delta|Family/ })
    expect(rows.map((row) => row.textContent)).toEqual(["FFamilyGroup", "CDCasey Delta"])
    expect(screen.getByText("2 logbooks")).toBeTruthy()
    fireEvent.change(screen.getByLabelText("Search logbooks"), { target: { value: "case" } })
    expect(screen.queryByRole("button", { name: /Family/ })).toBeNull()
    expect(screen.getByText("1 of 2 logbooks")).toBeTruthy()
  })

  it("opens a row in the reader and Back returns to the list as it was", async () => {
    renderAt("/logbook")
    fireEvent.change(await screen.findByLabelText("Search logbooks"), { target: { value: "case" } })
    fireEvent.click(screen.getByRole("button", { name: "Casey Delta" }))
    await waitFor(() => expect(at()).toBe("/logbook/read?entry=casey-delta-p2"))
    const back = await screen.findByRole("button", { name: "Logbook" })
    // The list is already every logbook: the reader offers no second way there.
    expect(screen.queryByRole("link", { name: "All logbooks" })).toBeNull()
    fireEvent.click(back)
    await waitFor(() => expect(at()).toBe("/logbook"))
    expect(screen.getByRole<HTMLInputElement>("searchbox", { name: "Search logbooks" }).value).toBe("case")
  })

  it("Back from a reader opened directly goes to the list", async () => {
    renderAt("/logbook/read?entry=casey-delta-p2")
    fireEvent.click(await screen.findByRole("button", { name: "Logbook" }))
    await waitFor(() => expect(at()).toBe("/logbook"))
  })

  it("Add searches People by name and builds the picked person's logbook", async () => {
    renderAt("/logbook")
    fireEvent.click(await screen.findByRole("button", { name: "Add" }))
    fireEvent.change(screen.getByRole("searchbox", { name: "Search people by name" }), {
      target: { value: "e" },
    })
    // Casey already has a logbook: Open, not Add.
    const casey = await screen.findByText("Casey Delta", { selector: "[data-add-person] span" })
    expect(casey.closest("li")?.querySelector("button")?.textContent).toBe("Open")
    const riley = screen.getByText("Riley Echo", { selector: "[data-add-person] span" })
    fireEvent.click(riley.closest("li")?.querySelector("button") ?? riley)
    await waitFor(() => expect(built).toEqual([{ people: ["p3"] }]))
    expect(screen.queryByRole("searchbox", { name: "Search people by name" })).toBeNull()
  })

  it("shows labeled channel filter tabs with counts, aligns the active conversation, and handles empty channel filters", async () => {
    const multi = savedEntry({
      channels: ["gmail", "imessage", "whatsapp"],
      channel_counts: { gmail: 1, imessage: 0, whatsapp: 1 },
    })
    entriesFixture = [multi]
    conversationsFixture = [DM, THREAD]
    renderAt("/logbook/read?entry=casey-delta-p2")

    const group = await screen.findByRole("group", { name: "Channels" })
    const allTab = within(group).getByRole("button", { name: "All" })
    const waTab = within(group).getByRole("button", { name: "WhatsApp" })
    const gmailTab = within(group).getByRole("button", { name: "Gmail" })
    const imTab = within(group).getByRole("button", { name: "iMessage" })
    expect(allTab.getAttribute("aria-pressed")).toBe("true")
    expect(allTab.textContent).toContain("2")
    expect(waTab.textContent).toContain("WhatsApp")
    expect(waTab.textContent).toContain("1")
    expect(gmailTab.textContent).toContain("Gmail")
    expect(gmailTab.textContent).toContain("1")

    // Initially open on the WhatsApp DM; switching to Gmail updates the active pane to the Gmail thread.
    await screen.findByRole("heading", { name: "WhatsApp direct messages" })
    fireEvent.click(gmailTab)
    expect(gmailTab.getAttribute("aria-pressed")).toBe("true")
    expect(allTab.getAttribute("aria-pressed")).toBe("false")
    expect(await screen.findByRole("heading", { name: "Dinner plans" })).toBeTruthy()
    expect(document.querySelector("[data-conversation]")?.getAttribute("data-conversation")).toBe(THREAD.path)

    // Filtering to a channel with no matching conversations renders an empty-filter state with reset.
    fireEvent.click(imTab)
    expect(await screen.findByText("No conversations in this channel.")).toBeTruthy()
    expect(document.querySelector("[data-conversation]")).toBeNull()
    fireEvent.click(
      within(must(document.querySelector<HTMLElement>(".logbook-main"))).getByRole("button", { name: "All" }),
    )
    expect(await screen.findByRole("heading", { name: "WhatsApp direct messages" })).toBeTruthy()
  })

  it("defaults messages newest-first, toggles order with scroll reset, and shows full-date span and freshness", async () => {
    entriesFixture = [savedEntry({ updated_at: "2026-12-30T14:22:00Z" })]
    conversationsFixture = [DM]
    messagesFixture = monthlyMessages(2023, 14)
    renderAt("/logbook/read?entry=casey-delta-p2")

    const timeline = await screen.findByRole("navigation", { name: "Timeline" })
    const orderGroup = screen.getByRole("group", { name: "Message order" })
    const newestBtn = within(orderGroup).getByRole("button", { name: "Newest first" })
    const oldestBtn = within(orderGroup).getByRole("button", { name: "Oldest first" })
    expect(newestBtn.getAttribute("aria-pressed")).toBe("true")
    expect(oldestBtn.getAttribute("aria-pressed")).toBe("false")

    // Full-date span + last-updated + auto-refresh cadence rendered in header.
    expect(document.querySelector(".logbook-pane-meta")?.textContent).toBe(
      "3 messages · Sep 3, 2024 – Sep 4, 2024",
    )
    await waitFor(() => {
      const freshness = document.querySelector(".logbook-freshness")?.textContent ?? ""
      expect(freshness).toContain("Updated ")
      expect(freshness).toContain("Auto-refreshes daily at 9:00 AM")
    })

    // Timeline aligns newest at top / oldest at bottom when newest-first.
    expect(
      within(timeline)
        .getAllByRole("heading")
        .map((year) => year.textContent),
    ).toEqual(["2024", "2023"])
    const edgesNewest = [...timeline.querySelectorAll(".logbook-edge")].map((el) => el.textContent)
    expect(edgesNewest).toEqual(["Newest", "Oldest"])
    expect(
      within(timeline)
        .getByRole("button", { name: /^Feb 2024,/ })
        .getAttribute("aria-current"),
    ).toBe("true")

    // Scroll down via Timeline first, then switch to Oldest first and assert order + edges + scroll reset.
    const viewport = must(document.querySelector<HTMLElement>("[data-messages]"))
    const scrolledTo: number[] = []
    Element.prototype.scrollTo = function (this: Element, options?: ScrollToOptions | number) {
      if (typeof options !== "object") return
      const top = options.top ?? this.scrollTop
      scrolledTo.push(top)
      this.scrollTop = top
      this.dispatchEvent(new Event("scroll"))
    }
    fireEvent.click(within(timeline).getByRole("button", { name: /^Jul 2023,/ }))
    expect(
      within(timeline)
        .getByRole("button", { name: /^Jul 2023,/ })
        .getAttribute("aria-current"),
    ).toBe("true")
    scrolledTo.length = 0

    fireEvent.click(oldestBtn)
    expect(oldestBtn.getAttribute("aria-pressed")).toBe("true")
    expect(newestBtn.getAttribute("aria-pressed")).toBe("false")
    expect(
      within(timeline)
        .getAllByRole("heading")
        .map((year) => year.textContent),
    ).toEqual(["2023", "2024"])
    const edgesOldest = [...timeline.querySelectorAll(".logbook-edge")].map((el) => el.textContent)
    expect(edgesOldest).toEqual(["Oldest", "Newest"])
    expect(
      within(timeline)
        .getByRole("button", { name: /^Jan 2023,/ })
        .getAttribute("aria-current"),
    ).toBe("true")
    expect(viewport.scrollTop).toBe(0)
    expect(scrolledTo).toContain(0)
  })
})
