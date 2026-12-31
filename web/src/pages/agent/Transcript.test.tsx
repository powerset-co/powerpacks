import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"

import { runNote } from "@/lib/agent/preparedSearch"
import type { Entry } from "@/types/agent"

import { Transcript } from "./Transcript"

const store = vi.hoisted(() => ({ send: vi.fn(), runCommand: vi.fn(), useAgent: () => ({ scope: null }) }))
vi.mock("@/lib/agent/store", () => store)
vi.mock("@/lib/agent/useSearchScope", () => ({ useSearchScope: () => ({ data: undefined }) }))

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
  store.send.mockReset()
  store.runCommand.mockReset()
})

it("copies a message's text and says Copied for a moment", async () => {
  vi.useFakeTimers()
  const writeText = vi.fn(() => Promise.resolve())
  vi.stubGlobal("navigator", { clipboard: { writeText } })
  render(
    <Transcript
      entries={[
        { kind: "user", id: "u1", text: "Who do I know at Stripe?" },
        { kind: "agent", id: "a1", text: "**Two people.**\n\n- Jordan Bravo" },
      ]}
      running={false}
    />,
  )
  const buttons = screen.getAllByRole("button", { name: "Copy message" })
  const answer = buttons.at(-1)
  if (buttons.length !== 2 || !answer) throw new Error("Expected a copy button per message")
  await act(async () => {
    fireEvent.click(answer)
    await Promise.resolve()
  })
  expect(writeText).toHaveBeenCalledWith("**Two people.**\n\n- Jordan Bravo")
  expect(screen.getByRole("button", { name: "Copied" })).toBeTruthy()
  act(() => {
    vi.advanceTimersByTime(1500)
  })
  expect(screen.queryByRole("button", { name: "Copied" })).toBeNull()
  expect(screen.getAllByRole("button", { name: "Copy message" })).toHaveLength(2)
})

it("folds a turn's work into one line that opens on a click, with the shell wrapper gone", () => {
  render(
    <Transcript
      entries={[
        { kind: "user", id: "u1", text: "Find a systems engineer" },
        {
          kind: "command",
          id: "c1",
          command: "/bin/zsh -lc 'cat /Users/casey/.powerpacks/app/packs/search/skills/search/SKILL.md'",
          status: "done",
          exitCode: 0,
          output: "# Search",
          durationMs: 40,
        },
        {
          kind: "command",
          id: "c2",
          command: "/bin/zsh -lc \"uv run --project . python - <<'PY'\nimport json\nPY\"",
          status: "done",
          exitCode: 0,
          output: "",
          durationMs: 4400,
        },
        { kind: "files", id: "f1", paths: ["a.json", "b.json"], status: "done" },
        { kind: "agent", id: "a1", text: "Here they are." },
      ]}
      running={false}
    />,
  )
  const work = screen.getByRole("list", { name: "Work" }).closest("details")
  if (!work) throw new Error("Expected the work to fold")
  expect(work.open).toBe(false)
  expect(work.querySelector("summary")?.textContent).toBe("Ran 2 commands, edited 2 files · 4.4s")
  expect(screen.getByText("cat ~/.powerpacks/app/packs/search/skills/search/SKILL.md")).toBeTruthy()
  expect(screen.getByText("uv run --project . python - <<'PY'")).toBeTruthy()
})

const PREPARE =
  "/bin/zsh -lc \"uv run --env-file .env --project . python packs/search/primitives/search_network_pipeline/search_network_pipeline.py prepare --backend local --query 'VP of finance in New York' --output-dir .powerpacks/search/vp-finance-ny\""

// What prepare prints (emit: indent=2), after whatever uv said first.
function prepared(id: string, printed: Record<string, unknown>): Entry {
  const output = `warning: uv is resolving\n${JSON.stringify(printed, null, 2)}\n`
  return { kind: "command", id, command: PREPARE, status: "done", exitCode: 0, output, durationMs: 3900 }
}

const PREVIEW = {
  primitive: "search_network_pipeline",
  query: "VP of finance in New York",
  status: "preview_ready",
  preview: {
    filters: {
      metro_areas: ["New York Metropolitan Area"],
      seniority_bands: ["vice-president", "director"],
      cities: [],
      is_current_role: true,
    },
    traits: [{ meaning: "role", temporal: "current", value: "VP of Finance" }],
    pool_estimate: { status: "completed", matched_people: 1234, matched_positions: 1500, total_people: 5000 },
    runtime_notes: ["age_min 30 filters on LLM-inferred birth year", "broad search: consider narrowing"],
    role_title_intent: { bm25_queries: ["vp finance"] },
  },
}

it("shows a prepared search as a card in its command's place, its query, traits and filters editable; Run Search sends execute", () => {
  render(
    <Transcript
      entries={[
        { kind: "user", id: "u1", text: "VP of finance in New York" },
        prepared("c1", PREVIEW),
        { kind: "agent", id: "a1", text: "Search prepared. Execute or modify?" },
      ]}
      running={false}
    />,
  )
  expect(screen.queryByRole("list", { name: "Work" })).toBeNull()
  const card = screen.getByRole("region", { name: "Search" })
  expect(within(card).getByRole<HTMLInputElement>("textbox", { name: "Query" }).value).toBe(
    "VP of finance in New York",
  )
  const lines = (name: string) =>
    within(within(card).getByRole("list", { name }))
      .getAllByRole("listitem")
      .map((item) => item.textContent)
  expect(within(card).getByRole("button", { name: "VP of Finance: current" })).toBeTruthy()
  // A filter prepared without a hard trait (an older prepare) shows as one read from its value.
  expect(within(card).getByText("Location: New York Metropolitan Area")).toBeTruthy()
  expect(within(card).getByText("Vice-President")).toBeTruthy()
  expect(within(card).getByText("VP Finance")).toBeTruthy()
  // The traits carry currentness, so the current-only toggle is not offered beside them.
  expect(within(card).queryByRole("checkbox", { name: "Current role only" })).toBeNull()
  // The pool estimate shows as the cloud app shows its count, rounded.
  expect(within(card).getByText("~1,000")).toBeTruthy()
  expect(lines("Notes")).toEqual([
    "age_min 30 filters on LLM-inferred birth year",
    "broad search: consider narrowing",
  ])
  expect(within(card).getByRole("button", { name: "Edit Filters" })).toBeTruthy()

  fireEvent.click(within(card).getByRole("button", { name: "Run Search" }))
  expect(store.send).toHaveBeenCalledWith("execute")
})

it("asks only on the newest card while the agent waits", () => {
  const entries: Entry[] = [
    prepared("c1", PREVIEW),
    { kind: "user", id: "u1", text: "only New York City" },
    prepared("c2", { ...PREVIEW, query: "VP of finance in New York City" }),
  ]
  const { rerender } = render(<Transcript entries={entries} running={false} />)
  const cards = screen.getAllByRole("region", { name: "Search" })
  const [older, newest] = cards
  if (cards.length !== 2 || !older || !newest) throw new Error("Expected two search cards")
  // The older card only folds: it edits nothing.
  expect(
    within(older)
      .getAllByRole("button")
      .map((button) => button.getAttribute("aria-label")),
  ).toEqual(["Show filters"])
  expect(within(older).queryByRole("textbox")).toBeNull()
  expect(within(newest).getByRole("button", { name: "Run Search" })).toBeTruthy()
  expect(within(newest).getByRole("button", { name: "Edit Filters" })).toBeTruthy()
  expect(screen.queryByRole("list", { name: "Work" })).toBeNull()

  rerender(<Transcript entries={entries} running={true} />)
  expect(screen.queryByRole("button", { name: "Run Search" })).toBeNull()
})

it("keeps asking when a command other than the run lands after the card", () => {
  const logged: Entry = {
    kind: "command",
    id: "c2",
    command: "uv run python packs/search/primitives/search_feedback/search_feedback.py log --kind query_edit",
    status: "done",
    exitCode: 0,
    output: '{"status": "logged"}',
    durationMs: 900,
  }
  render(
    <Transcript
      entries={[
        prepared("c1", PREVIEW),
        logged,
        { kind: "agent", id: "a1", text: "Search prepared. Execute or modify?" },
      ]}
      running={false}
    />,
  )
  expect(screen.getByRole("button", { name: "Run Search" })).toBeTruthy()
})

it("never offers a search again once the search ran after its card", () => {
  // The run is known by what it printed, however the agent invoked it.
  const ran: Entry = {
    kind: "command",
    id: "c2",
    command: "/bin/zsh -lc \"python3 - <<'PY'\nimport subprocess\nsubprocess.run(cmd)\nPY\"",
    status: "done",
    exitCode: 0,
    output: JSON.stringify(
      { primitive: "search_network_pipeline", status: "completed", summary: { rows: 207 } },
      null,
      2,
    ),
    durationMs: 26000,
  }
  render(
    <Transcript
      entries={[
        prepared("c1", PREVIEW),
        { kind: "user", id: "u1", text: "execute" },
        ran,
        { kind: "agent", id: "a1", text: "207 found." },
      ]}
      running={false}
    />,
  )
  expect(screen.getByRole("region", { name: "Search" })).toBeTruthy()
  expect(screen.queryByRole("button", { name: "Run Search" })).toBeNull()
  expect(screen.queryByRole("button", { name: "Modify" })).toBeNull()
})

it("drops the question once Run Search ran the search, and never shows the app's note to the agent", () => {
  // Run Search runs the prepared command with no agent turn; the app then tells the agent, who replies.
  const run = (status: "running" | "done"): Entry => ({
    kind: "command",
    id: "c2",
    command: "uv run python search_network_pipeline.py run --execute-approved",
    status,
    exitCode: status === "done" ? 0 : null,
    output:
      status === "done"
        ? JSON.stringify(
            { primitive: "search_network_pipeline", status: "completed", summary: { rows: 172 } },
            null,
            2,
          )
        : "",
    durationMs: status === "done" ? 62600 : null,
  })
  const asked: Entry[] = [
    prepared("c1", PREVIEW),
    { kind: "agent", id: "a1", text: "Search prepared. Execute or modify?" },
  ]
  const { rerender } = render(<Transcript entries={asked} running={false} />)
  expect(screen.getByText("Search prepared. Execute or modify?")).toBeTruthy()

  rerender(<Transcript entries={[...asked, run("running")]} running={true} />)
  expect(screen.queryByText("Search prepared. Execute or modify?")).toBeNull()

  const note = runNote(run("done"))
  if (note === null) throw new Error("Expected a note for the finished search")
  expect(note).toContain("saved 172 people")
  rerender(
    <Transcript
      entries={[
        ...asked,
        run("done"),
        { kind: "user", id: "u1", text: note },
        { kind: "agent", id: "a2", text: "Showing 172 candidates." },
      ]}
      running={false}
    />,
  )
  expect(screen.queryByText("Search prepared. Execute or modify?")).toBeNull()
  expect(screen.queryByText(/Run Search finished/)).toBeNull()
  expect(screen.getByText("Showing 172 candidates.")).toBeTruthy()
  expect(screen.queryByRole("button", { name: "Run Search" })).toBeNull()
})

it("shows a blocked search's blockers under its notes and offers only Send changes", () => {
  render(
    <Transcript
      entries={[
        prepared("c1", {
          primitive: "search_network_pipeline",
          query: "VP of finance in New York",
          status: "blocked_user_action",
          preview: {
            filters: { metro_areas: ["New York Metropolitan Area"] },
            runtime_blockers: ["role_search_filters has no semantic_query", "bm25_queries is empty"],
          },
        }),
      ]}
      running={false}
    />,
  )
  const card = screen.getByRole("region", { name: "Search" })
  const blockers = within(card).getByRole("list", { name: "Blockers" })
  expect(
    within(blockers)
      .getAllByRole("listitem")
      .map((item) => item.textContent),
  ).toEqual(["role_search_filters has no semantic_query", "bm25_queries is empty"])
  expect(within(card).queryByRole("button", { name: /^VP of Finance/ })).toBeNull()
  expect(within(card).queryByRole("button", { name: "Run Search" })).toBeNull()
  expect(within(card).getByRole("button", { name: "Send changes" })).toBeTruthy()
})

it("shows the search card's edits as a short line, not the JSON the agent gets", () => {
  render(
    <Transcript
      entries={[
        {
          kind: "user",
          id: "u1",
          text: 'Modify, then execute:\n{\n "filters": {\n  "metro_areas": ["New York"]\n }\n}',
        },
        { kind: "user", id: "u2", text: 'Modify:\n{\n "filters": {}\n}' },
      ]}
      running={false}
    />,
  )
  expect(screen.getByText("Run the search with my edits")).toBeTruthy()
  expect(screen.getByText("Update the search with my edits")).toBeTruthy()
  expect(screen.queryByText(/metro_areas/)).toBeNull()
})

it("hides empty and non-empty reasoning while keeping command, file, and tool disclosures", () => {
  render(
    <Transcript
      entries={[
        { kind: "user", id: "u1", text: "Find engineers" },
        { kind: "reasoning", id: "r-empty", text: "   \n  " },
        { kind: "agent", id: "a1", text: "Done." },
      ]}
      running={false}
    />,
  )
  expect(screen.queryByText("Thought it through")).toBeNull()
  expect(screen.queryByRole("list", { name: "Work" })).toBeNull()

  cleanup()
  render(
    <Transcript
      entries={[
        { kind: "user", id: "u2", text: "Find designers" },
        { kind: "reasoning", id: "r-blank", text: "" },
        { kind: "reasoning", id: "r-real", text: "**Checked filters**\nNarrowed to San Francisco." },
        { kind: "agent", id: "a2", text: "Ready." },
      ]}
      running={false}
    />,
  )
  expect(screen.queryByText("Thought it through")).toBeNull()
  expect(screen.queryByRole("list", { name: "Work" })).toBeNull()
  expect(screen.queryByText(/Checked filters/)).toBeNull()
  expect(screen.queryByText("Narrowed to San Francisco.")).toBeNull()

  cleanup()
  render(
    <Transcript
      entries={[
        { kind: "user", id: "u3", text: "Find engineers in SF" },
        {
          kind: "reasoning",
          id: "r-before",
          text: "**Confirm preview**\nfast mode confirms the prepare preview once.",
        },
        {
          kind: "command",
          id: "c1",
          command: "/bin/zsh -lc 'echo ok'",
          status: "done",
          exitCode: 0,
          output: "ok",
          durationMs: 250,
        },
        { kind: "reasoning", id: "r-mid", text: "**Checked filters**\nNarrowed to San Francisco." },
        { kind: "files", id: "f1", paths: ["filters.json"], status: "done" },
        { kind: "tool", id: "t1", label: "msgvault.search", status: "done" },
        { kind: "agent", id: "a3", text: "Ready." },
      ]}
      running={false}
    />,
  )
  const workList = screen.getByRole("list", { name: "Work" })
  const work = workList.closest("details")
  if (!work) throw new Error("Expected the work to fold")
  expect(work.querySelector("summary")?.textContent).toBe("Ran 1 command, edited 1 file, used 1 tool")
  expect(Array.from(workList.children)).toHaveLength(3)
  expect(screen.getByText("echo ok")).toBeTruthy()
  expect(screen.getByText("Edited filters.json")).toBeTruthy()
  expect(screen.getByText("msgvault.search")).toBeTruthy()
  expect(screen.getByText("Ready.")).toBeTruthy()
  expect(screen.queryByText("Thought it through")).toBeNull()
  expect(screen.queryByText(/Confirm preview/)).toBeNull()
  expect(screen.queryByText(/fast mode confirms/)).toBeNull()
  expect(screen.queryByText(/Checked filters/)).toBeNull()
  expect(screen.queryByText("Narrowed to San Francisco.")).toBeNull()
})
