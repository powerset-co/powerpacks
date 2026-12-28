import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import type * as AgentStore from "@/lib/agent/store"
import { EMPTY_AGENT, type AgentState } from "@/lib/agent/store"
import type { FeedbackOutcome } from "@/lib/searches/feedback"
import {
  JORDAN,
  ORIGINAL_STEP_RUN,
  QUICK_RUN,
  RANKED_NAMES,
  RUN,
  RUN_ID,
  STEPPED_RUN,
} from "@/testing/searches-fixture"
import type { Entry } from "@/types/agent"
import type { FeedbackRecord, PersonProfile, SearchRunPayload, Tagged } from "@/types/searches"

import type { Feedback } from "../hooks/useFeedback"
import { searchRunKey, useSearchRun } from "../hooks/useSearchRun"
import { RunView } from "./RunView"
import { goBackCommand } from "./steps"

// The open chat, as the desktop app's trail reads it; only the steps tests set window.__TAURI__.
const chat = vi.hoisted(() => {
  const shown: { state: AgentState | null } = { state: null }
  return Object.assign(shown, {
    listeners: new Set<() => void>(),
    runCommand: vi.fn<(command: string) => Promise<boolean>>(),
    send: vi.fn<(message: string) => Promise<void>>(),
  })
})
vi.mock("@/lib/agent/store", async (actual) => {
  const { useSyncExternalStore } = await import("react")
  const store = await actual<typeof AgentStore>()
  return {
    ...store,
    useAgent: () =>
      useSyncExternalStore(
        (listener) => {
          chat.listeners.add(listener)
          return () => chat.listeners.delete(listener)
        },
        () => chat.state ?? store.EMPTY_AGENT,
      ),
    runCommand: chat.runCommand,
    send: chat.send,
  }
})
function setChat(state: AgentState) {
  act(() => {
    chat.state = state
    for (const listener of chat.listeners) listener()
  })
}

// jsdom has no layout, Web Animations, matchMedia or ResizeObserver; the virtualizer reads
// offset sizes. Reduced motion: presence mounts and unmounts at once.
beforeEach(() => {
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", { configurable: true, get: () => 800 })
  Object.defineProperty(HTMLElement.prototype, "offsetWidth", { configurable: true, get: () => 1200 })
  HTMLElement.prototype.animate = vi.fn()
  HTMLElement.prototype.scrollTo = vi.fn()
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
        // Layout is stubbed; nothing to observe.
      }
      unobserve() {
        // See observe.
      }
      disconnect() {
        // See observe.
      }
    },
  )
})
afterEach(() => {
  personAnswer = () => new Promise<Response>(() => undefined)
  personCalls = []
  cleanup()
  vi.unstubAllGlobals()
  sessionStorage.clear()
})

// A person's profile request answers what the test gives it; by default it never answers, so the
// drawer shows the row.
let personAnswer: (url: string) => Promise<Response> = () => new Promise<Response>(() => undefined)
let personCalls: string[] = []

/** GET /searches/tags answers `initial`; each POST /searches/tags is recorded and accepted. */
function tagServer(initial: Tagged | null) {
  const saves: unknown[] = []
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      if (url.includes("/api/search/person")) {
        personCalls.push(url)
        return personAnswer(url)
      }
      if (init?.body instanceof URLSearchParams) {
        const tagged: unknown = JSON.parse(init.body.get("tagged") ?? "null")
        saves.push(tagged)
        return Promise.resolve(new Response(JSON.stringify({ ok: true })))
      }
      return Promise.resolve(new Response(JSON.stringify({ tagged: initial })))
    }),
  )
  return saves
}

const NOT_STOPPED: Pick<Feedback, "pending" | "failure"> = { pending: [], failure: null }

// The run as RunPane reads it: from the query cache, so a saved score shows through it.
function Harness({ feedback, onToast, status }: { feedback: Feedback; onToast: () => void; status: string }) {
  const run = useSearchRun(RUN_ID)
  return run.data ? (
    <RunView payload={run.data} status={status} feedback={feedback} onToast={onToast} />
  ) : null
}

function renderRun(
  tags: Tagged | null = null,
  stopped: Pick<Feedback, "pending" | "failure"> = NOT_STOPPED,
  payload: SearchRunPayload = RUN,
  status = "completed",
) {
  const saves = tagServer(tags)
  // The run as already read: the test server answers only the tag and feedback calls.
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  client.setQueryData(searchRunKey(RUN_ID), payload)
  const submit = vi.fn((_record: FeedbackRecord) => Promise.resolve<FeedbackOutcome>("sent"))
  const retry = vi.fn(() => Promise.resolve())
  const feedback: Feedback = { ...stopped, submit, retry, signIn: () => Promise.resolve() }
  const onToast = vi.fn()
  render(
    <QueryClientProvider client={client}>
      <Harness feedback={feedback} onToast={onToast} status={status} />
    </QueryClientProvider>,
  )
  return { saves, submit, retry, onToast }
}

// The run opens on its latest pond; most tests read every pond, so they unpick it first.
function renderEveryPond(
  tags: Tagged | null = null,
  stopped: Pick<Feedback, "pending" | "failure"> = NOT_STOPPED,
) {
  const rendered = renderRun(tags, stopped)
  fireEvent.click(screen.getByRole("button", { pressed: true, name: /Kept/ }))
  return rendered
}

const tableHeadings = () =>
  [...document.querySelectorAll<HTMLElement>(".results-heading")].map((heading) => heading.textContent)

const rowNames = () =>
  [...document.querySelectorAll<HTMLElement>(".result-row .result-who b")].map((name) => name.textContent)

function row(personId: string) {
  return within(document.querySelector<HTMLElement>(`[data-person-id='${personId}']`) ?? document.body)
}

// The row's line: a click on it toggles the drawer; the actions inside keep their own clicks.
function main(personId: string): HTMLElement {
  const line = document.querySelector<HTMLElement>(`[data-person-id='${personId}'] .result-line`)
  if (!line) throw new Error(`no row for ${personId}`)
  return line
}

const key = (name: string) => act(() => void fireEvent.keyDown(document.body, { key: name }))
const drawer = () => document.querySelector<HTMLElement>("[data-drawer]")
const drawerName = () => drawer()?.querySelector("h2")?.textContent
const drawerOpen = () => drawer()?.getAttribute("data-open")
const bar = () => within(screen.getByRole("toolbar", { name: "Review" }))

async function tagsLoaded(name = "Jordan Bravo") {
  await waitFor(() =>
    expect(screen.getByRole("button", { name: `Add tag to ${name}` })).toHaveProperty("disabled", false),
  )
}

describe("RunView", () => {
  it("opens a screened run on its latest pond, and the picked card again shows every pond", () => {
    renderRun()
    const pondTwo = () =>
      within(document.querySelector<HTMLElement>("[data-pond='2']") ?? document.body).getByRole("button")
    expect(pondTwo().getAttribute("aria-pressed")).toBe("true")
    expect(rowNames().length).toBeGreaterThan(0)
    expect(rowNames().every((name) => ["Avery Golf", "Quinn Hotel", "Casey Delta"].includes(name))).toBe(true)
    fireEvent.click(pondTwo())
    expect(pondTwo().getAttribute("aria-pressed")).toBe("false")
    expect(rowNames()).toEqual(RANKED_NAMES.flat())
  })

  it("shows a quick search's traits and filters where the chain sat, and one score per person", () => {
    renderRun(null, NOT_STOPPED, QUICK_RUN)
    expect(document.querySelector("[data-ponds]")).toBeNull()
    expect(screen.queryByText(/Kept/)).toBeNull()
    // No job description, so no hiring company and no team under the title.
    expect(screen.queryByText("Company unknown")).toBeNull()
    expect(screen.queryByText("No team information available")).toBeNull()
    // The traits and filters start folded under the title; its caret opens them.
    const region = screen.getByRole("region", { name: "Search filters" })
    expect(region.closest("[data-open]")?.getAttribute("data-open")).toBe("false")
    fireEvent.click(screen.getByRole("button", { name: "Show traits and filters" }))
    expect(region.closest("[data-open]")?.getAttribute("data-open")).toBe("true")
    expect(
      screen.getByRole("button", { name: "Hide traits and filters" }).getAttribute("aria-expanded"),
    ).toBe("true")
    const filters = within(region)
    // The title is the query, so no Query row.
    expect(filters.queryByText("Query")).toBeNull()
    expect(filters.getByText("Traits")).toBeTruthy()
    expect(filters.getByText("Technical recruiter").textContent).toBe("Technical recruiter (current)")
    expect(filters.getByText("Seniority")).toBeTruthy()
    expect(filters.getByText("Mid")).toBeTruthy()
    expect(filters.getByText("Role Keywords")).toBeTruthy()
    expect(filters.queryByText("Role ids")).toBeNull()
    expect(filters.queryByText("Technical_recruiter")).toBeNull()
    expect(filters.queryByText(/Role function/i)).toBeNull()
    // Every other filter is a hard trait: in the words prepare wrote, or (saved without one) read
    // from its value.
    expect(filters.getByText("Based in Austin Metropolitan Area").textContent).toBe(
      "Based in Austin Metropolitan Area (current)",
    )
    expect(filters.getByText("Experience: 3+ years").textContent).toBe("Experience: 3+ years (all)")
    expect(filters.queryByText("Location")).toBeNull()
    // As the cloud app's row: each trait's share with its name and reason, nothing else. The
    // pond's own score (80%) only orders the list; the overall reasoning is the drawer's.
    const jordan = row("p-jordan")
    expect(jordan.queryByText("Leads the current reliability platform.")).toBeNull()
    expect(jordan.getAllByText(/%$/).map((badge) => badge.textContent)).toEqual(["90%"])
    // A hard trait is met by everyone: a check and its template line, never a score.
    expect(jordan.getByLabelText("Met").textContent).toBe("✓")
    expect(jordan.getByText("Based in Austin Metropolitan Area:").parentElement?.textContent).toContain(
      "Lives in Austin, Texas.",
    )
    expect(jordan.getByText("Backend depth:").parentElement?.textContent).toContain("Built the API layer.")
    fireEvent.click(main("p-jordan"))
    expect(
      within(drawer() ?? document.body).getByText("Backend depth:").parentElement?.textContent,
    ).toContain("Built the API layer.")
    expect(within(drawer() ?? document.body).getByText("90%")).toBeTruthy()
  })

  it("shows hard-trait temporal scopes consistently in quick search filters", () => {
    const basePond = QUICK_RUN.search.ponds[0]
    if (!basePond) throw new Error("fixture has a quick-run pond")
    const run: SearchRunPayload = {
      ...QUICK_RUN,
      search: {
        ...QUICK_RUN.search,
        ponds: [
          {
            ...basePond,
            filters: {
              ...basePond.filters,
              company_names: ["Stripe"],
              investor_names: ["Sequoia"],
              is_current_company: false,
            },
            traits: [
              ...basePond.traits,
              {
                value: "Worked at Stripe",
                temporal: "past",
                meaning: "company",
                hard: true,
                keys: ["company_names"],
              },
            ],
          },
        ],
      },
    }
    renderRun(null, NOT_STOPPED, run)
    fireEvent.click(screen.getByRole("button", { name: "Show traits and filters" }))
    const filters = within(screen.getByRole("region", { name: "Search filters" }))
    expect(filters.getByText("Based in Austin Metropolitan Area").textContent).toBe(
      "Based in Austin Metropolitan Area (current)",
    )
    expect(filters.getByText("Worked at Stripe").textContent).toBe("Worked at Stripe (past)")
    expect(filters.getByText("Investors: Sequoia").textContent).toBe("Investors: Sequoia (past)")
    expect(filters.getByText("Experience: 3+ years").textContent).toBe("Experience: 3+ years (all)")
  })

  it("shows the traits alone on the original step, no pond score and no reasoning", () => {
    renderRun(null, NOT_STOPPED, ORIGINAL_STEP_RUN)
    const jordan = row("p-jordan")
    expect(jordan.getAllByText(/%$/).map((badge) => badge.textContent)).toEqual(["90%"])
    // A hard trait is met by everyone: a check and its template line, never a score.
    expect(jordan.getByLabelText("Met").textContent).toBe("✓")
    expect(jordan.getByText("Based in Austin Metropolitan Area:").parentElement?.textContent).toContain(
      "Lives in Austin, Texas.",
    )
    expect(document.querySelector("[data-person-id='p-jordan'] .result-score")).toBeNull()
    expect(jordan.queryByText("Leads the current reliability platform.")).toBeNull()
    expect(jordan.queryByText("Rerank Insight")).toBeNull()
    expect(jordan.getByText("Backend depth:")).toBeTruthy()
  })

  it("gives a plain run's rows no inline feedback flag, no Score, no Labels and no review bar", () => {
    renderRun(null, NOT_STOPPED, QUICK_RUN)
    const jordan = row("p-jordan")
    expect(jordan.queryByRole("button", { name: /^Score / })).toBeNull()
    expect(jordan.queryByRole("button", { name: "Send feedback about Jordan Bravo" })).toBeNull()
    // Nobody here carries a judge's label, so there is nothing for Labels to hide.
    expect(screen.queryByRole("button", { name: "Labels" })).toBeNull()
    fireEvent.click(main("p-jordan"))
    expect(drawerOpen()).toBe("true")
    expect(screen.queryByRole("toolbar", { name: "Review" })).toBeNull()
    // s and a rubric digit score nothing in a plain run.
    key("s")
    expect(screen.queryByRole("dialog", { name: /^Score / })).toBeNull()
  })

  it("holds a plain run's rows back while it is still ranking", () => {
    renderRun(null, NOT_STOPPED, QUICK_RUN, "running")
    expect(screen.getByText("2 screened, ranking…")).toBeTruthy()
    expect(document.querySelector(".result-row")).toBeNull()
    // Skeleton rows hold the table's place, not an empty pane.
    expect(document.querySelectorAll("[data-results-waiting] .bg-card").length).toBeGreaterThan(0)
  })

  it("lists a Powerset-ranked run's first people while the rest download", () => {
    const first = { ...QUICK_RUN, search: { ...QUICK_RUN.search, partial: true } }
    renderRun(null, NOT_STOPPED, first, "running")
    expect(screen.queryByText(/ranking…/)).toBeNull()
    expect(document.querySelectorAll(".result-row").length).toBeGreaterThan(0)
  })

  it("swaps in the bad results when asked, loading until their download is in", async () => {
    renderRun(null, NOT_STOPPED, { ...QUICK_RUN, search: { ...QUICK_RUN.search, bad_count: 4 } })
    const turnedDown = { ...QUICK_RUN.search.ponds[0]?.candidates[0], person_id: "p-sam", name: "Sam Rivers" }
    const tags = fetch
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) =>
        url.includes("/api/bad.json")
          ? Promise.resolve(
              new Response(
                JSON.stringify({ status: "ready", candidates: [{ ...turnedDown, final_score: 0.1 }] }),
              ),
            )
          : tags(url, init),
      ),
    )
    const chip = screen.getByRole("button", { name: /Bad results/ })
    expect(chip.textContent).toContain("4")
    fireEvent.click(chip)
    expect(screen.getByText("Loading bad results…")).toBeTruthy()
    // While bad results load, never flash "0 people" or "0 results".
    expect(document.querySelector("[data-people-count]")?.textContent).toBe("4 people")
    expect(document.querySelector("[data-result-count]")?.textContent).toBe("Loading…")
    expect(await screen.findByText("Sam Rivers")).toBeTruthy()
    expect(screen.queryByText("Jordan Bravo")).toBeNull()
    // Back to the people the search kept.
    fireEvent.click(chip)
    expect(screen.getAllByText("Jordan Bravo").length).toBeGreaterThan(0)
    expect(screen.queryByText("Sam Rivers")).toBeNull()
  })

  it("shows the header, the pond chain and both score tables in the documented order", () => {
    renderEveryPond()
    const header = within(screen.getByRole("banner"))
    expect(header.getByRole("heading", { name: "Backend Engineer" })).toBeTruthy()
    expect(header.queryByText("Search complete")).toBeNull()
    expect(header.getByText("6 people")).toBeTruthy()
    expect(header.getByText("$1.25")).toBeTruthy()
    expect(header.queryByRole("button", { name: "Send feedback about Backend Engineer" })).toBeNull()
    expect([...document.querySelectorAll("[data-pond] .pond-count")].map((pond) => pond.textContent)).toEqual(
      ["Kept 3 of 40", "2 new · Kept 3 of 80"],
    )
    expect(tableHeadings()).toEqual(["Qualification scores", "Rating-based scores"])
    expect(rowNames()).toEqual(RANKED_NAMES.flat())
  })

  it("shows scores, missing scores as words, labels and operator badges", () => {
    renderEveryPond()
    const jordan = row("p-jordan")
    expect(jordan.getByText("5/5")).toBeTruthy()
    expect(jordan.getByText("Suggested pin")).toBeTruthy()
    expect(jordan.getByText("Taste 4.5")).toBeTruthy()
    expect(jordan.getByText("Team #2")).toBeTruthy()
    expect(jordan.getByText("EL")).toBeTruthy()
    expect(jordan.getByText("DK")).toBeTruthy()
    expect(row("p-casey").getByText("Not judged")).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "Labels" }))
    expect(
      document.querySelector("[data-person-id='p-jordan'] .result-badges")?.getAttribute("data-labels"),
    ).toBe("false")
  })

  it("shows current role, location, and operator attribution without raw message counts", () => {
    renderEveryPond()
    const jordan = row("p-jordan")
    expect(jordan.queryByTitle("Gmail")).toBeNull()
    // Current role · company on one line, the location under it.
    expect(jordan.getByText("Staff Engineer")).toBeTruthy()
    expect(jordan.getByText("Example Labs")).toBeTruthy()
    expect(jordan.getByText("·")).toBeTruthy()
    // The list shows no company logos; the drawer does.
    expect(document.querySelector("[data-person-id='p-jordan'] [data-company-logo]")).toBeNull()
    expect(jordan.getByText("Oakland, CA")).toBeTruthy()
    expect(jordan.getByText("EL")).toBeTruthy()
    expect(jordan.getByText("DK")).toBeTruthy()
  })

  it("lists who a person came through, with their counts, in the drawer", () => {
    renderEveryPond()
    fireEvent.click(main("p-jordan"))
    const operators = within(document.querySelector<HTMLElement>("[data-operators]") ?? document.body)
    expect(operators.getByText("Drew Kilo")).toBeTruthy()
    expect(operators.getByText("Gmail · LinkedIn · 42 emails")).toBeTruthy()
    expect(operators.getByText("LinkedIn")).toBeTruthy()
  })

  it("folds the job description open under the header", () => {
    renderEveryPond()
    const toggle = screen.getByRole("button", { name: /Job description/ })
    expect(toggle.getAttribute("aria-expanded")).toBe("false")
    fireEvent.click(toggle)
    expect(toggle.getAttribute("aria-expanded")).toBe("true")
    expect(screen.getByText("Build the payments platform with a small backend team.")).toBeTruthy()
  })

  it("folds the team open under the job description", () => {
    renderEveryPond()
    const toggle = within(screen.getByRole("banner")).getByRole("button", { name: /^Team/ })
    expect(toggle.getAttribute("aria-expanded")).toBe("false")
    fireEvent.click(toggle)
    expect(toggle.getAttribute("aria-expanded")).toBe("true")
    expect(screen.getByText("Sam India")).toBeTruthy()
    expect(screen.getByText("Engineering Manager")).toBeTruthy()
  })

  it("shows the reasoning and the judges' labels on the row", () => {
    renderEveryPond()
    const jordan = row("p-jordan")
    expect(jordan.getByText("Built this exact system twice.")).toBeTruthy()
    expect(jordan.getByText("Suggested pin")).toBeTruthy()
    expect(document.querySelector(".result-head")?.textContent).toBe("CandidateOverall score and reasoning")
  })

  it("opens an operator's sources from their badge, and closes on Escape", () => {
    renderEveryPond()
    const drewLabel = "Drew Kilo connection sources for Jordan Bravo"
    fireEvent.click(row("p-jordan").getByRole("button", { name: drewLabel }))
    const popover = within(screen.getByRole("region", { name: drewLabel }))
    expect(popover.getByText("Drew Kilo")).toBeTruthy()
    expect(popover.getByText("Gmail")).toBeTruthy()
    expect(popover.getByText("LinkedIn")).toBeTruthy()
    expect(popover.queryByText(/42 emails/i)).toBeNull()
    expect(drawerOpen()).toBe("false")
    key("Escape")
    expect(screen.queryByRole("region", { name: drewLabel })).toBeNull()

    const emeryLabel = "Emery Lima connection sources for Jordan Bravo"
    fireEvent.click(row("p-jordan").getByRole("button", { name: emeryLabel }))
    const emeryPopover = within(screen.getByRole("region", { name: emeryLabel }))
    expect(emeryPopover.getByText("Emery Lima")).toBeTruthy()
    expect(emeryPopover.getByText("LinkedIn")).toBeTruthy()
  })

  it("shows the highest warmth on the row and each person's own on hover, warmest first", () => {
    renderEveryPond()
    const name = "Warmth breakdown for Jordan Bravo"
    const trigger = row("p-jordan").getByRole("button", { name })
    expect(trigger.textContent).toBe("3.2")
    fireEvent.click(trigger)
    const popover = screen.getByRole("region", { name })
    expect(within(popover).getAllByText("3.2")).toHaveLength(2)
    expect(within(popover).getByText("1.4")).toBeTruthy()
    expect([...popover.querySelectorAll("li")].map((li) => li.textContent)).toEqual([
      "ELEmery Lima3.2",
      "DKDrew Kilo1.4",
    ])
    expect(row("p-casey").queryByRole("button", { name: /^Warmth breakdown/ })).toBeNull()
  })

  it("shows unknown-warmth indicators for unscored connected rows and mixed breakdowns", () => {
    const payload: SearchRunPayload = {
      ...RUN,
      search: {
        ...RUN.search,
        candidates: RUN.search.candidates.map((item) => {
          if (item.person_id === "p-jordan" && item.network_attribution) {
            return {
              ...item,
              network_attribution: {
                ...item.network_attribution,
                operators: [
                  ...item.network_attribution.operators,
                  {
                    operator_id: "op-3",
                    operator_name: "Sam Vega",
                    channels: ["linkedin"],
                    gmail_interactions: null,
                    message_interactions: null,
                    gmail_account_details: [],
                    warmth: null,
                  },
                ],
              },
            }
          }
          if (item.person_id === "p-morgan") {
            return {
              ...item,
              network_attribution: {
                person_id: "p-morgan",
                sources: [{ channel: "linkedin", total_interactions: 0, operator_count: 1 }],
                operators: [
                  {
                    operator_id: "op-li",
                    operator_name: "Riley Quinn",
                    channels: ["linkedin"],
                    gmail_interactions: null,
                    message_interactions: null,
                    gmail_account_details: [],
                    warmth: null,
                  },
                ],
                total_interactions: 0,
                warmth: null,
              },
            }
          }
          return item
        }),
      },
    }
    renderRun(null, NOT_STOPPED, payload)
    fireEvent.click(screen.getByRole("button", { pressed: true, name: /Kept/ }))

    const morganWarmthLabel = "Warmth breakdown for Morgan Echo"
    const morganTrigger = row("p-morgan").getByRole("button", { name: morganWarmthLabel })
    expect(row("p-morgan").getByText("RQ")).toBeTruthy()
    expect(morganTrigger.textContent).toBe("?")
    expect(morganTrigger.querySelector("[data-warmth-unknown]")).toBeTruthy()
    fireEvent.click(morganTrigger)
    const morganPopover = screen.getByRole("region", { name: morganWarmthLabel })
    expect(within(morganPopover).getByText("Unknown")).toBeTruthy()
    expect(within(morganPopover).getByText(/No warmth score yet/)).toBeTruthy()
    expect([...morganPopover.querySelectorAll("li")].map((li) => li.textContent)).toEqual(["RQRiley Quinn?"])
    key("Escape")

    const morganSourceLabel = "Riley Quinn connection sources for Morgan Echo"
    fireEvent.click(row("p-morgan").getByRole("button", { name: morganSourceLabel }))
    const sourcePopover = screen.getByRole("region", { name: morganSourceLabel })
    expect(within(sourcePopover).getByText("LinkedIn")).toBeTruthy()
    expect(sourcePopover.querySelector("[data-warmth-unknown]")).toBeTruthy()
    key("Escape")

    const jordanWarmthLabel = "Warmth breakdown for Jordan Bravo"
    fireEvent.click(row("p-jordan").getByRole("button", { name: jordanWarmthLabel }))
    const jordanPopover = screen.getByRole("region", { name: jordanWarmthLabel })
    expect([...jordanPopover.querySelectorAll("li")].map((li) => li.textContent)).toEqual([
      "ELEmery Lima3.2",
      "DKDrew Kilo1.4",
      "SVSam Vega?",
    ])
    expect(row("p-casey").queryByRole("button", { name: /^Warmth breakdown/ })).toBeNull()
    expect(document.querySelector("[data-person-id='p-casey'] [data-warmth-unknown]")).toBeNull()
  })

  it("keeps the candidate drawer free of inline feedback flags (handled by the persistent button)", () => {
    renderEveryPond()
    fireEvent.click(main("p-jordan"))
    expect(
      within(drawer() ?? document.body).queryByRole("button", { name: "Send feedback about Jordan Bravo" }),
    ).toBeNull()
    expect(drawerOpen()).toBe("true")
  })

  it("opens a row in the drawer, swaps to another row, and closes on the same row", () => {
    renderEveryPond()
    fireEvent.click(main("p-jordan"))
    expect(drawerOpen()).toBe("true")
    expect(drawerName()).toBe("Jordan Bravo")
    const panel = within(drawer() ?? document.body)
    expect(panel.getByText("Built this exact system twice.")).toBeTruthy()
    expect(panel.getByText("Example University")).toBeTruthy()
    expect(panel.getByText(/^Rank 2 of 6 by likeness/)).toBeTruthy()
    // The drawer keeps company logos; one without a logo is an empty square, never a letter.
    const logos = drawer()?.querySelectorAll("[data-company-logo]") ?? []
    expect(logos.length).toBeGreaterThan(0)
    for (const logo of logos) expect(logo.textContent).toBe("")
    expect(document.querySelector("[data-person-id='p-jordan']")?.getAttribute("data-open")).toBe("true")
    expect(document.querySelector(".result-chevron")).toBeNull()
    fireEvent.click(main("p-casey"))
    expect(drawerName()).toBe("Casey Delta")
    fireEvent.click(main("p-casey"))
    expect(drawerOpen()).toBe("false")
    expect(screen.queryByRole("toolbar", { name: "Review" })).toBeNull()
  })

  it("fetches a person's full profile once when the drawer first opens them", async () => {
    const [current, past] = JORDAN.positions
    if (!current || !past) throw new Error("fixture has two positions")
    const profile: PersonProfile = {
      headline: "Builds payment systems",
      summary: "Ten years of payments infrastructure.",
      positions: [
        { ...current, logo_url: "" },
        { ...past, title: "Intern", company: "Contoso", position_index: 1 },
        { ...past, title: "Founder", company: "Example Startup", position_index: 2 },
      ],
      education: [
        { school: "Sample College", degree: "MS", field_of_study: "", start_year: 0, end_year: 2016 },
      ],
    }
    personAnswer = () => Promise.resolve(new Response(JSON.stringify({ profile })))
    renderEveryPond()
    // The list paints from the rows alone.
    expect(rowNames().length).toBeGreaterThan(0)
    expect(personCalls).toEqual([])
    fireEvent.click(main("p-jordan"))
    const panel = within(drawer() ?? document.body)
    expect(panel.getByText("Example University")).toBeTruthy()
    await waitFor(() => expect(panel.getByText("Ten years of payments infrastructure.")).toBeTruthy())
    expect(personCalls).toEqual([`/searches/api/search/person?run_id=${RUN_ID}&person_id=p-jordan`])
    expect(panel.getByText("Builds payment systems")).toBeTruthy()
    expect(panel.getByText("Sample College")).toBeTruthy()
    expect(panel.queryByText("Example University")).toBeNull()
    const roles = [...(drawer()?.querySelectorAll<HTMLElement>("[data-positions] li") ?? [])]
    expect(roles.map((role) => role.querySelector("b")?.textContent)).toEqual([
      "Staff Engineer",
      "Intern",
      "Founder",
    ])
    expect(roles.map((role) => role.dataset.matched)).toEqual(["true", "false", "false"])
    // The row's logo stays on its role.
    expect(roles[0]?.querySelector("img")?.getAttribute("src")).toBe(current.logo_url)

    fireEvent.click(main("p-jordan"))
    expect(drawerOpen()).toBe("false")
    fireEvent.click(main("p-jordan"))
    expect(within(drawer() ?? document.body).getByText("Ten years of payments infrastructure.")).toBeTruthy()
    expect(personCalls).toHaveLength(1)
  })

  it("shows the person a fast switch landed on, whichever answer comes last", async () => {
    const answers = new Map<string, (summary: string) => void>()
    personAnswer = (url) =>
      new Promise<Response>((resolve) => {
        const person = new URL(url, "http://localhost").searchParams.get("person_id") ?? ""
        answers.set(person, (summary) =>
          resolve(
            new Response(
              JSON.stringify({ profile: { headline: "", summary, positions: [], education: [] } }),
            ),
          ),
        )
      })
    renderEveryPond()
    fireEvent.click(main("p-jordan"))
    fireEvent.click(main("p-casey"))
    expect(drawerName()).toBe("Casey Delta")
    const panel = within(drawer() ?? document.body)
    answers.get("p-casey")?.("Casey's profile.")
    await waitFor(() => expect(panel.getByText("Casey's profile.")).toBeTruthy())
    answers.get("p-jordan")?.("Jordan's profile.")
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)))
    expect(panel.getByText("Casey's profile.")).toBeTruthy()
    expect(panel.queryByText("Jordan's profile.")).toBeNull()
  })

  it("says why the profile didn't load and keeps the row's fields", async () => {
    personAnswer = () =>
      Promise.resolve(new Response(JSON.stringify({ error: "Couldn't reach Powerset" }), { status: 502 }))
    renderEveryPond()
    fireEvent.click(main("p-jordan"))
    const panel = within(drawer() ?? document.body)
    await waitFor(() => expect(panel.getByRole("alert").textContent).toBe("Couldn't reach Powerset"))
    expect(panel.getByText("Example University")).toBeTruthy()
    expect(panel.getAllByText("Staff Engineer").length).toBeGreaterThan(0)
  })

  it("follows j/k with the drawer open and closes on Escape", () => {
    renderEveryPond()
    fireEvent.click(main("p-riley"))
    key("j")
    expect(drawerName()).toBe("Avery Golf")
    expect(document.querySelector("[data-focus='true']")?.getAttribute("data-person-id")).toBe("p-avery")
    key("k")
    expect(drawerName()).toBe("Riley Foxtrot")
    key("Escape")
    expect(drawerOpen()).toBe("false")
  })

  it("scores the open candidate with a digit, then opens the next row; the last one closes", async () => {
    const { submit } = renderEveryPond()
    fireEvent.click(main("p-morgan"))
    expect(bar().getByRole("button", { name: "4 Yes" }).getAttribute("aria-pressed")).toBe("false")
    key("4")
    expect(submit).toHaveBeenCalledWith({
      run_id: RUN_ID,
      person_id: "p-morgan",
      comment: "",
      human_judgment: { score: 4, scale: 5 },
    })
    expect(drawerName()).toBe("Casey Delta")
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Score Morgan Echo" }).textContent).toBe("Your score: 4/5"),
    )
    fireEvent.click(bar().getByRole("button", { name: "2 Lean no" }))
    expect(submit).toHaveBeenLastCalledWith(expect.objectContaining({ person_id: "p-casey" }))
    expect(drawerOpen()).toBe("false")
  })

  it("marks the saved score in the bar and ignores digits outside the rubric", async () => {
    const { submit } = renderEveryPond()
    fireEvent.click(main("p-jordan"))
    key("5")
    key("k")
    expect(drawerName()).toBe("Jordan Bravo")
    await waitFor(() =>
      expect(bar().getByRole("button", { name: "5 Strong yes" }).getAttribute("aria-pressed")).toBe("true"),
    )
    key("9")
    expect(submit).toHaveBeenCalledTimes(1)
    expect(drawerName()).toBe("Jordan Bravo")
  })

  it("advances after a score saved in the dialog", () => {
    renderEveryPond()
    fireEvent.click(main("p-jordan"))
    key("s")
    fireEvent.click(screen.getByRole("radio", { name: /^Score 3:/ }))
    fireEvent.click(screen.getByRole("button", { name: "Save" }))
    expect(drawerName()).toBe("Morgan Echo")
  })

  it("opens the tag editor with t and toggles the pin with p for the open candidate", async () => {
    const { saves } = renderEveryPond()
    await tagsLoaded()
    fireEvent.click(main("p-jordan"))
    key("p")
    expect(
      (await screen.findByRole("button", { name: "Unpin Jordan Bravo" })).getAttribute("aria-pressed"),
    ).toBe("true")
    expect(bar().getByRole("button", { name: "Unpin P" }).getAttribute("aria-pressed")).toBe("true")
    await waitFor(() =>
      expect(saves.at(-1)).toEqual({ tags: ["Pinned"], assignments: { "p-jordan": ["Pinned"] } }),
    )
    key("t")
    expect(screen.getByRole("dialog", { name: "Tags for Jordan Bravo" })).toBeTruthy()
    // Keys inside the tag panel are its own: a digit there scores nobody.
    fireEvent.keyDown(screen.getByRole("textbox", { name: "Add tag" }), { key: "3" })
    expect(drawerName()).toBe("Jordan Bravo")
  })

  it("filters the table through the toolbar; the count reads the same rows", () => {
    renderEveryPond()
    fireEvent.click(screen.getByRole("button", { name: "Overall score 5" }))
    expect(rowNames()).toEqual(["Jordan Bravo"])
    expect(tableHeadings()).toEqual(["Rating-based scores"])
    expect(screen.getByRole("status").textContent).toBe("1 of 6 results")
    fireEvent.click(screen.getByRole("button", { name: "Overall score 2" }))
    expect(rowNames()).toEqual(["Jordan Bravo", "Morgan Echo"])
    fireEvent.click(screen.getByRole("button", { name: "Add operator" }))
    fireEvent.click(screen.getByRole("checkbox", { name: /Drew Kilo/ }))
    expect(rowNames()).toEqual(["Jordan Bravo"])
    fireEvent.click(screen.getByRole("button", { name: "All scores" }))
    fireEvent.click(screen.getByRole("button", { name: "Remove Drew Kilo" }))
    expect(rowNames()).toEqual(RANKED_NAMES.flat())
    expect(screen.getByRole("status").textContent).toBe("6 results")
  })

  it("tags a row, pins another, and filters to the tagged people", async () => {
    const { saves } = renderEveryPond()
    await tagsLoaded()
    fireEvent.click(screen.getByRole("button", { name: "Add tag to Jordan Bravo" }))
    const field = screen.getByRole("textbox", { name: "Add tag" })
    fireEvent.change(field, { target: { value: "Backend" } })
    fireEvent.keyDown(field, { key: "Enter" })
    fireEvent.keyDown(document, { key: "Escape" })
    expect((await row("p-jordan").findByText("Backend")).getAttribute("data-tag")).toBe("Backend")
    fireEvent.click(screen.getByRole("button", { name: "Pin Casey Delta" }))
    expect(
      (await screen.findByRole("button", { name: "Unpin Casey Delta" })).getAttribute("aria-pressed"),
    ).toBe("true")
    await waitFor(() =>
      expect(saves.at(-1)).toEqual({
        tags: ["Backend", "Pinned"],
        assignments: { "p-jordan": ["Backend"], "p-casey": ["Pinned"] },
      }),
    )
    fireEvent.click(await screen.findByRole("button", { name: "Tagged (2)" }))
    expect(rowNames()).toEqual(["Jordan Bravo", "Casey Delta"])
    fireEvent.click(screen.getByRole("button", { name: "Pinned" }))
    expect(rowNames()).toEqual(["Casey Delta"])
  })

  it("scores a person: the badge shows the saved score and the record goes to the queue", async () => {
    const { submit, onToast } = renderEveryPond()
    fireEvent.click(screen.getByRole("button", { name: "Score Morgan Echo" }))
    fireEvent.click(screen.getByRole("radio", { name: /^Score 4:/ }))
    fireEvent.click(screen.getByRole("button", { name: "Save" }))
    expect(submit).toHaveBeenCalledWith({
      run_id: RUN_ID,
      person_id: "p-morgan",
      comment: "",
      human_judgment: { score: 4, scale: 5 },
    })
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Score Morgan Echo" }).textContent).toBe("Your score: 4/5"),
    )
    await waitFor(() => expect(onToast).toHaveBeenCalledWith({ message: "Sent." }))
  })

  it("shows a stopped queue's waiting records with Retry", () => {
    const waiting: FeedbackRecord = {
      run_id: RUN_ID,
      person_id: "p-morgan",
      comment: "",
      human_judgment: { score: 4, scale: 5 },
    }
    const { retry } = renderEveryPond(null, { pending: [waiting], failure: "failed" })
    const header = within(screen.getByRole("banner"))
    expect(header.getByText("Saved on this device. 1 waiting to send.")).toBeTruthy()
    fireEvent.click(header.getByRole("button", { name: "Retry" }))
    expect(retry).toHaveBeenCalledTimes(1)
  })

  it("moves with j/k, opens the drawer with Enter, and presses the row's tag and score with t and s", async () => {
    renderEveryPond()
    await tagsLoaded()
    key("j")
    key("j")
    expect(document.querySelector("[data-focus='true']")?.getAttribute("data-person-id")).toBe("p-avery")
    key("k")
    key("Enter")
    expect(drawerName()).toBe("Riley Foxtrot")
    expect(drawerOpen()).toBe("true")
    key("t")
    expect(screen.getByRole("dialog", { name: "Tags for Riley Foxtrot" })).toBeTruthy()
    fireEvent.keyDown(document, { key: "Escape" })
    key("s")
    expect(screen.getByRole("dialog", { name: "Score Riley Foxtrot" })).toBeTruthy()
  })
})

describe("RunView, a refined run", () => {
  const TITLE = "technical recruiters in Austin"
  let reads: string[] = []

  beforeEach(() => {
    reads = []
    chat.state = { ...EMPTY_AGENT, threadId: "thread-1" }
    chat.runCommand.mockReset().mockResolvedValue(true)
    chat.send.mockReset().mockResolvedValue(undefined)
    vi.stubGlobal("__TAURI__", {})
    // search.json answers the current step; tags answer none.
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url.includes("/api/search.json")) {
          reads.push(url)
          return Promise.resolve(new Response(JSON.stringify(STEPPED_RUN)))
        }
        return Promise.resolve(new Response(JSON.stringify({ tagged: null })))
      }),
    )
  })

  function renderStepped(status = "completed") {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    client.setQueryData(searchRunKey(RUN_ID), STEPPED_RUN)
    const feedback: Feedback = {
      ...NOT_STOPPED,
      submit: vi.fn(() => Promise.resolve<FeedbackOutcome>("sent")),
      retry: vi.fn(() => Promise.resolve()),
      signIn: () => Promise.resolve(),
    }
    const view = (status: string) => (
      <QueryClientProvider client={client}>
        <Harness feedback={feedback} onToast={vi.fn()} status={status} />
      </QueryClientProvider>
    )
    const { rerender } = render(view(status))
    return (status: string) => rerender(view(status))
  }

  const trail = () => within(screen.getByRole("navigation", { name: "Refinements" }))
  const tagTexts = () =>
    [...document.querySelectorAll<HTMLElement>("[data-step-tag]")].map((tag) => tag.textContent)

  it("shows the search and each refinement under the title, the last with ✕, beside the fold", () => {
    renderStepped()
    expect(tagTexts()).toEqual([TITLE, "built training infra at scale", "still at a startup✕"])
    expect(screen.getByRole("navigation", { name: "Refinements" }).textContent).toBe(
      `${TITLE}+built training infra at scale+still at a startup✕`,
    )
    // Earlier tags are buttons; the last is a tag with its ✕ back to the one before.
    expect(trail().getByRole("button", { name: TITLE })).toBeTruthy()
    expect(trail().getByRole("button", { name: "built training infra at scale" })).toBeTruthy()
    expect(trail().queryByRole("button", { name: /still at a startup/ })).toBeNull()
    expect(
      trail().getByRole("button", { name: "Go back to built training infra at scale" }).textContent,
    ).toBe("✕")
    expect(document.querySelector(".run-trail-tag.only")?.textContent).toBe("still at a startup✕")
    // Under the title row, outside the fold, which still opens the traits and filters.
    const head = document.querySelector("[data-run-head]")
    expect(head?.querySelector(".run-head-title + [data-step-trail]")).toBeTruthy()
    const region = screen.getByRole("region", { name: "Search filters" })
    expect(region.closest("[data-open]")?.getAttribute("data-open")).toBe("false")
    fireEvent.click(screen.getByRole("button", { name: "Show traits and filters" }))
    expect(region.closest("[data-open]")?.getAttribute("data-open")).toBe("true")
    expect(screen.getByRole("navigation", { name: "Refinements" })).toBeTruthy()
  })

  it("shows plain tags where there is no chat (the browser's Searches page)", () => {
    vi.stubGlobal("__TAURI__", undefined)
    renderStepped()
    expect(tagTexts()).toEqual([TITLE, "built training infra at scale", "still at a startup"])
    expect(trail().queryByRole("button")).toBeNull()
  })

  it("shows no trail for a run without steps", () => {
    renderRun(null, NOT_STOPPED, QUICK_RUN)
    expect(screen.queryByRole("navigation", { name: "Refinements" })).toBeNull()
  })

  it("goes back by a tag and by ✕ on the chat, with no model turn, and reads the run when it finishes", async () => {
    renderStepped()
    fireEvent.click(trail().getByRole("button", { name: TITLE }))
    expect(chat.runCommand).toHaveBeenCalledTimes(1)
    expect(chat.runCommand).toHaveBeenLastCalledWith(goBackCommand(RUN_ID, "s1"))
    expect(goBackCommand(RUN_ID, "s1")).toBe(
      "uv run --env-file .env --project . python packs/search/primitives/search_network_pipeline/search_network_pipeline.py rerank --run-dir '.powerpacks/search/jordan-role' --use 's1'",
    )
    fireEvent.click(trail().getByRole("button", { name: "Go back to built training infra at scale" }))
    expect(chat.runCommand).toHaveBeenCalledTimes(2)
    expect(chat.runCommand).toHaveBeenLastCalledWith(goBackCommand(RUN_ID, "s2"))
    await waitFor(() => expect(chat.runCommand).toHaveBeenCalledTimes(2))
    expect(chat.send).not.toHaveBeenCalled()

    // The command's item finishing reads the run once.
    const before = reads.length
    const command: Entry = {
      kind: "command",
      id: "cmd-1",
      command: goBackCommand(RUN_ID, "s2"),
      status: "running",
      exitCode: null,
      output: "",
      durationMs: null,
    }
    setChat({ ...EMPTY_AGENT, threadId: "thread-1", entries: [command] })
    setChat({ ...EMPTY_AGENT, threadId: "thread-1", entries: [{ ...command, status: "done", exitCode: 0 }] })
    await waitFor(() => expect(reads.length).toBe(before + 1))
    expect(reads.at(-1)).toBe("/searches/api/search.json?run_id=jordan-role")
  })

  it("asks in chat when there is no chat to run it on", async () => {
    chat.runCommand.mockResolvedValue(false)
    renderStepped()
    fireEvent.click(trail().getByRole("button", { name: "built training infra at scale" }))
    expect(chat.runCommand).toHaveBeenCalledWith(goBackCommand(RUN_ID, "s2"))
    await waitFor(() => expect(chat.send).toHaveBeenCalledWith("Go back to built training infra at scale"))
    expect(chat.send).toHaveBeenCalledTimes(1)
  })

  it("reads the run again when a turn ends", async () => {
    setChat({ ...EMPTY_AGENT, threadId: "thread-1", running: true })
    renderStepped()
    const before = reads.length
    setChat({ ...EMPTY_AGENT, threadId: "thread-1", running: false })
    await waitFor(() => expect(reads.length).toBe(before + 1))
  })

  it("reads the run once when its card finishes, but not when it stays completed", async () => {
    const rerenderStatus = renderStepped("running")
    expect(reads).toHaveLength(0)
    rerenderStatus("completed")
    await waitFor(() => expect(reads).toHaveLength(1))
    await act(async () => {
      rerenderStatus("completed")
      await Promise.resolve()
    })
    expect(reads).toHaveLength(1)
  })

  it("holds going back while the run or a turn is running", () => {
    setChat({ ...EMPTY_AGENT, threadId: "thread-1", running: true })
    renderStepped()
    for (const button of trail().getAllByRole("button")) expect(button).toHaveProperty("disabled", true)
    cleanup()
    setChat({ ...EMPTY_AGENT, threadId: "thread-1" })
    renderStepped("running")
    expect(screen.getByRole("navigation", { name: "Refinements" })).toBeTruthy()
    for (const button of trail().getAllByRole("button")) expect(button).toHaveProperty("disabled", true)
  })

  it("shows each refined row's insight over the traits, no score beside it", () => {
    renderStepped()
    for (const personId of ["p-jordan", "p-morgan", "p-casey"]) {
      expect(document.querySelector(`[data-person-id='${personId}'] .result-score`)).toBeNull()
    }
    expect(row("p-jordan").getByText("Rerank Insight")).toBeTruthy()
    expect(row("p-jordan").getByText("Leads the current reliability platform.")).toBeTruthy()
    expect(row("p-jordan").getByText("Backend depth:")).toBeTruthy()
  })
})
