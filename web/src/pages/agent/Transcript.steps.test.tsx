import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"

import { resetActivityForTest } from "@/lib/activity"
import { searchRunKey } from "@/pages/searches/hooks/useSearchRun"
import { goBackCommand } from "@/pages/searches/run/steps"
import { CARDS, ORIGINAL_STEP_RUN, QUICK_RUN, RUN_ID, STEPPED_RUN } from "@/testing/searches-fixture"
import type { Entry } from "@/types/agent"
import type { SearchCard as CatalogCard, SearchRunPayload } from "@/types/searches"

import { Transcript } from "./Transcript"

const store = vi.hoisted(() => ({
  send: vi.fn(),
  runCommand: vi.fn(() => Promise.resolve(true)),
  useAgent: () => ({ scope: null }),
}))
vi.mock("@/lib/agent/store", () => store)
vi.mock("@/lib/agent/useSearchScope", () => ({ useSearchScope: () => ({ data: undefined }) }))

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  resetActivityForTest()
  store.send.mockReset()
  store.runCommand.mockReset()
  store.runCommand.mockImplementation(() => Promise.resolve(true))
})

const PIPELINE =
  "uv run --env-file .env --project . python packs/search/primitives/search_network_pipeline/search_network_pipeline.py"

function command(id: string, line: string, printed: Record<string, unknown>): Entry {
  return {
    kind: "command",
    id,
    command: line,
    status: "done",
    exitCode: 0,
    output: `${JSON.stringify({ primitive: "search_network_pipeline", ...printed }, null, 2)}\n`,
    durationMs: 900,
  }
}

function prepare(id: string, run: string): Entry {
  return command(id, `${PIPELINE} prepare --output-dir .powerpacks/search/${run}`, {
    query: "technical recruiters in Austin",
    status: "preview_ready",
    payload_json: `.powerpacks/search/${run}/payload.json`,
    preview: { filters: { metro_areas: ["Austin Metropolitan Area"] } },
  })
}
const PREPARE = prepare("c1", RUN_ID)
const RAN = command("c2", `${PIPELINE} execute`, { status: "completed", summary: { rows: 2 } })

function rerank(id: string, flag: string, step: Record<string, unknown>, run = RUN_ID): Entry {
  return command(id, `${PIPELINE} rerank --run-dir '.powerpacks/search/${run}' ${flag}`, {
    status: "completed",
    step: { run_id: run, cost_usd: 0.0064, ...step },
  })
}

const S2 = rerank("c3", "--criteria 'built training infra at scale'", {
  id: "s2",
  parent: "s1",
  criteria: "built training infra at scale",
  query_type: "rerank",
  shown: 2,
  scored: 2,
})
const S3 = rerank("c4", "--criteria 'only people still at a startup'", {
  id: "s3",
  parent: "s2",
  criteria: "still at a startup",
  query_type: "filter",
  shown: 2,
  scored: 3,
})
const BACK = rerank("c5", "--use 's1'", {
  id: "s1",
  parent: null,
  criteria: null,
  query_type: null,
  shown: 2,
})

function renderWith(
  entries: Entry[],
  run: SearchRunPayload,
  running = false,
  others: SearchRunPayload[] = [],
) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  client.setQueryData(searchRunKey(RUN_ID), run)
  for (const other of others) client.setQueryData(searchRunKey(other.search.run_id), other)
  client.setQueryData(["searches", "catalog"], CARDS)
  render(
    <QueryClientProvider client={client}>
      <Transcript entries={entries} running={running} />
    </QueryClientProvider>,
  )
}

function cards(): HTMLElement[] {
  return screen.queryAllByRole("region", { name: "Refinement" })
}

it("shows each refinement as one line: verb, what changed, count; Showing now on the current one", () => {
  renderWith([PREPARE, RAN, S2, S3], STEPPED_RUN)
  const [reranked, narrowed] = cards()
  if (!reranked || !narrowed || cards().length !== 2) throw new Error("Expected two step cards")
  expect(reranked.textContent).toContain("Re-ranked")
  expect(reranked.textContent).toContain("built training infra at scale")
  expect(reranked.textContent).toContain("2 people")
  expect(within(reranked).getByRole("button", { name: "Go back to this" })).toBeTruthy()
  expect(narrowed.textContent).toContain("Narrowed")
  expect(narrowed.textContent).toContain("still at a startup")
  expect(narrowed.textContent).toContain("2 of 3 people")
  expect(narrowed.textContent).toContain("Showing now")
  expect(within(narrowed).queryByRole("button")).toBeNull()
  // The search card can go back to the search too; no step id is on screen.
  const search = screen.getByRole("region", { name: "Search" })
  expect(within(search).getByRole("button", { name: "Go back to this" })).toBeTruthy()
  expect(document.body.textContent).not.toMatch(/\bs[123]\b/)
})

it("goes back by a card's button: the --use command for that step, once", async () => {
  renderWith([PREPARE, RAN, S2, S3], STEPPED_RUN)
  const reranked = cards()[0]
  if (!reranked) throw new Error("Expected a step card")
  fireEvent.click(within(reranked).getByRole("button", { name: "Go back to this" }))
  fireEvent.click(
    within(screen.getByRole("region", { name: "Search" })).getByRole("button", { name: "Go back to this" }),
  )
  await Promise.resolve()
  expect(store.runCommand.mock.calls).toEqual([[goBackCommand(RUN_ID, "s2")], [goBackCommand(RUN_ID, "s1")]])
  expect(store.send).not.toHaveBeenCalled()
})

it("waits while a turn runs", () => {
  renderWith([PREPARE, RAN, S2, S3], STEPPED_RUN, true)
  const reranked = cards()[0]
  if (!reranked) throw new Error("Expected a step card")
  const button = within(reranked).getByRole("button", { name: "Go back to this" })
  expect(button.hasAttribute("disabled")).toBe(true)
})

it("shows a go-back as one line, with no card and no command", () => {
  const atSearch = { ...STEPPED_RUN, search: { ...STEPPED_RUN.search, current_step: "s1" } }
  renderWith([PREPARE, RAN, S2, S3, BACK], atSearch)
  expect(cards()).toHaveLength(2)
  expect(screen.getByText(`Went back to ${STEPPED_RUN.search.title}`)).toBeTruthy()
  expect(document.body.textContent).not.toContain("--use")
  const search = screen.getByRole("region", { name: "Search" })
  expect(search.textContent).toContain("Showing now")
  for (const card of cards())
    expect(within(card).getByRole("button", { name: "Go back to this" })).toBeTruthy()
})

it("gives each search card in the chat its own run's way back, and none to a run without steps", async () => {
  const OTHER = "riley-role"
  const other = { ...STEPPED_RUN, search: { ...STEPPED_RUN.search, run_id: OTHER, current_step: "s2" } }
  const unrefined = { ...QUICK_RUN, search: { ...QUICK_RUN.search, run_id: "morgan-role" } }
  const otherStep = rerank(
    "c8",
    "--criteria 'built training infra at scale'",
    {
      id: "s2",
      parent: "s1",
      criteria: "built training infra at scale",
      query_type: "rerank",
      shown: 2,
      scored: 2,
    },
    OTHER,
  )
  renderWith(
    [
      PREPARE,
      RAN,
      S2,
      S3,
      prepare("c6", OTHER),
      command("c7", `${PIPELINE} execute`, { status: "completed" }),
      otherStep,
      prepare("c9", "morgan-role"),
    ],
    STEPPED_RUN,
    false,
    [other, unrefined],
  )
  const [first, second, third] = screen.getAllByRole("region", { name: "Search" })
  if (!first || !second || !third) throw new Error("Expected three search cards")
  fireEvent.click(within(first).getByRole("button", { name: "Go back to this" }))
  fireEvent.click(within(second).getByRole("button", { name: "Go back to this" }))
  expect(within(third).queryByRole("button", { name: "Go back to this" })).toBeNull()
  expect(third.textContent).not.toContain("Showing now")
  await Promise.resolve()
  expect(store.runCommand.mock.calls).toEqual([[goBackCommand(RUN_ID, "s1")], [goBackCommand(OTHER, "s1")]])
})

function failedRerank(id: string, flag: string, status: "failed" | "done" = "failed"): Entry {
  return {
    kind: "command",
    id,
    command: `/bin/zsh -lc '${PIPELINE} rerank --run-dir '"'"'.powerpacks/search/${RUN_ID}'"'"' ${flag}'`,
    status,
    exitCode: status === "failed" ? null : 1,
    output: `${JSON.stringify({ primitive: "search_network_pipeline", status: "failed", error: "judge batch failed" })}\n`,
    durationMs: 900,
  }
}

it("shows a failed or stopped refinement as a failed card that runs the same command again", async () => {
  const stopped = failedRerank("c6", `--criteria '"'"'people under 40'"'"'`)
  renderWith([PREPARE, RAN, S2, S3, stopped], STEPPED_RUN)
  const failed = cards()[2]
  if (!failed || cards().length !== 3) throw new Error("Expected a failed card after the two steps")
  expect(failed.textContent).toContain("Refine failed")
  expect(failed.textContent).toContain("people under 40")
  expect(failed.textContent).toContain("judge batch failed")
  fireEvent.click(within(failed).getByRole("button", { name: "Retry" }))
  await Promise.resolve()
  expect(store.runCommand.mock.calls).toEqual([
    [`${PIPELINE} rerank --run-dir '.powerpacks/search/${RUN_ID}' --criteria 'people under 40'`],
  ])
  expect(store.send).not.toHaveBeenCalled()
})

it("asks in the chat when the app cannot run the retry, and waits while a turn runs", async () => {
  store.runCommand.mockImplementation(() => Promise.resolve(false))
  renderWith([PREPARE, RAN, failedRerank("c6", "--criteria 'people under 40'", "done")], STEPPED_RUN)
  const failed = cards()[0]
  if (!failed) throw new Error("Expected a failed card")
  fireEvent.click(within(failed).getByRole("button", { name: "Retry" }))
  await vi.waitFor(() => expect(store.send).toHaveBeenCalledWith("Try the refinement again: people under 40"))
  cleanup()
  renderWith([PREPARE, RAN, failedRerank("c6", "--criteria 'people under 40'")], STEPPED_RUN, true)
  const waiting = cards()[0]
  if (!waiting) throw new Error("Expected a failed card")
  expect(within(waiting).getByRole("button", { name: "Retry" }).hasAttribute("disabled")).toBe(true)
})

it("drops the retry once the same refinement ran again", () => {
  const first = failedRerank("c6", "--criteria 'people under 40'")
  const again = failedRerank("c7", "--criteria 'people under 40'")
  renderWith([PREPARE, RAN, first, again], STEPPED_RUN)
  const [old, latest] = cards()
  if (!old || !latest) throw new Error("Expected two failed cards")
  expect(within(old).queryByRole("button", { name: "Retry" })).toBeNull()
  expect(within(latest).getByRole("button", { name: "Retry" })).toBeTruthy()
})

it("does not query search.json for a prepared search until it appears in the catalog, then shows its step action", async () => {
  const PENDING = "unexecuted-role"
  let catalog: CatalogCard[] = CARDS
  const searchRequests: string[] = []
  const materialized: SearchRunPayload = {
    ...ORIGINAL_STEP_RUN,
    search: { ...ORIGINAL_STEP_RUN.search, run_id: PENDING },
  }
  vi.stubGlobal(
    "fetch",
    vi.fn((input: string | URL) => {
      const url = String(input)
      if (url === "/searches/api/catalog") {
        return Promise.resolve(new Response(JSON.stringify({ searches: catalog })))
      }
      if (url.startsWith("/searches/api/search.json")) {
        searchRequests.push(url)
        if (catalog.some((card) => card.run_id === PENDING)) {
          return Promise.resolve(new Response(JSON.stringify(materialized)))
        }
        return Promise.resolve(
          new Response(JSON.stringify({ error: `unknown search: ${PENDING}` }), { status: 404 }),
        )
      }
      if (url.startsWith("/searches/api/card-edits")) {
        return Promise.resolve(new Response(JSON.stringify({ edits: null })))
      }
      return Promise.reject(new Error(`Unexpected fetch: ${url}`))
    }),
  )

  const client = new QueryClient()
  render(
    <QueryClientProvider client={client}>
      <Transcript entries={[prepare("c1", PENDING)]} running={false} />
    </QueryClientProvider>,
  )

  await waitFor(() => expect(client.getQueryData(["searches", "catalog"])).toEqual(CARDS))
  expect(searchRequests).toEqual([])
  const search = screen.getByRole("region", { name: "Search" })
  expect(search.textContent).not.toContain("Showing now")
  expect(within(search).queryByRole("button", { name: "Go back to this" })).toBeNull()

  const base = CARDS[0]
  if (!base) throw new Error("Expected a fixture catalog card")
  catalog = [{ ...base, run_id: PENDING, status: "completed" }, ...CARDS]
  await act(() => client.invalidateQueries({ queryKey: ["searches", "catalog"] }))

  await waitFor(() => expect(search.textContent).toContain("Showing now"))
  expect(searchRequests).toEqual([`/searches/api/search.json?run_id=${PENDING}`])
})

it("does not query search.json for StepCard or WentBackLine when their run is absent from the catalog", async () => {
  const ABSENT = "deleted-role"
  const searchRequests: string[] = []
  vi.stubGlobal(
    "fetch",
    vi.fn((input: string | URL) => {
      const url = String(input)
      if (url === "/searches/api/catalog") {
        return Promise.resolve(new Response(JSON.stringify({ searches: CARDS })))
      }
      if (url.startsWith("/searches/api/search.json")) {
        searchRequests.push(url)
        return Promise.resolve(
          new Response(JSON.stringify({ error: `unknown search: ${ABSENT}` }), { status: 404 }),
        )
      }
      if (url.startsWith("/searches/api/card-edits")) {
        return Promise.resolve(new Response(JSON.stringify({ edits: null })))
      }
      return Promise.reject(new Error(`Unexpected fetch: ${url}`))
    }),
  )

  const absentStep = rerank(
    "c3",
    "--criteria 'built training infra at scale'",
    {
      id: "s2",
      parent: "s1",
      criteria: "built training infra at scale",
      query_type: "rerank",
      shown: 2,
      scored: 2,
    },
    ABSENT,
  )
  const absentBack = rerank(
    "c4",
    "--use 's1'",
    { id: "s1", parent: null, criteria: null, query_type: null, shown: 2 },
    ABSENT,
  )

  const client = new QueryClient()
  render(
    <QueryClientProvider client={client}>
      <Transcript entries={[prepare("c1", ABSENT), RAN, absentStep, absentBack]} running={false} />
    </QueryClientProvider>,
  )

  await waitFor(() => expect(client.getQueryData(["searches", "catalog"])).toEqual(CARDS))
  expect(searchRequests).toEqual([])
  const [refinement] = cards()
  if (!refinement) throw new Error("Expected the refinement card to render without run details")
  expect(refinement.textContent).toContain("Re-ranked")
  expect(refinement.textContent).toContain("built training infra at scale")
  expect(within(refinement).queryByRole("button", { name: "Go back to this" })).toBeNull()
  expect(screen.queryByText(/Went back to/)).toBeNull()
})
