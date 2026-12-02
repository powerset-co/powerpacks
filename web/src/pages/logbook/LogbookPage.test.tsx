import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { DM, MESSAGES, entryDetail, logbookStatus, savedEntry } from "@/testing/logbook-fixture"
import { LogbookReader } from "@/pages/people/logbook/LogbookReader"
import { PAYLOAD } from "@/testing/people-fixture"
import { pageResponse } from "@/testing/people-server"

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

function respond(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } })
}

// The bodies of POSTs to the build route.
let built: unknown[] = []

function serve(url: string, init?: RequestInit): Promise<Response> {
  if (url.includes("/api/people/page")) return Promise.resolve(pageResponse(url, PAYLOAD))
  if (init?.method === "POST") {
    built.push(JSON.parse(typeof init.body === "string" ? init.body : ""))
    return Promise.resolve(respond(logbookStatus({ status: "building", people: ["p3"] })))
  }
  if (url.includes("/logbook/entries")) return Promise.resolve(respond({ entries: [CASEY, FAMILY] }))
  if (url.includes("/logbook/entry?")) return Promise.resolve(respond(entryDetail(CASEY, [DM])))
  if (url.includes("/logbook/conversation?")) {
    return Promise.resolve(respond({ messages: MESSAGES, participants: null }))
  }
  return Promise.resolve(respond(logbookStatus()))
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
})
