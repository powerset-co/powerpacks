import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, beforeAll, expect, it, vi } from "vitest"

import { fetchSearchScope } from "@/lib/api/searches"
import { pick } from "@/testing/select"
import type { Company, CompanySearchResponse } from "@/types/companies"
import type { PersonAttribution } from "@/types/searches"
import { CompaniesPage } from "./CompaniesPage"

vi.mock("@/lib/api/searches", () => ({ fetchSearchScope: vi.fn() }))
// jsdom has no layout or ResizeObserver: the checkbox watches its size, and the tables'
// virtualizer reads the viewport's height to mount rows.
beforeAll(() => {
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", { configurable: true, get: () => 800 })
  if (!("ResizeObserver" in globalThis))
    Object.defineProperty(globalThis, "ResizeObserver", {
      value: class {
        observe = () => undefined
        unobserve = () => undefined
        disconnect = () => undefined
      },
    })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.resetAllMocks()
})

const STRIPE: Company = {
  id: "c-stripe",
  name: "Stripe",
  headcount: 8000,
  city: "San Francisco",
  state: "CA",
  country: "United States",
  logo_url: null,
  people_count: 2,
}

function json(payload: unknown): Response {
  return new Response(JSON.stringify(payload), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  })
}

/** The JSON a request carried. */
function sent(init: RequestInit | undefined): unknown {
  return typeof init?.body === "string" ? JSON.parse(init.body) : null
}

function list(companies: Company[]): CompanySearchResponse {
  return { companies, total: companies.length, limit: 100, offset: 0 }
}

const SCOPE = {
  sets: [{ set_id: "t-1", name: "Team", is_personal: false, owned: false, person_count: 40 }],
  local_db: "/idx/local-search.duckdb",
}

const PEOPLE = [
  {
    id: "p1",
    name: "Ada Lovelace",
    public_identifier: "ada",
    position_title: "Engineer",
    is_current: true,
    tenure_years: 3,
  },
  {
    id: "p2",
    name: "Alan Turing",
    public_identifier: null,
    position_title: "Researcher",
    is_current: false,
    tenure_years: 1,
  },
]

const ADA_ATTRIBUTION: PersonAttribution = {
  person_id: "p1",
  sources: [
    { channel: "gmail", total_interactions: 14, operator_count: 1 },
    { channel: "linkedin", total_interactions: 0, operator_count: 1 },
  ],
  operators: [
    {
      operator_id: "op-1",
      operator_name: "Jordan Bravo",
      channels: ["gmail", "linkedin"],
      gmail_interactions: 14,
      message_interactions: null,
      gmail_account_details: [],
      warmth: 3.2,
    },
  ],
  total_interactions: 14,
  warmth: 3.2,
}

/** The page over a mocked server: a list request answers Stripe, a company request its people. */
function setup(
  attributionResponse: () => Promise<Response> = () => Promise.resolve(json({ attribution: {} })),
) {
  vi.mocked(fetchSearchScope).mockResolvedValue(SCOPE)
  vi.stubGlobal("matchMedia", (media: string) => ({
    matches: true,
    media,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }))
  const fetch = vi.fn((url: string, init?: RequestInit) => {
    if (url === "/api/team/leaderboard") {
      return Promise.resolve(json({ sources: [], entries: [], summary: {}, generated_at: "" }))
    }
    if (url === "/api/companies/attribution") return attributionResponse()
    if (url.startsWith("/api/set-people/person")) {
      return Promise.resolve(
        json({
          id: "p1",
          full_name: "Ada Lovelace",
          headline: "Principal Engineer at Stripe",
          location_raw: "London, UK",
          hydrated_context: {
            name: "Ada Lovelace",
            headline: "Principal Engineer at Stripe",
            location: "London, UK",
            summary: "Writes analytical algorithms.",
            positions: [
              {
                title: "Principal Engineer",
                company_name: "Stripe",
                company_headcount: 8000,
                company_stage: "LATE_STAGE",
                is_current: true,
                start_date: "2023-01-01",
              },
              {
                title: "Founding Mathematician",
                company_name: "Analytical Engine Co",
                is_current: false,
                start_date: "2019-06-01",
                end_date: "2022-12-01",
              },
            ],
            education: [
              {
                school_name: "University of London",
                degree: "BS",
                field_of_study: "Mathematics",
                start_year: 2015,
                end_year: 2019,
              },
            ],
          },
          local_context: {
            parent_id: "li:ada-42",
            relationship_kind: "colleague",
            relationship_to_owner: "Worked together on the analytical engine compiler.",
            warmth: 3.2,
            tags: ["compiler", "advisor"],
            note: "Strong systems thinker",
            events: [
              { date: "2026-08-10", summary: "Reviewed compiler RFC over coffee." },
              { date: "2025-11-01", summary: "Met at systems workshop in London." },
            ],
            shared_context: ["Analytical Engine Co: co-authored design docs"],
            topics: ["compilers", "distributed systems"],
            emails: ["ada@example.com"],
            phones: [],
          },
        }),
      )
    }
    const raw = sent(init)
    const parsed = typeof raw === "object" && raw !== null ? raw : {}
    if ("include_people" in parsed && parsed.include_people === true) {
      const q =
        "people_query" in parsed && typeof parsed.people_query === "string"
          ? parsed.people_query.toLowerCase()
          : ""
      const matched = q
        ? PEOPLE.filter((p) => p.name.toLowerCase().includes(q) || p.position_title.toLowerCase().includes(q))
        : PEOPLE
      return Promise.resolve(
        json(
          list([
            {
              ...STRIPE,
              people_count: matched.length,
              people_offset: 0,
              people_has_more: false,
              people: matched,
            },
          ]),
        ),
      )
    }
    return Promise.resolve(json(list([STRIPE])))
  })
  vi.stubGlobal("fetch", fetch)
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <CompaniesPage />
    </QueryClientProvider>,
  )
  const requests = () => fetch.mock.calls.map(([, init]) => sent(init))
  const calls = () => fetch.mock.calls.map(([url, init]) => ({ url, body: sent(init) }))
  return { fetch, requests, calls }
}

const listRequest = (scope: string, name: string, sort = "people", dir = "desc") => ({
  scope,
  name,
  position_type: "all",
  sort,
  dir,
  limit: 100,
  offset: 0,
})

it("loads every company on open, on the local index", async () => {
  const { fetch, requests } = setup()
  const results = await screen.findByRole("region", { name: "Companies" })
  expect(within(results).getByText("San Francisco, CA, United States")).toBeTruthy()
  expect(screen.getByText("1 company")).toBeTruthy()
  expect(fetch.mock.calls[0]?.[0]).toBe("/api/companies/search")
  expect(requests()).toEqual([listRequest("local", "")])
  // No LinkedIn icons in the company list.
  expect(within(results).queryByRole("link")).toBeNull()
})

it("asks for the typed name once typing settles", async () => {
  const { requests } = setup()
  await screen.findByRole("region", { name: "Companies" })
  fireEvent.change(screen.getByRole("searchbox", { name: "Search companies" }), {
    target: { value: "strpie" },
  })
  expect(requests()).toEqual([listRequest("local", "")])
  await waitFor(() => expect(requests()).toContainEqual(listRequest("local", "strpie")))
})

it("a header click sorts the list by it, a second click flips it", async () => {
  const { requests } = setup()
  const results = await screen.findByRole("region", { name: "Companies" })
  const headcount = within(results).getByRole("columnheader", { name: "Headcount" })
  expect(within(results).getByRole("columnheader", { name: "People" }).getAttribute("aria-sort")).toBe(
    "descending",
  )
  fireEvent.click(within(headcount).getByRole("button"))
  await waitFor(() => expect(requests()).toContainEqual(listRequest("local", "", "headcount", "desc")))
  expect(headcount.getAttribute("aria-sort")).toBe("descending")
  fireEvent.click(within(headcount).getByRole("button"))
  await waitFor(() => expect(requests()).toContainEqual(listRequest("local", "", "headcount", "asc")))
  fireEvent.click(
    within(within(results).getByRole("columnheader", { name: "Company Name" })).getByRole("button"),
  )
  await waitFor(() => expect(requests()).toContainEqual(listRequest("local", "", "name", "asc")))
})

it("reloads the list for a new scope", async () => {
  const { requests } = setup()
  await screen.findByRole("region", { name: "Companies" })
  pick("Search in", /Team/)
  await waitFor(() => expect(requests()).toContainEqual(listRequest("t-1", "")))
})

it("opens a company's people with the scope its list was loaded from", async () => {
  const { calls } = setup()
  const results = await screen.findByRole("region", { name: "Companies" })
  fireEvent.click(within(results).getByRole("button", { name: "Stripe" }))
  const people = await screen.findByRole("region", { name: "People" })
  await within(people).findByText("Ada Lovelace")
  expect(
    calls()
      .filter(({ url }) => url === "/api/companies/search")
      .at(-1)?.body,
  ).toEqual({
    scope: "local",
    id: "c-stripe",
    name: "Stripe",
    include_people: true,
    include_descriptions: false,
    position_type: "all",
    people_limit: 50,
    people_offset: 0,
    people_sort: "current",
    people_dir: "desc",
    limit: 10,
  })
  // A LinkedIn icon for the person with a profile, none for the one without.
  expect(
    within(people)
      .getAllByRole("link")
      .map((link) => link.getAttribute("href")),
  ).toEqual(["https://www.linkedin.com/in/ada"])
  // The name box queries the server across all positions (current + past), not just page 1.
  fireEvent.change(within(people).getByLabelText("Search people by name"), { target: { value: "tur" } })
  await waitFor(() =>
    expect(
      calls()
        .filter(({ url }) => url === "/api/companies/search")
        .at(-1)?.body,
    ).toMatchObject({
      include_people: true,
      position_type: "all",
      people_query: "tur",
      people_offset: 0,
    }),
  )
  await waitFor(() => expect(within(people).queryByText("Ada Lovelace")).toBeNull())
  expect(within(people).getByText("Alan Turing")).toBeTruthy()
})

it("loads network attribution for the visible people in the Connected column", async () => {
  const { calls } = setup(() => Promise.resolve(json({ attribution: { p1: ADA_ATTRIBUTION } })))
  const results = await screen.findByRole("region", { name: "Companies" })
  fireEvent.click(within(results).getByRole("button", { name: "Stripe" }))
  const people = await screen.findByRole("region", { name: "People" })
  await within(people).findByText("Ada Lovelace")
  expect(within(people).getByRole("columnheader", { name: "Connected" })).toBeTruthy()
  expect(within(people).getByRole("columnheader", { name: "Warmth" })).toBeTruthy()

  await waitFor(() =>
    expect(calls()).toContainEqual({
      url: "/api/companies/attribution",
      body: { scope: "local", person_ids: ["p1", "p2"] },
    }),
  )

  const jordanBadge = await within(people).findByRole("button", {
    name: "Jordan Bravo connection sources for Ada Lovelace",
  })
  expect(jordanBadge).toBeTruthy()
  expect(within(people).getByText("JB")).toBeTruthy()
  expect(within(people).getByRole("button", { name: "Warmth breakdown for Ada Lovelace" })).toBeTruthy()
  expect(within(people).getByText("3.2")).toBeTruthy()

  // Alan Turing has no attribution entry and renders muted dashes in Connected and Warmth.
  const rows = within(people).getAllByRole("row")
  const alanRow = rows.find((row) => row.textContent.includes("Alan Turing"))
  expect(alanRow).toBeTruthy()
  const alanCells = within(alanRow ?? people).getAllByRole("cell")
  expect(alanCells[2]?.textContent).toBe("—")
  expect(alanCells[3]?.textContent).toBe("—")
})

it("keeps the people table readable with dashes when attribution fails", async () => {
  setup(() =>
    Promise.resolve(
      new Response(JSON.stringify({ error: "attribution unavailable" }), {
        status: 503,
        headers: { "Content-Type": "application/json" },
      }),
    ),
  )
  const results = await screen.findByRole("region", { name: "Companies" })
  fireEvent.click(within(results).getByRole("button", { name: "Stripe" }))
  const people = await screen.findByRole("region", { name: "People" })
  await within(people).findByText("Ada Lovelace")
  expect(within(people).getByText("Alan Turing")).toBeTruthy()

  await waitFor(() => {
    const rows = within(people).getAllByRole("row").slice(1)
    expect(rows.map((row) => within(row).getAllByRole("cell")[2]?.textContent)).toEqual(["—", "—"])
  })
})

it("opens the shared hydrated person drawer when clicking a person in local or cloud company view", async () => {
  const { fetch } = setup(() => Promise.resolve(json({ attribution: { p1: ADA_ATTRIBUTION } })))
  const results = await screen.findByRole("region", { name: "Companies" })
  fireEvent.click(within(results).getByRole("button", { name: "Stripe" }))
  const people = await screen.findByRole("region", { name: "People" })

  const adaButton = await within(people).findByRole("button", { name: "Ada Lovelace" })
  fireEvent.click(adaButton)

  const drawer = await screen.findByRole("complementary", { name: "Ada Lovelace" })
  expect(await within(drawer).findByText("Founding Mathematician")).toBeTruthy()
  expect(within(drawer).getByText("Analytical Engine Co")).toBeTruthy()
  expect(within(drawer).getByText(/8,000 people · Late Stage/)).toBeTruthy()
  expect(within(drawer).getByText("Writes analytical algorithms.")).toBeTruthy()
  expect(within(drawer).getByText("University of London")).toBeTruthy()
  expect(within(drawer).getByText("Jordan Bravo")).toBeTruthy()
  // Drawer shows a segmented tab bar to switch cleanly between Profile and Relationship & timeline.
  const relTab = within(drawer).getByRole("tab", { name: /Relationship & timeline/ })
  expect(relTab.getAttribute("aria-selected")).toBe("false")
  fireEvent.click(relTab)
  expect(relTab.getAttribute("aria-selected")).toBe("true")
  expect(within(drawer).getByText("Your relationship")).toBeTruthy()
  expect(within(drawer).getByText("Colleague")).toBeTruthy()
  expect(within(drawer).getByText("Worked together on the analytical engine compiler.")).toBeTruthy()
  expect(within(drawer).getByText("Reviewed compiler RFC over coffee.")).toBeTruthy()
  expect(within(drawer).getByText("Met at systems workshop in London.")).toBeTruthy()
  expect(within(drawer).getByText("Strong systems thinker")).toBeTruthy()
  const fullDossierLink = within(drawer).getByRole("link", { name: /Open full People dossier/ })
  expect(fullDossierLink.getAttribute("href")).toBe("/people?person=li%3Aada-42")
  // Tab back to Profile and confirm hydrated work history renders again.
  fireEvent.click(within(drawer).getByRole("tab", { name: "Profile" }))
  expect(within(drawer).getByText("Founding Mathematician")).toBeTruthy()
  expect(
    fetch.mock.calls.some(
      ([url]) =>
        typeof url === "string" &&
        url.includes("/api/set-people/person") &&
        url.includes("person_id=p1") &&
        url.includes("scope=local"),
    ),
  ).toBe(true)

  // Switch to the cloud set scope and verify clicking Ada opens the same drawer with cloud scope.
  fireEvent.click(within(drawer).getByRole("button", { name: "Close details" }))
  fireEvent.click(screen.getByRole("button", { name: "← Back to results" }))
  pick("Search in", /Team/)
  const cloudResults = await screen.findByRole("region", { name: "Companies" })
  fireEvent.click(within(cloudResults).getByRole("button", { name: "Stripe" }))
  const cloudPeople = await screen.findByRole("region", { name: "People" })
  fireEvent.click(await within(cloudPeople).findByRole("button", { name: "Ada Lovelace" }))

  const cloudDrawer = await screen.findByRole("complementary", { name: "Ada Lovelace" })
  expect(await within(cloudDrawer).findByText("Founding Mathematician")).toBeTruthy()
  // Cloud set scope shows experience only — never local relationship/timeline tabs or dossier link.
  expect(within(cloudDrawer).queryByRole("tab", { name: /Relationship & timeline/ })).toBeNull()
  expect(within(cloudDrawer).queryByText("Your relationship")).toBeNull()
  expect(within(cloudDrawer).queryByRole("link", { name: /Open full People dossier/ })).toBeNull()
  expect(
    fetch.mock.calls.some(
      ([url]) =>
        typeof url === "string" &&
        url.includes("/api/set-people/person") &&
        url.includes("person_id=p1") &&
        url.includes("scope=t-1"),
    ),
  ).toBe(true)
})
