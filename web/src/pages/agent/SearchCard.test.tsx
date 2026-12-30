import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, beforeAll, expect, it, vi } from "vitest"

// The modal's scroll area watches element sizes; jsdom has no ResizeObserver.
beforeAll(() => {
  if (!("ResizeObserver" in globalThis))
    Object.defineProperty(globalThis, "ResizeObserver", {
      value: class {
        observe = () => undefined
        unobserve = () => undefined
        disconnect = () => undefined
      },
    })
})

import type { PreparedSearch } from "@/lib/agent/preparedSearch"
import { FIELDS, fieldKeys, filterTraits } from "@/lib/agent/searchFields"
import { isRecord } from "@/lib/utils"
import type { FilterValue } from "@/types/searches"

import { SearchCard } from "./SearchCard"

const store = vi.hoisted(() => ({
  send: vi.fn(),
  runCommand: vi.fn(() => Promise.resolve(true)),
  useAgent: () => ({ scope: null }),
}))
vi.mock("@/lib/agent/store", () => store)
vi.mock("@/lib/agent/useSearchScope", () => ({ useSearchScope: () => ({ data: undefined }) }))

afterEach(() => {
  cleanup()
  store.send.mockReset()
  store.runCommand.mockReset()
  store.runCommand.mockImplementation(() => Promise.resolve(true))
})

const SEARCH: PreparedSearch = {
  query: "VP of finance in New York",
  filters: [
    { key: "metro_areas", value: ["New York Metropolitan Area"] },
    { key: "seniority_bands", value: ["vice-president", "director"] },
    { key: "years_experience_min", value: 5 },
    { key: "bm25_queries", value: ["vp finance"] },
    { key: "role_ids", value: ["finance_lead"] },
  ],
  traits: [
    { value: "VP of Finance", temporal: "current", meaning: "role" },
    { value: "investment banking", temporal: "past", meaning: "experience" },
    // The filters as hard traits, as prepare writes them.
    {
      value: "Based in New York Metropolitan Area",
      temporal: "current",
      meaning: "location",
      hard: true,
      keys: ["metro_areas"],
    },
    {
      value: "Over 5 years of experience",
      temporal: "all",
      meaning: "experience",
      hard: true,
      keys: ["years_experience_min"],
    },
  ],
  notes: [],
  blockers: [],
  local: false,
  estimate: null,
  run: null,
  runDir: null,
  executeCommand: null,
}

/** The one message the card sent. */
function message(): string {
  const [first] = store.send.mock.calls[0] ?? []
  if (typeof first !== "string") throw new Error("nothing sent")
  return first
}

/** The message Execute sent, parsed: the JSON after "Modify, then execute:". */
function sent(): { query?: string; filters: Record<string, unknown>; traits?: unknown[] } {
  const text = message()
  expect(text.startsWith("Modify, then execute:\n")).toBe(true)
  const parsed: unknown = JSON.parse(text.slice("Modify, then execute:\n".length))
  if (!isRecord(parsed) || !isRecord(parsed.filters)) throw new Error("no filters in the message")
  return {
    query: typeof parsed.query === "string" ? parsed.query : undefined,
    filters: parsed.filters,
    traits: Array.isArray(parsed.traits) ? parsed.traits : undefined,
  }
}

function execute() {
  fireEvent.click(screen.getByRole("button", { name: "Run Search" }))
}

it("folds a card that no longer asks under its query, and opens to the traits and filters read-only", () => {
  render(<SearchCard search={SEARCH} actions={false} />)
  expect(screen.getByRole("heading", { name: "“VP of finance in New York”" })).toBeTruthy()
  expect(screen.getByText("+5 filters")).toBeTruthy()
  expect(screen.queryByText("Search Filters")).toBeNull()
  fireEvent.click(screen.getByRole("button", { name: "Show filters" }))
  expect(screen.getByText("VP of Finance").parentElement?.textContent).toContain("Current")
  // Every filter but Seniority and Role Keywords shows as a trait chip, not a row.
  expect(screen.getByText("Based in New York Metropolitan Area").parentElement?.textContent).toBe(
    "Based in New York Metropolitan AreaCurrent",
  )
  expect(screen.getByText("Over 5 years of experience")).toBeTruthy()
  expect(screen.queryByText("Metro Areas:")).toBeNull()
  expect(screen.queryByText("Experience:")).toBeNull()
  expect(screen.getByText("Vice-President")).toBeTruthy()
  expect(screen.getByText("VP Finance")).toBeTruthy()
  // The canonical role ids stay in the search but off the card, as on the cloud app.
  expect(screen.queryByText("Finance Lead")).toBeNull()
  expect(screen.getByText("5 filters applied")).toBeTruthy()
  expect(screen.queryByText("Companies:")).toBeNull()
  expect(screen.queryByRole("textbox")).toBeNull()
  // Only the fold toggle: nothing edits a card that no longer asks.
  expect(screen.getAllByRole("button")).toHaveLength(1)
})

it("shows the estimate the prepare counted", () => {
  render(<SearchCard search={{ ...SEARCH, estimate: 1531 }} actions={true} />)
  expect(screen.getByText("~1,500")).toBeTruthy()
  expect(screen.getByText("estimated results")).toBeTruthy()
})

it("sends execute when nothing changed, an edit put back included", () => {
  render(<SearchCard search={SEARCH} actions={true} />)
  const query = screen.getByRole("textbox", { name: "Query" })
  fireEvent.change(query, { target: { value: "CFOs in New York" } })
  expect(screen.getByRole("button", { name: "Reset" })).toBeTruthy()
  fireEvent.change(query, { target: { value: "VP of finance in New York" } })
  expect(screen.queryByRole("button", { name: "Reset" })).toBeNull()
  execute()
  expect(store.send).toHaveBeenCalledWith("execute")
})

it("sends a changed query and the traits as a new search, without the filters edited beside them", () => {
  render(<SearchCard search={SEARCH} actions={true} />)
  fireEvent.change(screen.getByRole("textbox", { name: "Query" }), {
    target: { value: "Finance leaders in NYC" },
  })
  fireEvent.click(screen.getByRole("button", { name: "Remove director" }))
  fireEvent.click(screen.getByRole("button", { name: "Edit Seniority" }))
  fireEvent.click(screen.getByRole("checkbox", { name: "C-Suite" }))
  fireEvent.click(screen.getByRole("button", { name: "Remove Over 5 years of experience" }))
  fireEvent.click(screen.getByRole("button", { name: "Add Keywords" }))
  const keyword = screen.getByRole("textbox", { name: "Add Keywords" })
  fireEvent.change(keyword, { target: { value: "head of finance" } })
  fireEvent.keyDown(keyword, { key: "Enter" })
  fireEvent.click(screen.getByRole("button", { name: "investment banking: past" }))
  fireEvent.click(screen.getByRole("button", { name: "Add trait" }))
  const trait = screen.getByRole("textbox", { name: "Add trait" })
  fireEvent.change(trait, { target: { value: "CFO" } })
  execute()
  // The filter edits stay out: the next prepare derives its own filters for the new query.
  expect(sent()).toEqual({
    query: "Finance leaders in NYC",
    filters: {},
    traits: [
      { value: "VP of Finance", temporal: "current", meaning: "role" },
      { value: "investment banking", temporal: "all", meaning: "experience" },
      { value: "CFO", temporal: "current", meaning: "role" },
    ],
  })
})

it("sends a removed filter as null and an emptied list as null", () => {
  render(<SearchCard search={SEARCH} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "Remove Based in New York Metropolitan Area" }))
  fireEvent.click(screen.getByRole("button", { name: "Remove Over 5 years of experience" }))
  expect(screen.queryByText("Over 5 years of experience")).toBeNull()
  execute()
  // The traits did not change, so none are sent: to the agent, traits sent mean a new search.
  expect(sent()).toEqual({ filters: { metro_areas: null, years_experience_min: null } })
})

it("adds a filter the search did not come with through the Edit Filters modal", () => {
  render(<SearchCard search={SEARCH} actions={true} />)
  expect(screen.queryByText("Companies:")).toBeNull()
  fireEvent.click(screen.getByRole("button", { name: "Edit Filters" }))
  const dialog = screen.getByRole("dialog", { name: "Edit Filters" })
  // The modal opens on the prepared search: the seniority picker already lists its two bands.
  expect(within(dialog).getByText("Vice President, Director")).toBeTruthy()
  fireEvent.click(within(dialog).getByRole("button", { name: /^Company/ }))
  const company = within(dialog).getByPlaceholderText("e.g., Google")
  fireEvent.change(company, { target: { value: "Stripe" } })
  fireEvent.keyDown(company, { key: "Enter" })
  fireEvent.click(within(dialog).getByRole("button", { name: "Apply Filters" }))
  // Applied: the company shows as a hard trait beside the prepared ones.
  expect(screen.getByText("Companies: Stripe")).toBeTruthy()
  execute()
  expect(sent().filters).toEqual({ company_names: ["Stripe"] })
})

it("clears both ends of a range from the modal, and keeps a typed location under the kind picked", () => {
  const search: PreparedSearch = {
    ...SEARCH,
    filters: [...SEARCH.filters, { key: "headcount_min", value: 50 }, { key: "headcount_max", value: 500 }],
  }
  render(<SearchCard search={search} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "Edit Filters" }))
  const dialog = screen.getByRole("dialog", { name: "Edit Filters" })
  fireEvent.click(within(dialog).getByRole("button", { name: /^Company/ }))
  // Headcount's clear fires two updates in one click; both must land.
  const headcount = within(dialog).getByText("Headcount").parentElement
  if (!headcount) throw new Error("no headcount row")
  fireEvent.click(within(headcount).getByRole("button", { name: "clear" }))
  fireEvent.click(within(dialog).getByRole("button", { name: /^Location/ }))
  const place = within(dialog).getByPlaceholderText("e.g., San Francisco, California")
  fireEvent.change(place, { target: { value: "Brooklyn" } })
  fireEvent.keyDown(place, { key: "Enter" })
  fireEvent.click(within(dialog).getByRole("button", { name: "Apply Filters" }))
  execute()
  const { filters } = sent()
  expect(filters.headcount_min).toBeNull()
  expect(filters.headcount_max).toBeNull()
  // The default kind is metro area, so the typed name joins the prepared one.
  expect(filters.metro_areas).toEqual(["New York Metropolitan Area", "Brooklyn"])
})

it("drops the modal's edits on Cancel", () => {
  render(<SearchCard search={SEARCH} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "Edit Filters" }))
  const dialog = screen.getByRole("dialog", { name: "Edit Filters" })
  fireEvent.click(within(dialog).getByRole("button", { name: /^Company/ }))
  const company = within(dialog).getByPlaceholderText("e.g., Google")
  fireEvent.change(company, { target: { value: "Stripe" } })
  fireEvent.keyDown(company, { key: "Enter" })
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }))
  expect(screen.queryByText("Companies:")).toBeNull()
  execute()
  expect(store.send).toHaveBeenCalledWith("execute")
})

it("sends no traits for a search that came with none and still has none", () => {
  render(<SearchCard search={{ ...SEARCH, traits: [] }} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "Remove director" }))
  execute()
  expect(sent()).toEqual({ filters: { seniority_bands: ["vice-president"] } })
})

it("cycles the temporal from the trait chip and edits its value behind the pencil", () => {
  render(<SearchCard search={SEARCH} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "VP of Finance: current" }))
  expect(screen.getByRole("button", { name: "VP of Finance: past" })).toBeTruthy()
  fireEvent.click(screen.getByRole("button", { name: "Edit VP of Finance" }))
  fireEvent.change(screen.getByRole("textbox", { name: "Trait 1" }), { target: { value: "CFO" } })
  fireEvent.click(screen.getByRole("button", { name: "Done editing" }))
  expect(screen.getByRole("button", { name: "CFO: past" })).toBeTruthy()
})

it("sends a temporal change with the filter edits beside it: an in-place edit, not a new search", () => {
  render(<SearchCard search={SEARCH} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "Remove director" }))
  fireEvent.click(screen.getByRole("button", { name: "VP of Finance: current" }))
  execute()
  expect(sent()).toEqual({
    filters: { seniority_bands: ["vice-president"] },
    traits: [
      { value: "VP of Finance", temporal: "past", meaning: "role" },
      { value: "investment banking", temporal: "past", meaning: "experience" },
    ],
  })
})

it("shows money in millions", () => {
  const search: PreparedSearch = {
    ...SEARCH,
    filters: [...SEARCH.filters, { key: "funding_amount_min", value: 2_500_000 }],
  }
  render(<SearchCard search={search} actions={true} />)
  // A filter without a hard trait (one Edit Filters added) reads from its value.
  expect(screen.getByText("Funding ($M): 2.5 – any")).toBeTruthy()
})

it("drops a hard trait removed before Execute once the card is read-only, and offers no investors or set interactions locally", () => {
  const { rerender } = render(<SearchCard search={{ ...SEARCH, local: true }} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "Remove Over 5 years of experience" }))
  fireEvent.click(screen.getByRole("button", { name: "Edit Filters" }))
  const dialog = screen.getByRole("dialog", { name: "Edit Filters" })
  fireEvent.click(within(dialog).getByRole("button", { name: /^Interactions/ }))
  expect(within(dialog).getByText("Individual (You)")).toBeTruthy()
  expect(within(dialog).queryByText("Collective (Workspace)")).toBeNull()
  fireEvent.click(within(dialog).getByRole("button", { name: /^Company/ }))
  expect(within(dialog).queryByText("Investors")).toBeNull()
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }))
  execute()
  expect(sent().filters).toEqual({ years_experience_min: null })
  rerender(<SearchCard search={{ ...SEARCH, local: true }} actions={false} />)
  expect(screen.queryByText("Over 5 years of experience")).toBeNull()
})

it("sends an empty traits list when every trait is removed", () => {
  render(<SearchCard search={SEARCH} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "Remove VP of Finance" }))
  fireEvent.click(screen.getByRole("button", { name: "Remove investment banking" }))
  execute()
  expect(sent().traits).toEqual([])
})

it("keeps showing what it sent once the card no longer asks", () => {
  const { rerender } = render(<SearchCard search={SEARCH} actions={true} />)
  fireEvent.change(screen.getByRole("textbox", { name: "Query" }), { target: { value: "CFOs in NYC" } })
  fireEvent.click(screen.getByRole("button", { name: "Remove director" }))
  fireEvent.click(screen.getByRole("button", { name: "Add trait" }))
  fireEvent.change(screen.getByRole("textbox", { name: "Add trait" }), { target: { value: "CFO" } })
  execute()
  rerender(<SearchCard search={SEARCH} actions={false} />)
  expect(screen.getByRole("heading", { name: "“CFOs in NYC”" })).toBeTruthy()
  expect(screen.queryByText("Director")).toBeNull()
  expect(screen.getByText("CFO").parentElement?.textContent).toContain("Current")
  expect(screen.getAllByRole("button")).toHaveLength(1)
})

it("keeps the role ids it does not show", () => {
  render(<SearchCard search={SEARCH} actions={true} />)
  expect(screen.queryByText("Roles:")).toBeNull()
  expect(screen.queryByRole("button", { name: "Add Role ids" })).toBeNull()
  fireEvent.click(screen.getByRole("button", { name: "Remove director" }))
  execute()
  // An edit beside them leaves the ids as prepared, so they are not sent as changed.
  expect(sent().filters).toEqual({ seniority_bands: ["vice-president"] })
})

it("shows a filter the table doesn't name as a hard trait read from its value", () => {
  const search: PreparedSearch = {
    ...SEARCH,
    filters: [
      ...SEARCH.filters,
      { key: "custom_score_min", value: 3 },
      { key: "remote_ok", value: true },
      { key: "team_note", value: "platform" },
    ],
  }
  render(<SearchCard search={search} actions={true} />)
  expect(screen.getByText("Custom Score Min: 3")).toBeTruthy()
  expect(screen.getByText("Remote Ok: yes")).toBeTruthy()
  fireEvent.click(screen.getByRole("button", { name: "Remove Team Note: platform" }))
  execute()
  // Removing one sends only it; the others are untouched.
  expect(sent().filters).toEqual({ team_note: null })
})

it("omits technology and customers from the field list, including saved filters", () => {
  const values = new Map([
    ["technology_types", ["developer_tools"]],
    ["customer_types", ["Business (B2B)"]],
  ])
  expect(FIELDS.flatMap(fieldKeys)).not.toContain("technology_types")
  expect(FIELDS.flatMap(fieldKeys)).not.toContain("customer_types")
  expect(filterTraits([], values, values)).toEqual([])
})

it("omits current-only rows from the field list and hides old payload keys", () => {
  expect(FIELDS.flatMap(fieldKeys)).not.toContain("is_current_role")
  expect(FIELDS.flatMap(fieldKeys)).not.toContain("is_current_company")
  const filters = [
    ...SEARCH.filters,
    { key: "is_current_role", value: true },
    { key: "is_current_company", value: false },
  ]
  const current = new Map<string, boolean>([
    ["is_current_role", true],
    ["is_current_company", false],
  ])
  expect(filterTraits([], current, current)).toEqual([])
  render(<SearchCard search={{ ...SEARCH, filters }} actions={true} />)
  expect(screen.queryByText(/Current role only|Current company only/i)).toBeNull()
  expect(screen.queryByText(/Is Current Role|Is Current Company/i)).toBeNull()
})

it("hides what the cloud app's preview hides, and keeps sending it", () => {
  const search: PreparedSearch = {
    ...SEARCH,
    traits: [],
    filters: [
      ...SEARCH.filters,
      { key: "is_current_role", value: true },
      { key: "tech_skills", value: ["python"] },
      { key: "customer_types", value: ["b2b"] },
      { key: "technology_types", value: ["robotics"] },
      { key: "graduation_year_min", value: 2010 },
    ],
  }
  render(<SearchCard search={search} actions={true} />)
  expect(screen.queryByRole("checkbox", { name: "Current role only" })).toBeNull()
  expect(screen.queryByText("Python")).toBeNull()
  expect(screen.queryByText("B2b")).toBeNull()
  expect(screen.queryByText("Robotics")).toBeNull()
  expect(screen.queryByText("Graduation Year:")).toBeNull()
  execute()
  expect(store.send).toHaveBeenCalledWith("execute")
})

it("resets every edit to the prepared search", () => {
  render(<SearchCard search={SEARCH} actions={true} />)
  fireEvent.change(screen.getByRole("textbox", { name: "Query" }), { target: { value: "CFOs" } })
  fireEvent.click(screen.getByRole("button", { name: "Remove director" }))
  fireEvent.click(screen.getByRole("button", { name: "Remove VP of Finance" }))
  fireEvent.click(screen.getByRole("button", { name: "Reset" }))
  expect(screen.getByRole<HTMLInputElement>("textbox", { name: "Query" }).value).toBe(
    "VP of finance in New York",
  )
  expect(screen.getByText("Director")).toBeTruthy()
  expect(screen.getByRole("button", { name: "VP of Finance: current" })).toBeTruthy()
  execute()
  expect(store.send).toHaveBeenCalledWith("execute")
})

it("sends a blocked card's changes without running it", () => {
  render(<SearchCard search={{ ...SEARCH, blockers: ["bm25_queries is empty"] }} actions={true} />)
  expect(screen.queryByRole("button", { name: "Run Search" })).toBeNull()
  const changes = screen.getByRole<HTMLButtonElement>("button", { name: "Send changes" })
  expect(changes.disabled).toBe(true)
  fireEvent.click(screen.getByRole("button", { name: "Remove director" }))
  fireEvent.click(changes)
  expect(message().startsWith("Modify:\n")).toBe(true)
  expect(message()).not.toContain("then execute")
})

it("saves the edits beside a chat prepare and says only that in the chat", async () => {
  const calls: { url: string; body: unknown }[] = []
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: { body: string }) => {
      calls.push({ url, body: JSON.parse(init.body) })
      return Promise.resolve(new Response("{}"))
    }),
  )
  render(<SearchCard search={{ ...SEARCH, run: "ab12-vp-finance" }} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "Remove director" }))
  execute()
  await waitFor(() => expect(store.send).toHaveBeenCalledWith("Run the search with my edits"))
  expect(calls).toEqual([
    {
      url: "/searches/api/card-edits",
      body: { run: "ab12-vp-finance", edits: { filters: { seniority_bands: ["vice-president"] } } },
    },
  ])
  vi.unstubAllGlobals()
})

it("puts the edits in the message when the save fails", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(new Response("{}", { status: 400 }))),
  )
  render(<SearchCard search={{ ...SEARCH, run: "ab12-vp-finance" }} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "Remove director" }))
  execute()
  await waitFor(() => expect(store.send).toHaveBeenCalled())
  expect(sent().filters).toEqual({ seniority_bands: ["vice-president"] })
  vi.unstubAllGlobals()
})

const RUN =
  "uv run --env-file .env --project . python packs/search/primitives/search_network_pipeline/search_network_pipeline.py run --ledger x"
const DIRECT = {
  ...SEARCH,
  run: "ab12-vp-finance",
  runDir: "/Users/casey/powerpacks/.powerpacks/search/ab12-vp-finance",
  executeCommand: RUN,
}

it("runs the prepared search on the chat itself, with no message to the agent", () => {
  render(<SearchCard search={DIRECT} actions={true} />)
  execute()
  expect(store.runCommand).toHaveBeenCalledWith(RUN)
  expect(store.send).not.toHaveBeenCalled()
})

it("runs filter edits directly with the saved edits file", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(new Response("{}"))),
  )
  render(<SearchCard search={DIRECT} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "Remove director" }))
  execute()
  await waitFor(() =>
    expect(store.runCommand).toHaveBeenCalledWith(
      `${RUN} --edits-json '/Users/casey/powerpacks/.powerpacks/search/ab12-vp-finance/card-edits.json'`,
    ),
  )
  expect(store.send).not.toHaveBeenCalled()
  vi.unstubAllGlobals()
})

it("asks the agent when the app refuses the run", async () => {
  store.runCommand.mockImplementation(() => Promise.resolve(false))
  render(<SearchCard search={DIRECT} actions={true} />)
  execute()
  await waitFor(() => expect(store.send).toHaveBeenCalledWith("execute"))
})

it("leaves a changed query to the agent, which prepares it again", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve(new Response("{}"))),
  )
  render(<SearchCard search={DIRECT} actions={true} />)
  fireEvent.change(screen.getByRole("textbox", { name: "Query" }), { target: { value: "CFOs" } })
  execute()
  await waitFor(() => expect(store.send).toHaveBeenCalledWith("Run the search with my edits"))
  expect(store.runCommand).not.toHaveBeenCalled()
  vi.unstubAllGlobals()
})

it("asks for a role keyword before running a search whose keywords were all removed", () => {
  render(<SearchCard search={DIRECT} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "Remove vp finance" }))
  expect(screen.getByRole("alert").textContent).toBe("Add a role keyword to run this search.")
  const run = screen.getByRole<HTMLButtonElement>("button", { name: "Run Search" })
  expect(run.disabled).toBe(true)
  execute()
  expect(store.runCommand).not.toHaveBeenCalled()
  expect(store.send).not.toHaveBeenCalled()
  // A keyword typed but not yet entered counts, as Run Search would send it.
  fireEvent.click(screen.getByRole("button", { name: "Add Keywords" }))
  fireEvent.change(screen.getByRole("textbox", { name: "Add Keywords" }), {
    target: { value: "finance director" },
  })
  expect(screen.queryByRole("alert")).toBeNull()
  expect(run.disabled).toBe(false)
})

it("asks for a filter before running a search whose filters were all removed", () => {
  const search: PreparedSearch = {
    ...SEARCH,
    filters: [{ key: "metro_areas", value: ["New York Metropolitan Area"] }],
  }
  render(<SearchCard search={search} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "Remove Based in New York Metropolitan Area" }))
  expect(screen.getByRole("alert").textContent).toBe("Add a filter to run this search.")
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Run Search" }).disabled).toBe(true)
})

it("runs a changed query with its keywords removed, since it is prepared again", () => {
  render(<SearchCard search={SEARCH} actions={true} />)
  fireEvent.click(screen.getByRole("button", { name: "Remove vp finance" }))
  fireEvent.change(screen.getByRole("textbox", { name: "Query" }), { target: { value: "CFOs in New York" } })
  expect(screen.queryByRole("alert")).toBeNull()
  expect(screen.getByRole<HTMLButtonElement>("button", { name: "Run Search" }).disabled).toBe(false)
})

it("runs a search prepared without role keywords", () => {
  const search: PreparedSearch = {
    ...SEARCH,
    filters: SEARCH.filters.filter((filter) => filter.key !== "bm25_queries"),
  }
  render(<SearchCard search={search} actions={true} />)
  expect(screen.queryByRole("alert")).toBeNull()
  execute()
  expect(store.send).toHaveBeenCalledWith("execute")
})

it("deduplicates an exact-matching soft trait on display and hides soft_union sectors", () => {
  const search: PreparedSearch = {
    ...SEARCH,
    filters: [
      ...SEARCH.filters,
      { key: "company_names", value: ["Stripe"] },
      { key: "sector_types", value: ["manufacturing_tech"] },
      { key: "company_sector_strategy", value: "soft_union" },
    ],
    traits: [
      { value: "Software engineer", temporal: "current", meaning: "role" },
      { value: "Works at Stripe", temporal: "current", meaning: "company" },
      {
        value: "Works at Stripe",
        temporal: "current",
        meaning: "company",
        hard: true,
        keys: ["company_names"],
      },
    ],
  }
  render(<SearchCard search={search} actions={true} />)
  // "Works at Stripe" renders once (as the removable hard trait), never twice.
  expect(screen.getAllByText("Works at Stripe")).toHaveLength(1)
  // soft_union sector_types and company_sector_strategy never show as hard traits.
  expect(screen.queryByText(/manufacturing_tech/i)).toBeNull()
  expect(screen.queryByText(/soft_union/i)).toBeNull()
  // Removing the hard trait also drops the mirrored soft trait so scoring stays in sync.
  fireEvent.click(screen.getByRole("button", { name: "Remove Works at Stripe" }))
  execute()
  expect(sent().traits).toEqual([{ value: "Software engineer", temporal: "current", meaning: "role" }])
})

it("deduplicates near-duplicate age and single-school pills without collapsing multi-company or bundled traits", () => {
  const search: PreparedSearch = {
    ...SEARCH,
    filters: [
      ...SEARCH.filters,
      { key: "age_max", value: 29 },
      { key: "education_names", value: ["Stanford University (Stanford)"] },
      { key: "company_names", value: ["Google", "Stripe"] },
    ],
    traits: [
      { value: "Under 30 years old", temporal: "current", meaning: "general" },
      { value: "Attended Stanford", temporal: "all", meaning: "education" },
      { value: "Founder of a fintech company", temporal: "current", meaning: "role" },
      { value: "Has worked at Google", temporal: "all", meaning: "company" },
      { value: "Has worked at Stripe", temporal: "all", meaning: "company" },
      { value: "Age 29 or under", temporal: "all", meaning: "general", hard: true, keys: ["age_max"] },
      {
        value: "Went to Stanford University (Stanford)",
        temporal: "all",
        meaning: "education",
        hard: true,
        keys: ["education_names"],
      },
      {
        value: "Has worked at Google or Stripe",
        temporal: "all",
        meaning: "company",
        hard: true,
        keys: ["company_names"],
      },
    ],
  }
  render(<SearchCard search={search} actions={true} />)
  // Mirrored soft age and single-school pills collapse onto their hard pill.
  expect(screen.queryByText("Under 30 years old")).toBeNull()
  expect(screen.getByText("Age 29 or under")).toBeTruthy()
  expect(screen.queryByText("Attended Stanford")).toBeNull()
  expect(screen.getByText("Went to Stanford University (Stanford)")).toBeTruthy()
  // Bundled and multi-company soft traits stay visible.
  expect(screen.getByText("Founder of a fintech company")).toBeTruthy()
  expect(screen.getByText("Has worked at Google")).toBeTruthy()
  expect(screen.getByText("Has worked at Stripe")).toBeTruthy()
  expect(screen.getByText("Has worked at Google or Stripe")).toBeTruthy()
})

it("hydrates persisted card-edits.json when reopening a completed card", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string) => {
      if (url === "/searches/api/card-edits?run_id=ab12-vp-finance") {
        return Promise.resolve(
          new Response(JSON.stringify({ edits: { filters: { metro_areas: null } } }), { status: 200 }),
        )
      }
      return Promise.resolve(new Response("{}", { status: 404 }))
    }),
  )
  render(<SearchCard search={{ ...SEARCH, run: "ab12-vp-finance" }} actions={false} />)
  fireEvent.click(screen.getByRole("button", { name: "Show filters" }))
  await waitFor(() => expect(screen.queryByText("Based in New York Metropolitan Area")).toBeNull())
  expect(screen.getByText("4 filters applied")).toBeTruthy()
  // Stale pre-edit estimate is hidden once saved filter edits are hydrated.
  expect(screen.queryByText("~1,000")).toBeNull()
  vi.unstubAllGlobals()
})

it("preserves and derives hard-trait temporals matching backend location and company rules", () => {
  const prepared = new Map<string, FilterValue | null>([
    ["metro_areas", ["Los Angeles"]],
    ["cities", ["San Francisco"]],
    ["company_names", ["Stripe"]],
    ["is_current_company", false],
    ["education_names", ["Stanford"]],
  ])
  const edited = new Map<string, FilterValue | null>([
    ["metro_areas", ["Los Angeles", "San Diego"]],
    ["cities", ["San Francisco"]],
    ["company_names", ["Stripe"]],
    ["funding_stage_min", "series_a"],
    ["is_current_company", false],
    ["education_names", ["Stanford"]],
  ])
  const traits = [
    { value: "Based in Los Angeles", temporal: "current", hard: true, keys: ["metro_areas"] },
    { value: "Based in San Francisco", hard: true, keys: ["cities"] },
    { value: "Worked at Stripe", hard: true, keys: ["company_names"] },
    { value: "Went to Stanford", hard: true, keys: ["education_names"] },
  ]
  expect(filterTraits(traits, edited, prepared)).toEqual([
    {
      value: "Location: Los Angeles, San Diego, San Francisco",
      keys: ["metro_areas", "cities", "states", "countries", "macro_regions"],
      temporal: "current",
    },
    { value: "Based in San Francisco", keys: ["cities"], temporal: "current" },
    { value: "Worked at Stripe", keys: ["company_names"], temporal: "past" },
    { value: "Went to Stanford", keys: ["education_names"], temporal: "all" },
    { value: "Stage: series_a – any", keys: ["funding_stage_min", "funding_stage_max"], temporal: "past" },
  ])
  const currentCompany = new Map<string, FilterValue | null>([
    ["company_names", ["OpenAI"]],
    ["is_current_company", true],
  ])
  expect(filterTraits([], currentCompany, currentCompany)).toEqual([
    { value: "Companies: OpenAI", keys: ["company_names"], temporal: "current" },
  ])
})

it("renders current, past, and all temporal styling and labels on hard-trait chips", () => {
  const search: PreparedSearch = {
    ...SEARCH,
    filters: [
      ...SEARCH.filters,
      { key: "company_names", value: ["Stripe"] },
      { key: "is_current_company", value: false },
    ],
    traits: [
      ...SEARCH.traits,
      {
        value: "Worked at Stripe",
        temporal: "past",
        meaning: "company",
        hard: true,
        keys: ["company_names"],
      },
    ],
  }
  render(<SearchCard search={search} actions={true} />)
  const location = screen.getByRole("button", { name: "Based in New York Metropolitan Area: current" })
  expect(location.textContent).toBe("Based in New York Metropolitan AreaCurrent")
  expect(location.parentElement?.className).toContain("text-info")
  const company = screen.getByRole("button", { name: "Worked at Stripe: past" })
  expect(company.textContent).toBe("Worked at StripePast")
  expect(company.parentElement?.className).toContain("text-warn")
  const experience = screen.getByRole("button", { name: "Over 5 years of experience: all" })
  expect(experience.textContent).toBe("Over 5 years of experienceAll")
  expect(experience.parentElement?.className).toContain("bg-secondary")
})

it("opens Edit Filters to a hard chip's section on click or pencil edit, and resets on Edit Filters", () => {
  const search: PreparedSearch = {
    ...SEARCH,
    filters: [
      { key: "metro_areas", value: ["Los Angeles"] },
      { key: "company_names", value: ["Stripe"] },
      { key: "education_names", value: ["Stanford"] },
      { key: "x_followers_min", value: 1000 },
      { key: "operator_interaction_min", value: 2 },
      { key: "bm25_queries", value: ["vp finance"] },
    ],
    traits: [
      { value: "Based in Los Angeles", temporal: "current", hard: true, keys: ["metro_areas"] },
      { value: "Has worked at Stripe", temporal: "all", hard: true, keys: ["company_names"] },
      { value: "Went to Stanford", temporal: "all", hard: true, keys: ["education_names"] },
      { value: "More than 1k X followers", temporal: "all", hard: true, keys: ["x_followers_min"] },
      {
        value: "At least 2 interactions with you",
        temporal: "all",
        hard: true,
        keys: ["operator_interaction_min"],
      },
    ],
  }
  render(<SearchCard search={search} actions={true} />)
  // Clicking the location hard chip jumps straight to Location and preserves Current after applying edits.
  fireEvent.click(screen.getByRole("button", { name: "Based in Los Angeles: current" }))
  let dialog = screen.getByRole("dialog", { name: "Edit Filters" })
  expect(within(dialog).getByText("Person Locations")).toBeTruthy()
  const place = within(dialog).getByPlaceholderText("e.g., San Francisco, California")
  fireEvent.change(place, { target: { value: "San Francisco" } })
  fireEvent.keyDown(place, { key: "Enter" })
  fireEvent.click(within(dialog).getByRole("button", { name: "Apply Filters" }))
  expect(screen.getByRole("button", { name: "Location: Los Angeles, San Francisco: current" })).toBeTruthy()

  // Pencil buttons jump directly to Company, Education, Social, and Interactions sections.
  fireEvent.click(screen.getByRole("button", { name: "Edit Has worked at Stripe" }))
  dialog = screen.getByRole("dialog", { name: "Edit Filters" })
  expect(within(dialog).getByPlaceholderText("e.g., Google")).toBeTruthy()
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }))

  fireEvent.click(screen.getByRole("button", { name: "Edit Went to Stanford" }))
  dialog = screen.getByRole("dialog", { name: "Edit Filters" })
  expect(within(dialog).getByPlaceholderText("e.g., Stanford University")).toBeTruthy()
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }))

  fireEvent.click(screen.getByRole("button", { name: "Edit More than 1k X followers" }))
  dialog = screen.getByRole("dialog", { name: "Edit Filters" })
  expect(within(dialog).getByText("X / Twitter Followers")).toBeTruthy()
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }))

  fireEvent.click(screen.getByRole("button", { name: "Edit At least 2 interactions with you" }))
  dialog = screen.getByRole("dialog", { name: "Edit Filters" })
  expect(within(dialog).getByText("Individual (You)")).toBeTruthy()
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }))

  // Top-level Edit Filters resets back to Experience ("roles").
  fireEvent.click(screen.getByRole("button", { name: "Edit Filters" }))
  dialog = screen.getByRole("dialog", { name: "Edit Filters" })
  expect(within(dialog).getByText("Role Query")).toBeTruthy()
  fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }))

  // Remove × still removes the filter without opening the modal.
  fireEvent.click(screen.getByRole("button", { name: "Remove Went to Stanford" }))
  expect(screen.queryByRole("dialog")).toBeNull()
  expect(screen.queryByText("Went to Stanford")).toBeNull()
})

it("renders Select seniority when seniority_bands is omitted and sends selected bands", () => {
  const search: PreparedSearch = {
    ...SEARCH,
    filters: SEARCH.filters.filter((filter) => filter.key !== "seniority_bands"),
  }
  render(<SearchCard search={search} actions={true} />)
  const trigger = screen.getByRole("button", { name: "Select seniority" })
  expect(trigger.textContent).toBe("Select seniority")
  expect(screen.queryByRole("button", { name: "Edit Seniority" })).toBeNull()

  fireEvent.click(trigger)
  fireEvent.click(screen.getByRole("checkbox", { name: "Director" }))
  expect(screen.queryByRole("button", { name: "Select seniority" })).toBeNull()
  expect(screen.getByRole("button", { name: "Edit Seniority" }).textContent).toBe("Edit")

  fireEvent.click(screen.getByRole("checkbox", { name: "Vice President" }))
  execute()
  expect(sent()).toEqual({ filters: { seniority_bands: ["vice-president", "director"] } })
})

it("switches back to Select seniority when all seniority bands are removed", () => {
  render(<SearchCard search={SEARCH} actions={true} />)
  expect(screen.getByRole("button", { name: "Edit Seniority" }).textContent).toBe("Edit")
  expect(screen.queryByRole("button", { name: "Select seniority" })).toBeNull()

  fireEvent.click(screen.getByRole("button", { name: "Remove vice-president" }))
  fireEvent.click(screen.getByRole("button", { name: "Remove director" }))
  expect(screen.getByRole("button", { name: "Select seniority" }).textContent).toBe("Select seniority")
  expect(screen.queryByRole("button", { name: "Edit Seniority" })).toBeNull()

  fireEvent.click(screen.getByRole("button", { name: "Reset" }))
  expect(screen.getByRole("button", { name: "Edit Seniority" }).textContent).toBe("Edit")
  expect(screen.queryByRole("button", { name: "Select seniority" })).toBeNull()
})
