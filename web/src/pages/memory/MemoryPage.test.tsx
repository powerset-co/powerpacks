import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import type {
  MemoryPersonDetail,
  MemorySearchResponse,
  MemoryStatus,
  MemoryThreadDetail,
} from "@/types/memory"

import { MemoryPage } from "./MemoryPage"

function makeStatus(overrides: Partial<MemoryStatus> = {}): MemoryStatus {
  return {
    built: false,
    building: false,
    db_exists: false,
    sources: {
      deep_context: {
        available: true,
        path: "/tmp/dc.sqlite",
        people: 23171,
        facts: 9400,
        labels: 15200,
        error: null,
      },
      gmail: {
        available: true,
        path: "/tmp/msgvault.db",
        messages: 838000,
        conversations: 215000,
        error: null,
      },
      whatsapp: { available: true, path: "/tmp/wacli.db", messages: 14500, chats: 120, error: null },
      imessage: {
        available: false,
        exists: true,
        permission_needed: true,
        path: "/tmp/chat.db",
        messages: 0,
        chats: 0,
        error: "Permission denied",
      },
      logbook: { available: true, path: "/tmp/logbook", entries: 12 },
      estimated_seconds: 32,
    },
    stats: null,
    progress: null,
    error: null,
    ...overrides,
  }
}

const BUILT_STATUS: MemoryStatus = makeStatus({
  built: true,
  db_exists: true,
  stats: {
    schema_version: "1",
    entities: 23171,
    threads: 215000,
    human_threads: 58000,
    automated_threads: 157000,
    facts: 42000,
    channels: { gmail: 210000, whatsapp: 5000 },
    db_bytes: 94 * 1024 * 1024,
    built_at: "2026-12-18T16:00:00Z",
    build_seconds: 18.4,
    complete: true,
  },
})

const SEARCH_RESULT: MemorySearchResponse = {
  query: "my investors",
  took_ms: 8.4,
  plan: {
    mode: "layer",
    layers: ["investor"],
    terms: [],
    hide_automated: true,
    channel: "all",
    from_filter: "",
    in_filter: "",
  },
  people: [
    {
      parent_id: "p2",
      display_name: "Patrick Lin",
      aliases: ["Pat"],
      title: "Managing Partner",
      company: "Redwood Ventures",
      headline: "Managing Partner at Redwood Ventures",
      location: "Menlo Park, CA",
      school: "Stanford",
      linkedin_url: "https://www.linkedin.com/in/patrick-lin",
      warmth: 3.4,
      relationship_kind: "business_contact",
      labels: ["investor", "lp"],
      tags: ["fintech"],
      summary: "Anchor LP in Fund I",
      snippet_html: "Anchor <mark>LP</mark> in Fund I",
      thread_count: 14,
      two_way_threads: 9,
      last_interaction_at: "2026-12-15T10:00:00Z",
      channels: ["gmail"],
      has_logbook: false,
      logbook_slug: "",
      matching_threads: [],
      score: 42.1,
    },
  ],
  threads: [
    {
      thread_id: "gmail:10",
      channel: "gmail",
      subject: "Fund II commitment & fintech thesis",
      participants: [{ name: "Patrick Lin", address: "patrick@redwood.vc", parent_id: "p2" }],
      snippet: "Excited to double down on Fund II.",
      snippet_html: "Excited to double down on <mark>Fund II</mark>.",
      message_count: 2,
      sent_count: 1,
      is_two_way: true,
      is_automated: false,
      first_at: "2026-12-12T15:00:00Z",
      last_at: "2026-12-12T16:30:00Z",
      gmail_url: "https://mail.google.com/mail/u/0/#all/18aabbccdd",
      score: 31.2,
    },
  ],
}

const PERSON_DETAIL: MemoryPersonDetail = {
  parent_id: "p2",
  display_name: "Patrick Lin",
  aliases: ["Pat"],
  emails: ["patrick@redwood.vc"],
  phones: [],
  linkedin_url: "https://www.linkedin.com/in/patrick-lin",
  public_identifier: "patrick-lin",
  headline: "Managing Partner at Redwood Ventures",
  title: "Managing Partner",
  company: "Redwood Ventures",
  location: "Menlo Park, CA",
  school: "Stanford",
  warmth: 3.4,
  relationship_kind: "business_contact",
  labels: ["investor", "lp"],
  tags: ["fintech"],
  summary: "Anchor LP in Fund I",
  thread_count: 14,
  two_way_threads: 9,
  last_interaction_at: "2026-12-15T10:00:00Z",
  channels: ["gmail"],
  has_logbook: false,
  logbook_slug: "",
  facts: [{ kind: "relationship", text: "Anchor LP in Fund I", event_date: "", source: "deep_context" }],
  threads: [
    {
      thread_id: "gmail:10",
      channel: "gmail",
      subject: "Fund II commitment & fintech thesis",
      participants: [{ name: "Patrick Lin", address: "patrick@redwood.vc", parent_id: "p2" }],
      snippet: "Excited to double down on Fund II.",
      message_count: 2,
      sent_count: 1,
      is_two_way: true,
      is_automated: false,
      first_at: "2026-12-12T15:00:00Z",
      last_at: "2026-12-12T16:30:00Z",
      gmail_url: "https://mail.google.com/mail/u/0/#all/18aabbccdd",
    },
  ],
}

const THREAD_DETAIL: MemoryThreadDetail = {
  thread_id: "gmail:10",
  channel: "gmail",
  subject: "Fund II commitment & fintech thesis",
  participants: [{ name: "Patrick Lin", address: "patrick@redwood.vc", parent_id: "p2" }],
  linked_people: [
    {
      parent_id: "p2",
      display_name: "Patrick Lin",
      warmth: 3.4,
      company: "Redwood Ventures",
      title: "Managing Partner",
    },
  ],
  message_count: 2,
  sent_count: 1,
  is_two_way: true,
  is_automated: false,
  first_at: "2026-12-12T15:00:00Z",
  last_at: "2026-12-12T16:30:00Z",
  snippet: "Excited to double down on Fund II.",
  body_excerpt: "Excited to double down on Fund II.",
  gmail_url: "https://mail.google.com/mail/u/0/#all/18aabbccdd",
  messages: [
    {
      id: "100",
      sender: "Patrick Lin",
      sender_address: "patrick@redwood.vc",
      is_from_me: false,
      sent_at: "2026-12-12T15:00:00Z",
      subject: "Fund II commitment & fintech thesis",
      body: "Excited to double down on Fund II and discuss fintech infrastructure.",
    },
  ],
  truncated: false,
  verbatim_unavailable: null,
}

function respond(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  })
}

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/memory"]}>
        <MemoryPage />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  vi.stubGlobal("matchMedia", (media: string) => ({
    matches: false,
    media,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }))
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe("MemoryPage", () => {
  it("renders the first-time empty state with detected source counts and triggers Build Memory", async () => {
    let status = makeStatus()
    const calls: string[] = []
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        calls.push(`${init?.method ?? "GET"} ${url}`)
        if (url === "/api/memory/build" && init?.method === "POST") {
          status = makeStatus({
            building: true,
            progress: {
              status: "building",
              stage: "people",
              done: 1000,
              total: 23171,
              percent: 12,
              message: "Indexed 1,000 / 23,171 people…",
              started_at: "2026-12-18T16:00:00Z",
              elapsed_seconds: 1.2,
            },
          })
          return Promise.resolve(respond(status, 202))
        }
        return Promise.resolve(respond(status))
      }),
    )

    renderPage()

    expect(await screen.findByText("Build Memory for the first time")).toBeTruthy()
    expect(screen.getByText("23,171 people")).toBeTruthy()
    expect(screen.getByText("838,000 messages")).toBeTruthy()
    expect(screen.getByText("Full Disk Access needed")).toBeTruthy()

    fireEvent.click(screen.getByRole("button", { name: "Build Memory" }))
    expect(await screen.findByText("Indexing people & dossiers")).toBeTruthy()
    expect(screen.getByRole("button", { name: "Stop" })).toBeTruthy()
    expect(calls).toContain("POST /api/memory/build")
  })

  it("shows live building progress and calls Stop when clicked", async () => {
    const calls: string[] = []
    const buildingStatus = makeStatus({
      building: true,
      progress: {
        status: "building",
        stage: "gmail",
        done: 50000,
        total: 215000,
        percent: 42,
        message: "Indexed 50,000 / 215,000 Gmail conversations…",
        started_at: "2026-12-18T16:00:00Z",
        elapsed_seconds: 4.5,
      },
    })
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        calls.push(`${init?.method ?? "GET"} ${url}`)
        if (url === "/api/memory/stop") {
          return Promise.resolve(respond(makeStatus({ building: false })))
        }
        return Promise.resolve(respond(buildingStatus))
      }),
    )

    renderPage()
    expect(await screen.findByText("Indexing Gmail conversations")).toBeTruthy()
    expect(screen.getByText(/42% complete/)).toBeTruthy()

    fireEvent.click(screen.getByRole("button", { name: "Stop" }))
    await waitFor(() => expect(calls).toContain("POST /api/memory/stop"))
  })

  it("renders built search experience and opens Person & Verbatim Thread drawers", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string) => {
        if (url === "/api/memory") return Promise.resolve(respond(BUILT_STATUS))
        if (url.startsWith("/api/memory/search")) return Promise.resolve(respond(SEARCH_RESULT))
        if (url.startsWith("/api/memory/person")) return Promise.resolve(respond(PERSON_DETAIL))
        if (url.startsWith("/api/memory/thread")) return Promise.resolve(respond(THREAD_DETAIL))
        return Promise.resolve(respond({ error: "not found" }, 404))
      }),
    )

    renderPage()

    expect(await screen.findByLabelText("Search Memory")).toBeTruthy()
    expect(screen.getByRole("button", { name: "Update Memory" })).toBeTruthy()
    const personButton = await screen.findByRole("button", { name: /^Patrick Lin/ })
    expect(personButton).toBeTruthy()
    expect(screen.getByText("Fund II commitment & fintech thesis")).toBeTruthy()

    // Click person to open Person Memory Drawer
    fireEvent.click(personButton)
    expect(await screen.findByText("Dossier Facts (1)")).toBeTruthy()
    expect(screen.getByText("patrick@redwood.vc")).toBeTruthy()

    // Click thread inside drawer to open Verbatim Thread Drawer
    const threadButtons = screen.getAllByRole("button", { name: /Fund II commitment & fintech thesis/ })
    const lastButton = threadButtons.at(-1)
    expect(lastButton).toBeTruthy()
    if (lastButton) fireEvent.click(lastButton)

    expect(
      await screen.findByText(/Excited to double down on Fund II and discuss fintech infrastructure/),
    ).toBeTruthy()
    expect(screen.getByRole("link", { name: /Open in Gmail/ })).toBeTruthy()
  })
})
