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

  fireEvent.change(screen.getByRole("searchbox", { name: "Search people in set" }), {
    target: { value: "rag" },
  })
  await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url.includes("search=rag"))).toBe(true))

  fireEvent.click(screen.getByRole("button", { name: "Raghavendra Prabhu" }))
  expect(await screen.findByText("CTO / Head of Engineering")).toBeTruthy()
  expect(screen.getByText("Covariant")).toBeTruthy()
  expect(screen.getByText(/Series D/)).toBeTruthy()
  expect(screen.getByText("Dec 2020 – Jun 2023")).toBeTruthy()
  expect(screen.getByText("UIUC")).toBeTruthy()
  expect(screen.getByText("Current")).toBeTruthy()
  expect(screen.getByText("Past")).toBeTruthy()
})
