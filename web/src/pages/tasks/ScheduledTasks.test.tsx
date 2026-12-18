import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import type { AccountsPayload } from "@/types/accounts"
import type { RefreshState } from "@/types/refresh"
import type { MineEstimate, ScheduledTask, TaskRun, TaskTemplate, TasksState } from "@/types/tasks"

import { RefreshPage } from "./RefreshPage"

const baseRefresh: RefreshState = {
  settings: {
    enabled: true,
    time: "09:00",
    label: "9:00 AM",
    frequency: "weekly",
    weekday: 0,
    day: 1,
    summary: "weekly on Monday at 9:00 AM",
  },
  next_run_at: "2026-11-09T09:00:00-08:00",
  running: null,
  runs: [
    {
      id: 1,
      trigger: "daily",
      status: "ok",
      started_at: "2026-11-02T09:00:00-08:00",
      finished_at: "2026-11-02T09:05:00-08:00",
      pid: 0,
      missed_days: 0,
      sources: [{ source: "gmail", status: "synced", accounts: ["me@example.com"] }],
      people_before: 100,
      people_after: 108,
      index_rebuilt: true,
      problems: [],
      message: "Search is ready.",
      error: "",
      log: "",
    },
  ],
}

const emptyAccounts: AccountsPayload = {
  accounts: [],
  jobs: {},
  scheduled: null,
}

const sampleTemplates: TaskTemplate[] = [
  {
    id: "mine-lps",
    kind: "mine_inbox",
    name: "Scan emails for LPs",
    description: "Mine institutional LPs and fundraising threads into a 4-tab workbook.",
    frequency: "weekly",
    interval_hours: 24,
    time: "10:00",
    weekdays: [0],
    day: 1,
    run_after_refresh: true,
    config: { preset: "lps", out_slug: "scheduled-lps", max_groups: 1200, min_score: 15, owner_only: false },
  },
  {
    id: "mine-custom",
    kind: "mine_inbox",
    name: "Custom Inbox Mining",
    description: "Mine Gmail for any custom topic.",
    frequency: "weekly",
    interval_hours: 24,
    time: "10:00",
    weekdays: [0],
    day: 1,
    run_after_refresh: false,
    config: { preset: "custom", topic: "", queries: [], out_slug: "scheduled-custom" },
  },
  {
    id: "logbook-refresh",
    kind: "logbook_refresh",
    name: "Refresh Logbooks",
    description: "Append new messages locally at $0 cost.",
    frequency: "daily",
    interval_hours: 24,
    time: "08:00",
    weekdays: [0],
    day: 1,
    run_after_refresh: false,
    config: {},
  },
]

const sampleRun: TaskRun = {
  id: 42,
  task_id: "scan-lps-abc123",
  task_name: "Scan emails for LPs",
  task_kind: "mine_inbox",
  trigger: "chained",
  status: "ok",
  started_at: "2026-11-02T09:06:00-08:00",
  finished_at: "2026-11-02T09:10:00-08:00",
  pid: 0,
  summary: "18 verified rows (64 groups classified)",
  metrics: { rows_written: 18, orgs_classified: 64, estimated_usd: 0.05 },
  artifacts: [
    {
      label: "Workbook (.xlsx)",
      path: ".powerpacks/exports/scheduled/scheduled-lps/run-42/scheduled-lps.xlsx",
      kind: "table",
    },
    {
      label: "Audit Report (.md)",
      path: ".powerpacks/exports/scheduled/scheduled-lps/run-42/scheduled-lps_audit.md",
      kind: "markdown",
    },
  ],
  error: "",
  log_path: ".powerpacks/tasks/logs/run-42.log",
}

const sampleTask: ScheduledTask = {
  id: "scan-lps-abc123",
  kind: "mine_inbox",
  name: "Scan emails for LPs",
  description: "Weekly LP scan",
  enabled: true,
  frequency: "weekly",
  interval_hours: 24,
  time: "10:00",
  weekdays: [0, 3],
  day: 1,
  run_after_refresh: true,
  config: { preset: "lps", out_slug: "scheduled-lps", max_groups: 1200, min_score: 15, owner_only: false },
  enabled_at: "2026-11-01T00:00:00-08:00",
  created_at: "2026-11-01T00:00:00-08:00",
  updated_at: "2026-11-01T00:00:00-08:00",
  schedule_summary: "Mon, Thu at 10:00 AM + after refresh",
  next_run_at: "2026-11-05T10:00:00-08:00",
  running_run: null,
  latest_run: sampleRun,
}

function mountPage() {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={["/tasks"]}>
        <RefreshPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.stubGlobal(
    "ResizeObserver",
    class ResizeObserver {
      observe() {
        return undefined
      }
      unobserve() {
        return undefined
      }
      disconnect() {
        return undefined
      }
    },
  )
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe("Multi-task scheduled tasks UI", () => {
  it("shows quick-add workflow templates when no custom tasks exist and creates a task with multi-day cadence and estimate", async () => {
    let tasksState: TasksState = {
      tasks: [],
      runs: [],
      templates: sampleTemplates,
      refresh_running: false,
    }
    const estimate: MineEstimate = {
      ok: true,
      archive_exists: true,
      discover_summary: { matched_messages: 340, groups_found: 48 },
      selected_groups_for_classify: 32,
      estimated_usd_approx: 0.029,
    }
    let postedBody = ""

    const fetchMock = vi.fn((url: string, options?: RequestInit) => {
      if (url === "/tasks/api/refresh") {
        return Promise.resolve(new Response(JSON.stringify(baseRefresh), { status: 200 }))
      }
      if (url === "/accounts/api/accounts") {
        return Promise.resolve(new Response(JSON.stringify(emptyAccounts), { status: 200 }))
      }
      if (url === "/tasks/api/tasks" && options?.method === "POST") {
        postedBody = typeof options.body === "string" ? options.body : ""
        tasksState = { ...tasksState, tasks: [sampleTask], runs: [sampleRun] }
        return Promise.resolve(new Response(JSON.stringify(tasksState), { status: 201 }))
      }
      if (url === "/tasks/api/tasks/estimate" && options?.method === "POST") {
        return Promise.resolve(new Response(JSON.stringify(estimate), { status: 200 }))
      }
      if (url === "/tasks/api/tasks") {
        return Promise.resolve(new Response(JSON.stringify(tasksState), { status: 200 }))
      }
      return Promise.resolve(new Response("{}", { status: 200 }))
    })
    vi.stubGlobal("fetch", fetchMock)

    mountPage()

    // Quick-add template bar is shown
    const lpTemplateBtn = await screen.findByRole("button", { name: /Scan emails for LPs/ })
    fireEvent.click(lpTemplateBtn)

    // Dialog opens with template pre-populated
    expect(await screen.findByRole("heading", { name: "New scheduled task" })).toBeTruthy()

    // Select Thursday in addition to Monday
    const thuChip = screen.getByRole("button", { name: "Thursday" })
    fireEvent.click(thuChip)
    expect(thuChip.getAttribute("aria-pressed")).toBe("true")

    // Preview dry-run estimate
    fireEvent.click(screen.getByRole("button", { name: /Preview estimate/ }))
    expect(await screen.findByText(/32/)).toBeTruthy()
    expect(screen.getByText(/Est\. ~\$0\.03/)).toBeTruthy()

    // Submit task
    fireEvent.click(screen.getByRole("button", { name: "Create task" }))
    await waitFor(() => {
      expect(postedBody).toContain('"preset":"lps"')
      expect(postedBody).toContain('"weekdays":[0,3]')
    })

    // Task card now renders with cadence summary and artifact chips
    expect(await screen.findByText("Mon, Thu at 10:00 AM + after refresh")).toBeTruthy()
    expect(screen.getAllByRole("button", { name: "Workbook (.xlsx)" }).length).toBeGreaterThan(0)
  })

  it("displays custom task cards, unified history filters, artifact preview modal, and run log modal", async () => {
    const tasksState: TasksState = {
      tasks: [sampleTask],
      runs: [sampleRun],
      templates: sampleTemplates,
      refresh_running: false,
    }

    const fetchMock = vi.fn((url: string) => {
      if (url === "/tasks/api/refresh") {
        return Promise.resolve(new Response(JSON.stringify(baseRefresh), { status: 200 }))
      }
      if (url === "/accounts/api/accounts") {
        return Promise.resolve(new Response(JSON.stringify(emptyAccounts), { status: 200 }))
      }
      if (url === "/tasks/api/tasks") {
        return Promise.resolve(new Response(JSON.stringify(tasksState), { status: 200 }))
      }
      if (url === "/tasks/api/runs/42/log") {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              run_id: 42,
              path: ".powerpacks/tasks/logs/run-42.log",
              lines: ["[discover] 340 messages matched", "[build] wrote 18 verified rows"],
              truncated: false,
            }),
            { status: 200 },
          ),
        )
      }
      if (url.startsWith("/api/artifact/preview")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              path: ".powerpacks/exports/scheduled/scheduled-lps/run-42/scheduled-lps_audit.md",
              name: "scheduled-lps_audit.md",
              ext: "md",
              kind: "markdown",
              size_bytes: 120,
              modified_at: "2026-11-02T09:10:00Z",
              download_url: "/api/artifact/download?path=x",
              text: "# LP Audit Report\n\nFound 18 LPs.",
              truncated: false,
            }),
            { status: 200 },
          ),
        )
      }
      return Promise.resolve(new Response("{}", { status: 200 }))
    })
    vi.stubGlobal("fetch", fetchMock)

    mountPage()

    expect(await screen.findByText("Mon, Thu at 10:00 AM + after refresh")).toBeTruthy()
    expect(screen.getAllByText("18 verified rows (64 groups classified)").length).toBeGreaterThan(0)

    // Filter history to Network refresh only
    const refreshTab = screen.getByRole("tab", { name: "Network refresh" })
    fireEvent.click(refreshTab)
    expect(screen.queryByRole("button", { name: "View log" })).toBeNull()

    // Switch back to All and open run log
    fireEvent.click(screen.getByRole("tab", { name: "All" }))
    fireEvent.click(await screen.findByRole("button", { name: "View log" }))
    expect(await screen.findByText(/\[build\] wrote 18 verified rows/)).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "Done" }))

    // Click Audit Report artifact chip to open ArtifactPreviewModal
    const mdButtons = await screen.findAllByRole("button", { name: "Audit Report (.md)" })
    const firstMdButton = mdButtons[0]
    expect(firstMdButton).toBeTruthy()
    if (firstMdButton) fireEvent.click(firstMdButton)
    expect(await screen.findByText("scheduled-lps_audit.md")).toBeTruthy()
  })
})
