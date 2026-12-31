import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { EntityNotes, type AuthorWarmthEntry, type EntityNote } from "./EntityNotes"

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function makeNote(overrides: Partial<EntityNote> = {}): EntityNote {
  return {
    id: "note-1",
    entity_type: "company",
    entity_id: "comp-1",
    body: "Default note",
    visibility: "set",
    local_only: false,
    scope: "set-team",
    set_id: "set-team",
    author_id: "auth0|me",
    author_name: "Arthur",
    author_email: "arthur@powerset.co",
    can_edit: true,
    created_at: "2026-12-29T10:00:00Z",
    updated_at: "2026-12-29T10:00:00Z",
    ...overrides,
  }
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  })
}

function parseJsonBody(init: RequestInit | undefined): unknown {
  if (typeof init?.body !== "string") throw new Error("Expected string request body")
  const parsed: unknown = JSON.parse(init.body)
  return parsed
}

function createClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  })
}

function renderNotes(
  props: {
    entityType?: "person" | "company"
    entityId?: string
    entityName?: string
    scope?: string
    authorWarmth?: readonly AuthorWarmthEntry[]
    initialVisibleCount?: number
  } = {},
  client = createClient(),
) {
  const entityType = props.entityType ?? "company"
  const entityId = props.entityId ?? "comp-1"
  const scope = props.scope ?? "set-team"
  const view = render(
    <QueryClientProvider client={client}>
      <EntityNotes
        entityType={entityType}
        entityId={entityId}
        entityName={props.entityName}
        scope={scope}
        authorWarmth={props.authorWarmth}
        initialVisibleCount={props.initialVisibleCount}
      />
    </QueryClientProvider>,
  )
  return { ...view, client }
}

function urlOf(input: string | URL | Request): string {
  if (typeof input === "string") return input
  if (input instanceof URL) return input.toString()
  return input.url
}

describe("EntityNotes", () => {
  it("defaults visibility to Workspace in workspace scope and creates a workspace-visible note", async () => {
    let notes: EntityNote[] = []
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = urlOf(input)
      if (url.startsWith("/api/notes?")) {
        return Promise.resolve(jsonResponse({ notes }))
      }
      if (url === "/api/notes" && init?.method === "POST") {
        const created = makeNote({ id: "note-set-1", body: "Warm intro via board member" })
        notes = [created, ...notes]
        return Promise.resolve(jsonResponse({ note: created }))
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`))
    })

    renderNotes({ entityType: "company", entityId: "comp-1", scope: "set-team" })

    await screen.findByText("No notes yet.")
    const visibilityGroup = screen.getByRole("radiogroup", { name: "Note visibility" })
    const workspaceRadio = within(visibilityGroup).getByRole("radio", { name: "Workspace" })
    const localRadio = within(visibilityGroup).getByRole("radio", { name: "Local only" })
    expect(workspaceRadio.getAttribute("aria-checked")).toBe("true")
    expect(localRadio.getAttribute("aria-checked")).toBe("false")
    expect(screen.getByText("Visible to everyone in this workspace")).toBeTruthy()

    fireEvent.change(screen.getByLabelText("Add a note"), {
      target: { value: "Warm intro via board member" },
    })
    fireEvent.click(screen.getByRole("button", { name: "Add note" }))

    await screen.findByText("Warm intro via board member")
    expect(screen.getAllByText("Workspace").length).toBeGreaterThanOrEqual(2)
    expect(screen.getByText("Arthur")).toBeTruthy()

    const postCall = fetchSpy.mock.calls.find(
      ([req, init]) => urlOf(req) === "/api/notes" && init?.method === "POST",
    )
    expect(postCall).toBeTruthy()
    expect(parseJsonBody(postCall?.[1])).toEqual({
      entity_type: "company",
      entity_id: "comp-1",
      body: "Warm intro via board member",
      scope: "set-team",
      local_only: false,
    })
  })

  it("supports opting into 'Local only' in workspace scope and shows visibility badges and edit ACLs", async () => {
    let notes: EntityNote[] = [
      makeNote({
        id: "remote-1",
        body: "Teammate insight",
        visibility: "set",
        local_only: false,
        author_name: "Jake",
        can_edit: false,
      }),
      makeNote({
        id: "local:1",
        body: "Existing private note",
        visibility: "local",
        local_only: true,
        scope: "local",
        set_id: null,
        can_edit: true,
      }),
    ]
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = urlOf(input)
      if (url.startsWith("/api/notes?")) {
        return Promise.resolve(jsonResponse({ notes }))
      }
      if (url === "/api/notes" && init?.method === "POST") {
        const created = makeNote({
          id: "local:2",
          body: "Private reminder",
          visibility: "local",
          local_only: true,
          scope: "local",
          set_id: null,
        })
        notes = [created, ...notes]
        return Promise.resolve(jsonResponse({ note: created }))
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`))
    })

    renderNotes({ entityType: "person", entityId: "p-1", scope: "set-team" })

    await screen.findByText("Teammate insight")
    expect(screen.getByText("Existing private note")).toBeTruthy()
    expect(screen.getAllByText("Workspace").length).toBeGreaterThanOrEqual(2)
    expect(screen.getAllByText("Local only").length).toBeGreaterThanOrEqual(2)
    // Only the editable note exposes Edit/Delete actions.
    expect(screen.getAllByRole("button", { name: "Edit note" })).toHaveLength(1)
    expect(screen.getAllByRole("button", { name: "Delete note" })).toHaveLength(1)

    const visibilityGroup = screen.getByRole("radiogroup", { name: "Note visibility" })
    const localRadio = within(visibilityGroup).getByRole("radio", { name: "Local only" })
    fireEvent.click(localRadio)
    expect(localRadio.getAttribute("aria-checked")).toBe("true")
    expect(screen.getByText("Only visible on this Mac")).toBeTruthy()

    fireEvent.change(screen.getByLabelText("Add a note"), {
      target: { value: "Private reminder" },
    })
    fireEvent.click(screen.getByRole("button", { name: "Add note" }))

    await screen.findByText("Private reminder")
    const postCall = fetchSpy.mock.calls.find(
      ([req, init]) => urlOf(req) === "/api/notes" && init?.method === "POST",
    )
    expect(parseJsonBody(postCall?.[1])).toEqual({
      entity_type: "person",
      entity_id: "p-1",
      body: "Private reminder",
      scope: "set-team",
      local_only: true,
    })
  })

  it("locks visibility to 'Local only' when scope is 'local'", async () => {
    let notes: EntityNote[] = []
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = urlOf(input)
      if (url.startsWith("/api/notes?")) {
        return Promise.resolve(jsonResponse({ notes }))
      }
      if (url === "/api/notes" && init?.method === "POST") {
        const created = makeNote({
          id: "local:3",
          entity_type: "person",
          entity_id: "p-local",
          body: "Local person note",
          visibility: "local",
          local_only: true,
          scope: "local",
          set_id: null,
        })
        notes = [created]
        return Promise.resolve(jsonResponse({ note: created }))
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`))
    })

    renderNotes({ entityType: "person", entityId: "p-local", scope: "local" })

    await screen.findByText("No notes yet.")
    expect(screen.queryByRole("radiogroup", { name: "Note visibility" })).toBeNull()
    expect(screen.getByText("Only visible on this Mac")).toBeTruthy()

    fireEvent.change(screen.getByLabelText("Add a note"), {
      target: { value: "Local person note" },
    })
    fireEvent.click(screen.getByRole("button", { name: "Add note" }))

    await screen.findByText("Local person note")
    const postCall = fetchSpy.mock.calls.find(
      ([req, init]) => urlOf(req) === "/api/notes" && init?.method === "POST",
    )
    expect(parseJsonBody(postCall?.[1])).toEqual({
      entity_type: "person",
      entity_id: "p-local",
      body: "Local person note",
      scope: "local",
      local_only: true,
    })
  })

  it("supports editing body, switching visibility between Workspace and Local only, and deleting", async () => {
    let notes: EntityNote[] = [
      makeNote({ id: "note-edit-1", body: "Original text", visibility: "set", local_only: false }),
    ]
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = urlOf(input)
      if (url.startsWith("/api/notes?")) {
        return Promise.resolve(jsonResponse({ notes }))
      }
      if (url === "/api/notes/update" && init?.method === "POST") {
        const updated = makeNote({
          id: "note-edit-1",
          body: "Edited text",
          visibility: "local",
          local_only: true,
          scope: "local",
          set_id: null,
          updated_at: "2026-12-29T12:00:00Z",
        })
        notes = [updated]
        return Promise.resolve(jsonResponse({ note: updated }))
      }
      if (url === "/api/notes/delete" && init?.method === "POST") {
        notes = []
        return Promise.resolve(jsonResponse({ ok: true, id: "note-edit-1" }))
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`))
    })

    renderNotes({ entityType: "company", entityId: "comp-1", scope: "set-team" })

    await screen.findByText("Original text")
    fireEvent.click(screen.getByRole("button", { name: "Edit note" }))
    fireEvent.change(screen.getByLabelText("Edit note body"), { target: { value: "Edited text" } })
    const editVisibility = screen.getByRole("radiogroup", { name: "Edit note visibility" })
    fireEvent.click(within(editVisibility).getByRole("radio", { name: "Local only" }))
    fireEvent.click(screen.getByRole("button", { name: "Save" }))

    await screen.findByText("Edited text")
    const updateCall = fetchSpy.mock.calls.find(([req]) => urlOf(req) === "/api/notes/update")
    expect(parseJsonBody(updateCall?.[1])).toEqual({
      id: "note-edit-1",
      body: "Edited text",
      scope: "set-team",
      local_only: true,
    })

    fireEvent.click(screen.getByRole("button", { name: "Delete note" }))
    await screen.findByText("No notes yet.")
    const deleteCall = fetchSpy.mock.calls.find(([req]) => urlOf(req) === "/api/notes/delete")
    expect(parseJsonBody(deleteCall?.[1])).toEqual({
      id: "note-edit-1",
      scope: "set-team",
      local_only: true,
    })
  })

  it("resets the visibility choice when switching workspace or entity", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(() => Promise.resolve(jsonResponse({ notes: [] })))

    const { rerender, client } = renderNotes({ entityType: "company", entityId: "c-1", scope: "set-a" })
    await screen.findByText("No notes yet.")

    const groupA = screen.getByRole("radiogroup", { name: "Note visibility" })
    const localA = within(groupA).getByRole("radio", { name: "Local only" })
    fireEvent.click(localA)
    expect(localA.getAttribute("aria-checked")).toBe("true")

    rerender(
      <QueryClientProvider client={client}>
        <EntityNotes entityType="company" entityId="c-1" scope="set-b" />
      </QueryClientProvider>,
    )
    await screen.findByText("No notes yet.")
    const groupB = screen.getByRole("radiogroup", { name: "Note visibility" })
    expect(within(groupB).getByRole("radio", { name: "Workspace" }).getAttribute("aria-checked")).toBe("true")

    rerender(
      <QueryClientProvider client={client}>
        <EntityNotes entityType="company" entityId="c-1" scope="local" />
      </QueryClientProvider>,
    )
    await screen.findByText("No notes yet.")
    expect(screen.queryByRole("radiogroup", { name: "Note visibility" })).toBeNull()
  })

  it("displays load errors with retry and surfaces mutation errors", async () => {
    let getAttempts = 0
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = urlOf(input)
      if (url.startsWith("/api/notes?")) {
        getAttempts += 1
        if (getAttempts === 1) {
          return Promise.resolve(jsonResponse({ error: "Not a member of this workspace" }, 403))
        }
        return Promise.resolve(jsonResponse({ notes: [] }))
      }
      if (url === "/api/notes" && init?.method === "POST") {
        return Promise.resolve(
          jsonResponse({ error: "Sign in to Powerset to view or save workspace notes." }, 401),
        )
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`))
    })

    renderNotes({ entityType: "company", entityId: "comp-1", scope: "set-team" })

    const alert = await screen.findByRole("alert")
    expect(alert.textContent).toContain("Not a member of this workspace")

    fireEvent.click(screen.getByRole("button", { name: "Retry" }))
    await screen.findByText("No notes yet.")

    fireEvent.change(screen.getByLabelText("Add a note"), { target: { value: "Blocked note" } })
    fireEvent.click(screen.getByRole("button", { name: "Add note" }))

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toContain(
        "Sign in to Powerset to view or save workspace notes.",
      )
    })
  })

  it("shows non-blocking local-first sync indicators when cloud relay is offline and clears on manual sync", async () => {
    let online = false
    vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = urlOf(input)
      if (url.startsWith("/api/notes?")) {
        if (!online) {
          return Promise.resolve(
            jsonResponse({
              notes: [
                makeNote({
                  id: "offline-1",
                  body: "Saved locally while offline",
                  sync_state: "pending_upsert",
                  sync_error: "Cloud notes relay unreachable; saved locally.",
                }),
              ],
              sync_status: "offline",
              sync_error: "Cloud notes relay unreachable; saved locally.",
              pending_sync_count: 1,
            }),
          )
        }
        return Promise.resolve(
          jsonResponse({
            notes: [
              makeNote({
                id: "offline-1",
                body: "Saved locally while offline",
                sync_state: "synced",
                sync_error: null,
              }),
            ],
            sync_status: "synced",
            sync_error: null,
            pending_sync_count: 0,
          }),
        )
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`))
    })

    renderNotes({ entityType: "company", entityId: "comp-1", scope: "set-team" })

    await screen.findByText("Saved locally while offline")
    expect(screen.getByText("Saved locally · cloud sync paused")).toBeTruthy()
    expect(screen.getByText("Pending sync")).toBeTruthy()

    online = true
    fireEvent.click(screen.getByRole("button", { name: "Sync now" }))

    await waitFor(() => {
      expect(screen.queryByText("Saved locally · cloud sync paused")).toBeNull()
      expect(screen.queryByText("Pending sync")).toBeNull()
    })
    expect(screen.getByText("Saved locally while offline")).toBeTruthy()
  })

  it("sorts notes warmest-first by author warmth with recency tiebreaker and matches by name or email", async () => {
    const notes: EntityNote[] = [
      makeNote({
        id: "n-unconnected-newest",
        body: "Unconnected newest note",
        author_id: "auth0|arthur",
        author_name: "Arthur Chen",
        author_email: "arthur@powerset.co",
        created_at: "2026-12-31T12:00:00Z",
        updated_at: "2026-12-31T12:00:00Z",
      }),
      makeNote({
        id: "n-warm-mid",
        body: "Jake knows them well",
        author_id: "auth0|jake",
        author_name: "Jake",
        author_email: "jake@powerset.co",
        created_at: "2026-12-29T10:00:00Z",
        updated_at: "2026-12-29T10:00:00Z",
      }),
      makeNote({
        id: "n-warmest-oldest",
        body: "Jonathan is closest",
        author_id: "auth0|jonathan",
        author_name: "Jonathan Swanson",
        author_email: "jonathan@powerset.co",
        created_at: "2026-12-20T08:00:00Z",
        updated_at: "2026-12-20T08:00:00Z",
      }),
    ]
    vi.spyOn(globalThis, "fetch").mockImplementation(() => Promise.resolve(jsonResponse({ notes })))

    renderNotes({
      entityType: "person",
      entityId: "p-sander",
      scope: "set-team",
      authorWarmth: [
        { operator_id: "op-jon", operator_name: "Jonathan Swanson", warmth: 3.9 },
        { operator_id: "op-jake", operator_name: "Jake Zeller", emails: ["jake@powerset.co"], warmth: 2.1 },
      ],
    })

    await screen.findByText("Jonathan is closest")
    expect(screen.getByText("· Warmest first")).toBeTruthy()
    expect(screen.getByText("3.9")).toBeTruthy()
    expect(screen.getByText("2.1")).toBeTruthy()

    const items = screen.getAllByRole("listitem")
    expect(items.map((item) => item.textContent)).toEqual([
      expect.stringContaining("Jonathan is closest"),
      expect.stringContaining("Jake knows them well"),
      expect.stringContaining("Unconnected newest note"),
    ])
  })

  it("collapses long note lists behind 'Show X more' and 'Show less', and reveals newly created notes", async () => {
    let notes: EntityNote[] = Array.from({ length: 15 }, (_, idx) =>
      makeNote({
        id: `n-${idx + 1}`,
        body: `Note number ${idx + 1}`,
        author_name: idx < 3 ? `Warm Author ${idx + 1}` : "Arthur Chen",
        created_at: `2026-12-${String(25 - idx).padStart(2, "0")}T10:00:00Z`,
        updated_at: `2026-12-${String(25 - idx).padStart(2, "0")}T10:00:00Z`,
      }),
    )
    const authorWarmth: AuthorWarmthEntry[] = [
      { operator_name: "Warm Author 1", warmth: 4.0 },
      { operator_name: "Warm Author 2", warmth: 3.5 },
      { operator_name: "Warm Author 3", warmth: 3.0 },
    ]
    vi.spyOn(globalThis, "fetch").mockImplementation((input, init) => {
      const url = urlOf(input)
      if (url.startsWith("/api/notes?")) {
        return Promise.resolve(jsonResponse({ notes }))
      }
      if (url === "/api/notes" && init?.method === "POST") {
        const created = makeNote({
          id: "n-new-cooler",
          body: "Brand new note from Arthur",
          author_name: "Arthur Chen",
          created_at: "2026-12-31T15:00:00Z",
          updated_at: "2026-12-31T15:00:00Z",
        })
        notes = [created, ...notes]
        return Promise.resolve(jsonResponse({ note: created }))
      }
      return Promise.reject(new Error(`Unexpected request: ${url}`))
    })

    renderNotes({ entityType: "person", entityId: "p-busy", scope: "set-team", authorWarmth })

    await screen.findByText("Note number 1")
    expect(screen.getAllByRole("listitem")).toHaveLength(3)
    expect(screen.getByRole("button", { name: "Show 10 more (12 left)" })).toBeTruthy()
    expect(screen.queryByText("Note number 4")).toBeNull()

    // Adding a note by a cooler author expands enough to keep the newly saved note visible.
    fireEvent.change(screen.getByLabelText("Add a note"), {
      target: { value: "Brand new note from Arthur" },
    })
    fireEvent.click(screen.getByRole("button", { name: "Add note" }))
    await screen.findByText("Brand new note from Arthur")
    expect(screen.getAllByRole("listitem")).toHaveLength(4)

    // Stepping through Show more reveals next batch, then remainder, then Show less collapses back to 3.
    fireEvent.click(screen.getByRole("button", { name: "Show 10 more (12 left)" }))
    expect(screen.getAllByRole("listitem")).toHaveLength(14)
    fireEvent.click(screen.getByRole("button", { name: "Show 2 more notes" }))
    expect(screen.getAllByRole("listitem")).toHaveLength(16)
    expect(screen.queryByRole("button", { name: /Show .* more/ })).toBeNull()

    fireEvent.click(screen.getByRole("button", { name: "Show less" }))
    expect(screen.getAllByRole("listitem")).toHaveLength(3)
  })

  it("clamps long notes inline with Read more/Show less and shows a character counter past 8,000 chars", async () => {
    const longBody = "Line 1\nLine 2\nLine 3\nLine 4\nLine 5 with extra meeting details"
    vi.spyOn(globalThis, "fetch").mockImplementation(() =>
      Promise.resolve(
        jsonResponse({
          notes: [makeNote({ id: "n-long", body: longBody })],
        }),
      ),
    )

    renderNotes({ entityType: "person", entityId: "p-long", scope: "set-team" })

    const paragraph = await screen.findByText(/Line 5 with extra meeting details/)
    expect(paragraph.className).toContain("line-clamp-4")
    fireEvent.click(screen.getByRole("button", { name: "Read more" }))
    expect(paragraph.className).not.toContain("line-clamp-4")
    fireEvent.click(screen.getByRole("button", { name: "Show less" }))
    expect(paragraph.className).toContain("line-clamp-4")

    const textarea = screen.getByLabelText("Add a note")
    expect(textarea.getAttribute("maxlength")).toBe("10000")
    expect(screen.queryByText(/\/ 10,000/)).toBeNull()
    fireEvent.change(textarea, { target: { value: "a".repeat(8500) } })
    expect(screen.getByText("8,500 / 10,000")).toBeTruthy()
  })

  it("opens the searchable, filterable 'View all' modal with unclamped notes and sort switching", async () => {
    const notes: EntityNote[] = [
      makeNote({
        id: "m-1",
        body: "Jonathan diligence memo about Series B",
        author_name: "Jonathan Swanson",
        visibility: "set",
        local_only: false,
        created_at: "2026-12-20T10:00:00Z",
        updated_at: "2026-12-20T10:00:00Z",
      }),
      makeNote({
        id: "m-2",
        body: "Jake intro call takeaway",
        author_name: "Jake Zeller",
        visibility: "set",
        local_only: false,
        created_at: "2026-12-22T10:00:00Z",
        updated_at: "2026-12-22T10:00:00Z",
      }),
      makeNote({
        id: "m-3",
        body: "Arthur private salary reminder",
        author_name: "Arthur Chen",
        visibility: "local",
        local_only: true,
        scope: "local",
        set_id: null,
        created_at: "2026-12-31T10:00:00Z",
        updated_at: "2026-12-31T10:00:00Z",
      }),
      makeNote({
        id: "m-4",
        body: "Amir technical reference check\nLine 2\nLine 3\nLine 4\nLine 5",
        author_name: "Amir",
        visibility: "set",
        local_only: false,
        created_at: "2026-12-25T10:00:00Z",
        updated_at: "2026-12-25T10:00:00Z",
      }),
    ]
    const authorWarmth: AuthorWarmthEntry[] = [
      { operator_name: "Jonathan Swanson", warmth: 3.9 },
      { operator_name: "Jake Zeller", warmth: 2.0 },
    ]
    vi.spyOn(globalThis, "fetch").mockImplementation(() => Promise.resolve(jsonResponse({ notes })))

    renderNotes({
      entityType: "person",
      entityId: "p-modal",
      entityName: "Sander Daniels",
      scope: "set-team",
      authorWarmth,
    })

    await screen.findByText("Jonathan diligence memo about Series B")
    fireEvent.click(screen.getByRole("button", { name: "View all (4)" }))

    const dialog = await screen.findByRole("dialog")
    expect(within(dialog).getByText("Notes · Sander Daniels (4)")).toBeTruthy()
    // Long note inside modal is NOT line-clamped.
    const amirText = within(dialog).getByText(/Amir technical reference check/)
    expect(amirText.className).not.toContain("line-clamp-4")

    // Default modal sort is Warmest (Jonathan first).
    const initialItems = within(dialog).getAllByRole("listitem")
    expect(initialItems[0]?.textContent).toContain("Jonathan diligence memo")

    // Flipping modal sort to Newest moves Arthur's Dec 31 note to the top.
    const sortGroup = within(dialog).getByRole("radiogroup", { name: "Sort notes" })
    fireEvent.click(within(sortGroup).getByRole("radio", { name: "Newest" }))
    expect(within(dialog).getAllByRole("listitem")[0]?.textContent).toContain(
      "Arthur private salary reminder",
    )

    // Filtering by Local only shows only Arthur's private note.
    const visGroup = within(dialog).getByRole("radiogroup", { name: "Filter notes by visibility" })
    fireEvent.click(within(visGroup).getByRole("radio", { name: "Local only" }))
    expect(within(dialog).getAllByRole("listitem")).toHaveLength(1)

    // Back to All + search by author/body narrows to matching note.
    fireEvent.click(within(visGroup).getByRole("radio", { name: "All" }))
    fireEvent.change(within(dialog).getByLabelText("Search notes"), { target: { value: "Series B" } })
    expect(within(dialog).getAllByRole("listitem")).toHaveLength(1)
    expect(within(dialog).getByText("Jonathan diligence memo about Series B")).toBeTruthy()
  })
})
