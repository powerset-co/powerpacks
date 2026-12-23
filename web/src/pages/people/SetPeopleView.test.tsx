import fs from "node:fs"
import path from "node:path"
import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, beforeAll, expect, it, vi } from "vitest"

import { SetPeopleView } from "./SetPeopleView"

beforeAll(() => {
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", { configurable: true, get: () => 800 })
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    value: (media: string) => ({
      matches: true,
      media,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }),
  })
  if (!("ResizeObserver" in globalThis)) {
    Object.defineProperty(globalThis, "ResizeObserver", {
      value: class {
        observe = () => undefined
        unobserve = () => undefined
        disconnect = () => undefined
      },
    })
  }
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.resetAllMocks()
})

function json(payload: unknown): Response {
  return new Response(JSON.stringify(payload), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  })
}

it("searches all people in a set and opens a profile drawer with current and past experience", async () => {
  const fetchMock = vi.fn((url: string) => {
    if (url === "/api/team/leaderboard") {
      return Promise.resolve(json({ sources: [], entries: [], summary: {}, generated_at: "" }))
    }
    if (url === "/api/companies/attribution") {
      return Promise.resolve(
        json({
          attribution: {
            "p-rag": {
              person_id: "p-rag",
              sources: [{ channel: "gmail", total_interactions: 12, operator_count: 1 }],
              operators: [
                {
                  operator_id: "op-1",
                  operator_name: "Jonathan Swanson",
                  channels: ["gmail", "linkedin"],
                  gmail_interactions: 12,
                  message_interactions: null,
                  gmail_account_details: [{ email: "jonathan@thumbtack.com", interactions: 12 }],
                  warmth: 2.5,
                },
              ],
              total_interactions: 12,
              warmth: 2.5,
            },
          },
        }),
      )
    }
    if (url.startsWith("/api/set-people/person")) {
      return Promise.resolve(
        json({
          id: "p-rag",
          full_name: "Raghavendra Prabhu",
          headline: "VP of Engineering at Headway",
          hydrated_context: {
            name: "Raghavendra Prabhu",
            headline: "VP of Engineering at Headway",
            location: "Saratoga, California",
            positions: [
              {
                title: "VP of Engineering",
                company_name: "Headway",
                company_stage: "SERIES_D",
                is_current: true,
                start_date: "2026-03-01",
              },
              {
                title: "CTO / Head of Engineering",
                company_name: "Covariant",
                is_current: false,
                start_date: "2020-12-01",
                end_date: "2023-06-01",
              },
            ],
            education: [
              {
                school_name: "UIUC",
                degree: "MS",
                field_of_study: "Computer Science",
                start_year: 2001,
                end_year: 2002,
              },
            ],
          },
        }),
      )
    }
    return Promise.resolve(
      json({
        totalCount: 1,
        resultsReturned: 1,
        hasMore: false,
        leads: [
          {
            person_id: "p-rag",
            name: "Raghavendra Prabhu",
            title: "VP of Engineering at Headway",
            company: "Headway",
            location: "Saratoga, California",
            linkedin_url: "https://www.linkedin.com/in/rvprabhu/",
            profile_picture_url: null,
            interaction_level: "51-100",
            operators: [
              {
                operator_id: "op-1",
                operator_name: "Jonathan Swanson",
                source_channels: ["gmail", "linkedin"],
              },
            ],
          },
        ],
      }),
    )
  })
  vi.stubGlobal("fetch", fetchMock)

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SetPeopleView setId="set-powerset" scopePicker={null} />
    </QueryClientProvider>,
  )

  expect(await screen.findByText("Raghavendra Prabhu")).toBeTruthy()
  const badge = await screen.findByRole("button", {
    name: "Jonathan Swanson connection sources for Raghavendra Prabhu",
  })
  expect(badge).toBeTruthy()
  expect(await screen.findByText("2.5")).toBeTruthy()

  fireEvent.click(badge)
  expect(screen.getByText("Jonathan Swanson")).toBeTruthy()
  expect(screen.getByText("jonathan@thumbtack.com")).toBeTruthy()

  fireEvent.change(screen.getByRole("searchbox", { name: "Search people in workspace" }), {
    target: { value: "rag" },
  })
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url.includes("search=rag"))).toBe(true))
  const summary = await screen.findByTitle(/Showing 1–1 of 1 matching “rag”/)
  expect(summary.className).toContain("overflow-hidden")
  expect(summary.className).toContain("text-ellipsis")
  const table = screen.getByRole("table", { name: "Workspace people" })
  expect(table.className).toContain("set-people-table")
  expect(table.querySelector(".set-people-head")).toBeTruthy()
  expect(table.querySelector(".set-people-row")).toBeTruthy()

  fireEvent.click(screen.getByRole("button", { name: "Raghavendra Prabhu" }))
  expect(await screen.findByText("CTO / Head of Engineering")).toBeTruthy()
  expect(screen.getByText("Covariant")).toBeTruthy()
  expect(screen.getByText(/Series D/)).toBeTruthy()
  expect(screen.getByText("Dec 2020 – Jun 2023")).toBeTruthy()
  expect(screen.getByText("UIUC")).toBeTruthy()
  expect(screen.getByText("Current")).toBeTruthy()
  expect(screen.getByText("Past")).toBeTruthy()
  // Stranger not in local network does not show local-only relationship or dossier link.
  expect(screen.queryByText("Your relationship")).toBeNull()
  expect(screen.queryByRole("link", { name: /Open full People dossier/ })).toBeNull()
  // Teammate-only contact does NOT show own-network Skip/Delete controls.
  expect(screen.queryByText("In your network")).toBeNull()
  expect(screen.queryByRole("button", { name: "Delete" })).toBeNull()
})

it("keeps SetPeopleView cloud-only even if a payload includes local_context", async () => {
  const fetchMock = vi.fn((url: string) => {
    if (url === "/api/team/leaderboard") {
      return Promise.resolve(json({ sources: [], entries: [], summary: {}, generated_at: "" }))
    }
    if (url === "/api/companies/attribution") {
      return Promise.resolve(json({ attribution: {} }))
    }
    if (url.startsWith("/api/set-people/person")) {
      return Promise.resolve(
        json({
          id: "p-local-known",
          full_name: "Casey Example",
          headline: "VP Engineering at Example Robotics",
          hydrated_context: {
            name: "Casey Example",
            positions: [{ title: "VP Engineering", company_name: "Example Robotics", is_current: true }],
            education: [],
          },
          local_context: {
            parent_id: "li:99",
            relationship_kind: "close_friend",
            relationship_to_owner: "College roommate and startup advisor.",
            warmth: 3.6,
            tags: ["investor"],
            note: "Intro via robotics meetup",
            events: [{ date: "2026-10-05", summary: "Dinner in San Francisco discussing seed round." }],
            shared_context: ["State University: computer science classmates"],
            topics: ["seed investing", "robotics"],
            emails: ["casey@example.com"],
            phones: [],
          },
        }),
      )
    }
    return Promise.resolve(
      json({
        totalCount: 1,
        resultsReturned: 1,
        hasMore: false,
        leads: [
          {
            person_id: "p-local-known",
            name: "Casey Example",
            title: "VP Engineering at Example Robotics",
            company: "Example Robotics",
            location: "San Francisco, CA",
            linkedin_url: "https://www.linkedin.com/in/casey-example/",
            profile_picture_url: null,
            interaction_level: null,
            operators: [],
          },
        ],
      }),
    )
  })
  vi.stubGlobal("fetch", fetchMock)

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SetPeopleView setId="set-powerset" scopePicker={null} />
    </QueryClientProvider>,
  )

  fireEvent.click(await screen.findByRole("button", { name: "Casey Example" }))
  expect(await screen.findByText("Example Robotics")).toBeTruthy()
  expect(screen.queryByRole("tab", { name: /Relationship & timeline/ })).toBeNull()
  expect(screen.queryByText("Your relationship")).toBeNull()
  expect(screen.queryByText("College roommate and startup advisor.")).toBeNull()
  expect(screen.queryByRole("link", { name: /Open full People dossier/ })).toBeNull()
  // Teammate-only contact does NOT show own-network Skip/Delete controls.
  expect(screen.queryByText("In your network")).toBeNull()
  expect(screen.queryByRole("button", { name: "Delete" })).toBeNull()
})

it("shows Skip and Delete with confirmation in the Set People drawer only for own-network contacts", async () => {
  const suppressCalls: unknown[] = []
  const fetchMock = vi.fn((url: string, init?: RequestInit) => {
    if (url === "/api/team/leaderboard") {
      return Promise.resolve(json({ sources: [], entries: [], summary: {}, generated_at: "" }))
    }
    if (url === "/api/companies/attribution") {
      return Promise.resolve(json({ attribution: {} }))
    }
    if (url === "/api/people/suppress") {
      suppressCalls.push(JSON.parse(typeof init?.body === "string" ? init.body : "{}"))
      return Promise.resolve(
        json({ action: "delete", matched_parent_id: "li:42", suppressed: true, cloud_sync: "synced" }),
      )
    }
    if (url.startsWith("/api/set-people/person")) {
      return Promise.resolve(
        json({
          id: "p-own",
          full_name: "Ada Own",
          headline: "Founder",
          hydrated_context: { name: "Ada Own", positions: [], education: [] },
        }),
      )
    }
    return Promise.resolve(
      json({
        totalCount: 1,
        resultsReturned: 1,
        hasMore: false,
        leads: [
          {
            person_id: "p-own",
            name: "Ada Own",
            title: "Founder",
            company: "Acme",
            location: "San Francisco",
            linkedin_url: "https://www.linkedin.com/in/ada-own/",
            profile_picture_url: null,
            interaction_level: null,
            is_own_contact: true,
            operators: [],
          },
        ],
      }),
    )
  })
  vi.stubGlobal("fetch", fetchMock)

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SetPeopleView setId="set-powerset" scopePicker={null} />
    </QueryClientProvider>,
  )

  fireEvent.click(await screen.findByRole("button", { name: "Ada Own" }))
  expect(await screen.findByText("In your network")).toBeTruthy()
  expect(screen.getByRole("button", { name: "Skip" })).toBeTruthy()
  const detailCallsBeforeDelete = fetchMock.mock.calls.filter(([url]) =>
    url.startsWith("/api/set-people/person"),
  ).length
  fireEvent.click(screen.getByRole("button", { name: "Delete" }))
  expect(screen.getByText(/Delete Ada Own from your network and Powerset cloud/)).toBeTruthy()
  fireEvent.click(screen.getByRole("button", { name: "Confirm delete" }))

  await waitFor(() =>
    expect(screen.getByText("Deleted and scrubbed 1 person locally and from Powerset cloud.")).toBeTruthy(),
  )
  // Deleting closes the drawer without refetching the deleted person's detail endpoint (no 404).
  const detailCallsAfterDelete = fetchMock.mock.calls.filter(([url]) =>
    url.startsWith("/api/set-people/person"),
  ).length
  expect(detailCallsAfterDelete).toBe(detailCallsBeforeDelete)
  expect(suppressCalls).toEqual([
    {
      action: "delete",
      person_id: "p-own",
      public_identifier: "ada-own",
      name: "Ada Own",
      headline: "Founder",
      company: "Acme",
      location: "San Francisco",
      avatar_url: "",
    },
  ])
})

it("clears stale previous search results immediately when the query changes", async () => {
  const pending: { resolve: ((resp: Response) => void) | null } = { resolve: null }
  const fetchMock = vi.fn((url: string) => {
    if (url.startsWith("/api/companies/attribution")) {
      return Promise.resolve(json({ attribution: {} }))
    }
    if (url.includes("search=nonsense")) {
      return new Promise<Response>((resolve) => {
        pending.resolve = resolve
      })
    }
    return Promise.resolve(
      json({
        totalCount: 1,
        leads: [
          {
            person_id: "p-first",
            name: "First Match",
            title: "Engineer",
            company: "Acme",
            location: "San Francisco",
            linkedin_url: "https://www.linkedin.com/in/first-match/",
            profile_picture_url: null,
            interaction_level: null,
            operators: [],
          },
        ],
      }),
    )
  })
  vi.stubGlobal("fetch", fetchMock)

  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SetPeopleView setId="set-powerset" scopePicker={null} />
    </QueryClientProvider>,
  )

  expect(await screen.findByText("First Match")).toBeTruthy()

  fireEvent.change(screen.getByRole("searchbox", { name: "Search people in workspace" }), {
    target: { value: "nonsense" },
  })
  await waitFor(() => expect(screen.getByText("Loading people…")).toBeTruthy())
  expect(screen.queryByText("First Match")).toBeNull()

  pending.resolve?.(json({ totalCount: 0, leads: [] }))
  expect(await screen.findByText("No people matched “nonsense”.")).toBeTruthy()
})

it("renders Workspace People rows with focus-bar styling, no hover underline on names, and toggleable drawer state", async () => {
  const fetchMock = vi.fn((url: string) => {
    if (url === "/api/team/leaderboard") {
      return Promise.resolve(json({ sources: [], entries: [], summary: {}, generated_at: "" }))
    }
    if (url === "/api/companies/attribution") {
      return Promise.resolve(json({ attribution: {} }))
    }
    if (url.startsWith("/api/set-people/person")) {
      return Promise.resolve(
        json({
          id: "p-hover",
          full_name: "Jordan Bravo",
          headline: "Staff Engineer at Example Labs",
          hydrated_context: { name: "Jordan Bravo", positions: [], education: [] },
        }),
      )
    }
    return Promise.resolve(
      json({
        totalCount: 1,
        resultsReturned: 1,
        hasMore: false,
        leads: [
          {
            person_id: "p-hover",
            name: "Jordan Bravo",
            title: "Staff Engineer at Example Labs",
            company: "Example Labs",
            location: "San Francisco, CA",
            linkedin_url: "https://www.linkedin.com/in/jordan-bravo/",
            profile_picture_url: null,
            interaction_level: null,
            operators: [],
          },
        ],
      }),
    )
  })
  vi.stubGlobal("fetch", fetchMock)

  const { container } = render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <SetPeopleView setId="set-powerset" scopePicker={null} />
    </QueryClientProvider>,
  )

  const nameButton = await screen.findByRole("button", { name: "Jordan Bravo" })
  const classes = nameButton.className.split(/\s+/)
  expect(classes).not.toContain("hover:underline")
  expect(classes).not.toContain("underline")
  expect(classes).toContain("no-underline")
  expect(classes).toContain("font-semibold")
  expect(classes).toContain("set-people-name")

  const row = container.querySelector<HTMLElement>(".set-people-row")
  expect(row).toBeTruthy()
  expect(row?.classList.contains("focus-bar")).toBe(true)
  expect(row?.getAttribute("data-open")).toBeNull()

  fireEvent.click(nameButton)
  expect(row?.getAttribute("data-open")).toBe("true")
  // Clicking the already-open row toggles the drawer closed, matching PersonRow.
  fireEvent.click(nameButton)
  expect(row?.getAttribute("data-open")).toBeNull()
})

it("unifies People row hover, open, cursor, and indicator tokens across local and workspace tables", () => {
  const css = fs.readFileSync(path.resolve(import.meta.dirname, "styles/table.css"), "utf8")
  expect(css).not.toContain("rgba(255, 255, 255, 0.025)")
  expect(css).not.toContain("rgba(255, 255, 255, 0.03)")
  expect(css).toMatch(/\.row:hover,\s*\.set-people-row:hover[\s\S]*?background:\s*var\(--surface-2\)/)
  expect(css).toMatch(
    /\.row\[data-open="true"\],\s*\.set-people-row\[data-open="true"\][\s\S]*?background:\s*var\(--secondary\)/,
  )
  expect(css).toMatch(/\.row\[data-open="true"\]::before,\s*\.set-people-row\[data-open="true"\]::before/)
  expect(css).toMatch(/\.row\s*\{[^}]*cursor:\s*pointer;/)
  expect(css).toMatch(/\.set-people-row\s*\{[^}]*cursor:\s*pointer;/)
})
