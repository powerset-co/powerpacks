import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react"
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom"
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { open, options, pick, picked } from "@/testing/select"

import type { LogbookEntry, LogbookMessage } from "@/lib/api/logbook"
import { must } from "@/lib/must"
import {
  DM,
  MESSAGES,
  RESULT,
  THREAD,
  THREAD_PEOPLE,
  monthlyMessages,
  entryDetail,
  logbookStatus,
  savedEntry,
} from "@/testing/logbook-fixture"
import { BASE, DETAIL, PAYLOAD } from "@/testing/people-fixture"
import {
  PERSON_COLUMNS,
  type PeoplePayload,
  type PersonCell,
  type PersonColumn,
  type PersonDetail,
} from "@/types/people"
import {
  deleteOnServer,
  pageResponse,
  resetPeopleServer,
  restoreOnServer,
  writeWorthOnServer,
} from "@/testing/people-server"

import { LogbookReader } from "./logbook/LogbookReader"
import { PeoplePage } from "./PeoplePage"

type Cells = Record<PersonColumn, PersonCell>

// jsdom has no layout, Web Animations, matchMedia or ResizeObserver; the virtualizer reads
// offset sizes. Reduced motion, as in the browser tests: overlays mount and unmount at once.
function stubLayout() {
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", { configurable: true, get: () => 600 })
  Object.defineProperty(HTMLElement.prototype, "offsetWidth", { configurable: true, get: () => 1200 })
  HTMLElement.prototype.animate = vi.fn()
  // The virtualizer scrolls the viewport (a new tab, filter or search starts at the top).
  Element.prototype.scrollTo = vi.fn()
  HTMLElement.prototype.getAnimations = () => []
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
}

/** The saved archive the logbook routes serve; none unless a test saves some. */
let saved: LogbookEntry[] = []
/** The DM's saved messages; a test can swap in a long history. */
let dmMessages: LogbookMessage[] = MESSAGES

/** The saved archive's routes: Casey's entry holds a DM and a Gmail thread. */
function serveSaved(url: string): Response | null {
  if (url.includes("/logbook/entries")) return respond({ entries: saved })
  if (url.includes("/logbook/entry?")) {
    const slug = new URL(url, "http://local").searchParams.get("slug")
    const entry = saved.find((row) => row.slug === slug)
    return entry
      ? respond(entryDetail(entry, [DM, THREAD]))
      : respond({ error: "No saved logbook here." }, 404)
  }
  if (url.includes("/logbook/conversation?")) {
    const path = new URL(url, "http://local").searchParams.get("path")
    return respond(
      path === DM.path
        ? { messages: dmMessages, participants: null }
        : {
            messages: [{ at: "2019-03-01 10:00", sender: "Casey Delta", text: "See you at 7" }],
            participants: THREAD_PEOPLE,
          },
    )
  }
  return null
}

/** The People routes: the payload, one person's detail, a worth write that echoes the post, and the local features. */
function serve(url: string, init?: RequestInit): Promise<Response> {
  const archive = serveSaved(url)
  if (archive) return Promise.resolve(archive)
  if (url.endsWith("/worth")) return Promise.resolve(worthResponse(init))
  if (url.endsWith("/delete")) {
    const sent: unknown = JSON.parse(typeof init?.body === "string" ? init.body : "{}")
    const ids = sent && typeof sent === "object" && "ids" in sent && Array.isArray(sent.ids) ? sent.ids : []
    deleteOnServer(ids.map(String))
    return Promise.resolve(respond({ deleted: ids.length, cloud_sync: "synced" }))
  }
  if (url.endsWith("/unsuppress")) {
    const sent: unknown = JSON.parse(typeof init?.body === "string" ? init.body : "{}")
    const ids = sent && typeof sent === "object" && "ids" in sent && Array.isArray(sent.ids) ? sent.ids : []
    restoreOnServer(ids.map(String))
    return Promise.resolve(respond({ restored: ids.length, cloud_sync: "synced" }))
  }
  if (url.endsWith("/api/features")) return Promise.resolve(respond({ support: false, team: false }))
  if (url.includes("/person?")) return Promise.resolve(respond(DETAIL))
  if (url.endsWith("/logbook")) return Promise.resolve(respond(logbookStatus()))
  if (url.endsWith("/signals"))
    return Promise.resolve(respond({ status: "idle", message: null, plan: null, error: null }))
  if (url.includes("/sets")) return Promise.resolve(respond(SETS))
  if (url.includes("/page?")) return Promise.resolve(pageResponse(url, PAYLOAD))
  return Promise.resolve(respond(PAYLOAD))
}

/** The sets route: one personal set with two members; the share count is the page's yes rows. */
const SETS = {
  sets: [
    {
      set_id: "set-1",
      name: "Personal Connections",
      role: "owner",
      is_personal: true,
      member_count: 2,
      person_count: 40,
      members: [
        {
          name: "Jordan Bravo",
          email: "jordan@example.com",
          role: "owner",
          operator_id: "op-1",
          last_seen_at: "",
        },
        {
          name: "Casey Delta",
          email: "casey@example.com",
          role: "member",
          operator_id: "op-2",
          last_seen_at: "",
        },
      ],
      invited: [],
    },
  ],
  invites: [],
  shared: 2,
}

function respond(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } })
}

/** A worth response echoing what was posted: both Keep and Skip return updated rows. */
function worthResponse(init?: RequestInit): Response {
  const { ids, worth } = sentWorth(init)
  writeWorthOnServer(ids, worth)
  return respond({
    rows: ids.map((parent_id) => ({
      parent_id,
      worth,
      worth_source: "human",
      reason: "human_worth",
      tags: [],
    })),
    cloud_sync: "synced",
  })
}

/** The `ids` and `worth` a worth request carried. */
function sentWorth(init?: RequestInit): { ids: string[]; worth: string } {
  const sent: unknown = JSON.parse(typeof init?.body === "string" ? init.body : "null")
  if (
    !sent ||
    typeof sent !== "object" ||
    !("ids" in sent) ||
    !Array.isArray(sent.ids) ||
    !("worth" in sent) ||
    typeof sent.worth !== "string"
  ) {
    throw new Error("the worth request carried no ids")
  }
  return { ids: sent.ids.map(String), worth: sent.worth }
}

/** Select-all asks the server for every matching id; the rows are checked once it answers. */
async function selectAll(container: HTMLElement) {
  fireEvent.click(must(container.querySelector("[data-select-all]")))
  await waitFor(() =>
    expect(container.querySelector<HTMLInputElement>("[data-select-all]")?.checked).toBe(true),
  )
}

/** Where the router is, for the reader's tests: path and query on a hidden node. */
function Where() {
  const location = useLocation()
  return <output hidden data-at={`${location.pathname}${location.search}`} />
}
const at = () => document.querySelector("[data-at]")?.getAttribute("data-at")

/** The People page and its Logbook reader, routed as App.tsx routes them. */
function renderPage(path = "/people") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Where />
        <Routes>
          <Route path="/people" element={<PeoplePage />}>
            <Route index element={null} />
            <Route path="logbook" element={<LogbookReader />} />
          </Route>
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

beforeEach(() => {
  resetPeopleServer()
  stubLayout()
  sessionStorage.clear()
  saved = []
  dmMessages = MESSAGES
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe("PeoplePage", () => {
  it("opens on All with each decision's total", async () => {
    vi.stubGlobal("fetch", vi.fn(serve))
    const { container } = renderPage()
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(4))
    expect(picked("Decision")).toBe("All · 4")
    open("Decision")
    expect(options()).toEqual(["All · 4", "Keep · 1", "Skip · 3"])
    fireEvent.keyDown(screen.getByRole("option", { name: "All · 4" }), { key: "Escape" })
    // The count shows only once the search or a filter narrows the list.
    expect(must(container.querySelector("[data-count]")).textContent).toBe("")
  })

  it("shows everyone under All, whatever the decision", async () => {
    vi.stubGlobal("fetch", vi.fn(serve))
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    pick("Decision", "All · 4")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(4))
    await waitFor(() => expect(new URLSearchParams(must(at()).split("?")[1]).get("tab")).toBe("all"))
  })

  it("restores filters, sort, person and open sections from the URL after remounting", async () => {
    vi.stubGlobal("fetch", vi.fn(serve))
    const first = renderPage("/people?tab=no")
    await waitFor(() => expect(first.container.querySelectorAll(".row")).toHaveLength(3))
    pick("Relationship", /^Family/)
    fireEvent.change(screen.getByRole("searchbox", { name: "Search people" }), {
      target: { value: "Jordan" },
    })
    // The server answers the search: one row.
    await waitFor(() => expect(first.container.querySelectorAll(".row")).toHaveLength(1))
    fireEvent.click(screen.getByRole("button", { name: /^Interactions/ }))
    fireEvent.click(must(first.container.querySelector(".row")))
    const relationship = await screen.findByRole("button", { name: "Relationship", expanded: false })
    fireEvent.click(relationship)
    const path = must(at())
    const params = new URLSearchParams(path.split("?")[1])
    expect(params.get("person")).toBe("p1")
    expect(params.get("q")).toBe("Jordan")
    expect(params.getAll("filter.relationship_kind")).toEqual(["family"])
    expect(params.get("sort")).toBe("messages")
    expect(params.get("sections")).toContain("relationship")
    first.unmount()

    const second = renderPage(path)
    await screen.findByRole("button", { name: "Relationship", expanded: true })
    await waitFor(() => expect(second.container.querySelectorAll(".row")).toHaveLength(1))
    expect(second.container.querySelector("[data-drawer] h2")?.textContent).toBe("Jordan Bravo")
    expect(screen.getByRole<HTMLInputElement>("searchbox", { name: "Search people" }).value).toBe("Jordan")
    expect(picked("Relationship").startsWith("Family")).toBe(true)
    expect(second.container.querySelector('[data-section="relationship"]')?.getAttribute("data-open")).toBe(
      "true",
    )
    fireEvent.click(must(second.container.querySelector(".row")))
    expect(new URLSearchParams(must(at()).split("?")[1]).has("person")).toBe(false)
  })

  it("keeps the selected tab and all sections closed after refresh", async () => {
    vi.stubGlobal("fetch", vi.fn(serve))
    const { container } = renderPage("/people?tab=no&person=p1&sections=")
    await waitFor(() => expect(picked("Decision").startsWith("Skip")).toBe(true))
    await screen.findByRole("button", { name: "Relationship", expanded: false })
    expect(container.querySelector('[data-section][data-open="true"]')).toBeNull()
  })

  it("hides Share network without the local switch", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) =>
        url.endsWith("/api/features")
          ? Promise.resolve(respond({ support: false, team: false }))
          : serve(url, init),
      ),
    )
    const { container } = renderPage()
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(4))
    expect(screen.getByRole("button", { name: /^Refresh signals/ })).toBeTruthy()
    expect(screen.queryByRole("button", { name: "Share network" })).toBeNull()
  })

  it("puts Refresh signals at the search line's right end, with no Share network button", async () => {
    vi.stubGlobal("fetch", vi.fn(serve))
    const { container } = renderPage()
    await screen.findByRole("button", { name: /^Refresh signals/ })
    const actions = must(container.querySelector<HTMLElement>("[data-bar] > .bar-actions"))
    expect(within(actions).getByRole("button", { name: /^Refresh signals/ })).toBeTruthy()
    expect(screen.queryByRole("button", { name: "Share network" })).toBeNull()
    expect(must(container.querySelector("[data-head]")).querySelector("button")).toBeNull()
  })

  it("selects every matching person and keeps them", async () => {
    const fetch = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith("/worth")) expect(sentWorth(init)).toEqual({ ids: ["p2", "p1", "p3"], worth: "yes" })
      return serve(url, init)
    })
    vi.stubGlobal("fetch", fetch)
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    await selectAll(container)
    const bar = must(container.querySelector<HTMLElement>("[data-action-bar]"))
    expect(within(bar).getByText("3 selected")).toBeTruthy()
    fireEvent.click(within(bar).getByRole("button", { name: "Keep Y" }))
    await waitFor(() => expect(screen.getByText("Kept 3 people.")).toBeTruthy())
    expect(screen.getByText("No one skipped yet.")).toBeTruthy()
    // The slice, every matching id, the one write, then the slice again (the tab's rows follow the write).
    await waitFor(() =>
      expect(
        fetch.mock.calls
          .map(([url]) => url)
          .filter(
            (url) =>
              !url.includes("/logbook") &&
              !url.includes("/sets") &&
              !url.includes("/search/scope") &&
              !url.endsWith("/signals") &&
              !url.endsWith("/api/features"),
          )
          .map((url) => (url.includes("ids=1") ? "ids" : url.includes("/page?") ? "page" : "worth")),
      ).toEqual(["page", "ids", "worth", "page"]),
    )
  })

  it("marks an updating person and disables drawer, bulk and keyboard tag edits", async () => {
    const payload = structuredClone(PAYLOAD)
    const row = must(payload.rows[0])
    row[payload.columns.indexOf("in_progress")] = true
    const fetch = vi.fn((url: string, init?: RequestInit) =>
      url.includes("/page?") ? Promise.resolve(pageResponse(url, payload)) : serve(url, init),
    )
    vi.stubGlobal("fetch", fetch)
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    const updating = must(container.querySelector<HTMLElement>('.row[data-id="p1"]'))
    expect(within(updating).getByText("Updating")).toBeTruthy()
    fireEvent.click(updating)
    const drawer = must(container.querySelector<HTMLElement>("[data-drawer]"))
    expect(within(drawer).getByText("Jordan Bravo is being updated; finish the run first.")).toBeTruthy()
    await selectAll(container)
    const bar = must(container.querySelector<HTMLElement>("[data-action-bar]"))
    expect(within(bar).getByRole<HTMLButtonElement>("button", { name: "Keep Y" }).disabled).toBe(true)
    expect(within(bar).getByRole<HTMLButtonElement>("button", { name: "Skip N" }).disabled).toBe(true)
    expect(within(bar).getByRole<HTMLButtonElement>("button", { name: "Delete D" }).disabled).toBe(true)
    fireEvent.keyDown(document, { key: "y" })
    fireEvent.keyDown(document, { key: "n" })
    expect(fetch.mock.calls.some(([url]) => url.endsWith("/worth"))).toBe(false)
  })

  it("asks in the bar after D, deletes on Enter, and Escape drops the question", async () => {
    const sent: unknown[] = []
    const fetch = vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith("/delete")) {
        sent.push(JSON.parse(typeof init?.body === "string" ? init.body : "{}"))
        return serve(url, init)
      }
      return serve(url, init)
    })
    vi.stubGlobal("fetch", fetch)
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    await selectAll(container)
    fireEvent.keyDown(document.body, { key: "d" })
    const bar = must(container.querySelector<HTMLElement>("[data-action-bar]"))
    expect(bar.classList.contains("confirming")).toBe(true)
    expect(within(bar).getByText("Delete 3 people?")).toBeTruthy()
    expect(container.querySelector(".toast")).toBeNull()
    fireEvent.keyDown(document.body, { key: "Escape" })
    expect(bar.classList.contains("confirming")).toBe(false)
    fireEvent.keyDown(document.body, { key: "Enter" })
    expect(sent).toEqual([])
    fireEvent.click(within(bar).getByRole("button", { name: "Delete D" }))
    // Enter answers it even with a just-clicked checkbox focused.
    const checkbox = must(container.querySelector<HTMLInputElement>(".row input[type=checkbox]"))
    checkbox.focus()
    fireEvent.keyDown(checkbox, { key: "Enter" })
    await waitFor(() =>
      expect(screen.getByText("Deleted and scrubbed 3 people locally and from Powerset cloud.")).toBeTruthy(),
    )
    expect(sent).toEqual([{ ids: ["p2", "p1", "p3"] }])
    expect(container.querySelectorAll(".row")).toHaveLength(0)
  })

  it("offers Skip (N) separately from Delete (D), and lets Show deleted people inspect and restore deleted rows", async () => {
    const worthSent: unknown[] = []
    const deleteSent: unknown[] = []
    const unsuppressSent: unknown[] = []
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        if (url.endsWith("/worth"))
          worthSent.push(JSON.parse(typeof init?.body === "string" ? init.body : "{}"))
        if (url.endsWith("/delete"))
          deleteSent.push(JSON.parse(typeof init?.body === "string" ? init.body : "{}"))
        if (url.endsWith("/unsuppress"))
          unsuppressSent.push(JSON.parse(typeof init?.body === "string" ? init.body : "{}"))
        return serve(url, init)
      }),
    )
    const { container } = renderPage()
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(4))
    const drawer = must(container.querySelector<HTMLElement>("[data-drawer]"))
    // Open Morgan Fox (worth=yes): bar has Keep (Y), Skip (N), Delete (D).
    const morgan = must(
      [...container.querySelectorAll<HTMLElement>(".row")].find((el) =>
        el.textContent.includes("Morgan Fox"),
      ),
    )
    fireEvent.click(morgan)
    expect(drawer.getAttribute("data-open")).toBe("true")
    const bar = must(container.querySelector<HTMLElement>("[data-action-bar]"))
    expect(within(bar).getByRole("button", { name: "Keep Y" })).toBeTruthy()
    expect(within(bar).getByRole("button", { name: "Skip N" })).toBeTruthy()
    expect(within(bar).getByRole("button", { name: "Delete D" })).toBeTruthy()

    // Pressing N skips Morgan Fox reversibly (stays in All/Skip tab, not deleted).
    fireEvent.keyDown(document.body, { key: "n" })
    await waitFor(() =>
      expect(screen.getByText("Skipped 1 person (removed from search and Powerset cloud).")).toBeTruthy(),
    )
    expect(worthSent).toEqual([{ ids: ["p4"], worth: "no" }])
    expect(container.querySelectorAll(".row")).toHaveLength(4)

    // Drawer Decision select offers Keep and Skip (not Delete), with no misleading Family upload copy.
    await screen.findByRole("combobox", { name: "Edit decision" })
    open("Edit decision")
    expect(options()).toEqual(["Keep", "Skip"])
    fireEvent.click(screen.getByRole("option", { name: "Keep" }))
    await waitFor(() => expect(picked("Edit decision")).toBe("Keep"))
    expect(drawer.textContent).not.toContain("kept off the upload")

    // Delete removes Morgan Fox from the default list.
    fireEvent.click(within(bar).getByRole("button", { name: "Delete D" }))
    expect(bar.classList.contains("confirming")).toBe(true)
    fireEvent.click(within(bar).getByRole("button", { name: "Delete ↵" }))
    await waitFor(() =>
      expect(screen.getByText("Deleted and scrubbed 1 person locally and from Powerset cloud.")).toBeTruthy(),
    )
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    expect(drawer.getAttribute("data-open")).toBe("false")
    expect(deleteSent).toEqual([{ ids: ["p4"] }])

    // Enable Show deleted people in Filters popover: shows ONLY deleted rows with Deleted badge & Restore action.
    fireEvent.click(screen.getByRole("button", { name: "Filters" }))
    fireEvent.click(await screen.findByRole("checkbox", { name: "Show deleted people" }))
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(1))
    expect(new URLSearchParams(must(at()).split("?")[1]).getAll("show")).toContain("deleted")
    expect(screen.getByText("1 deleted")).toBeTruthy()
    expect(screen.getByRole("combobox", { name: "Decision" }).hasAttribute("disabled")).toBe(true)
    expect(screen.getByRole("combobox", { name: "Relationship" }).hasAttribute("disabled")).toBe(true)
    const deletedRow = must(container.querySelector<HTMLElement>('.row[data-id="p4"]'))
    expect(deletedRow.getAttribute("data-deleted")).toBe("true")
    expect(within(deletedRow).getByText("Deleted")).toBeTruthy()

    // Select deleted row -> BulkBar shows Restore instead of Keep/Skip/Delete, and 1/2/3 tab shortcuts are ignored.
    fireEvent.click(must(deletedRow.querySelector<HTMLElement>("input[type=checkbox]")))
    const restoreBar = must(container.querySelector<HTMLElement>("[data-action-bar]"))
    fireEvent.keyDown(document.body, { key: "2" })
    expect(new URLSearchParams(must(at()).split("?")[1]).get("tab")).toBe("all")
    expect(within(restoreBar).getByText("1 selected")).toBeTruthy()
    expect(within(restoreBar).getByRole("button", { name: "Restore" })).toBeTruthy()
    expect(within(restoreBar).queryByRole("button", { name: "Keep Y" })).toBeNull()
    fireEvent.click(within(restoreBar).getByRole("button", { name: "Restore" }))
    await waitFor(() =>
      expect(screen.getByText("Restored 1 person locally and in Powerset cloud.")).toBeTruthy(),
    )
    expect(unsuppressSent).toEqual([{ ids: ["p4"] }])
    // After restoring the only deleted person, Show deleted people shows the dedicated empty state & exit button.
    expect(await screen.findByText(/No deleted people\./)).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "Back to active people" }))
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(4))
    expect(screen.getByRole("combobox", { name: "Decision" }).hasAttribute("disabled")).toBe(false)
  })

  it("enables Restore on Select All in Show deleted people even when rows beyond the first slice are unloaded", async () => {
    const manyDeletedIds = Array.from({ length: 201 }, (_, i) => `p-del-${i}`)
    const sampleRow = [...must(PAYLOAD.rows[0])]
    const at = (name: string) => PAYLOAD.columns.indexOf(name)
    sampleRow[at("parent_id")] = "p-del-0"
    sampleRow[at("name")] = "Deleted Contact 0"
    sampleRow[at("worth")] = ""
    sampleRow[at("reason")] = "deleted"
    sampleRow[at("deleted")] = true
    const unsuppressSent: unknown[] = []
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) => {
        if (url.endsWith("/unsuppress")) {
          unsuppressSent.push(JSON.parse(typeof init?.body === "string" ? init.body : "{}"))
          return Promise.resolve(respond({ restored: 201, cloud_sync: "synced" }))
        }
        if (
          url.includes("/page?") &&
          new URL(url, "http://local").searchParams.getAll("show").includes("deleted")
        ) {
          const isIds = new URL(url, "http://local").searchParams.get("ids") === "1"
          return Promise.resolve(
            respond({
              matching: 201,
              totals: { yes: 4 },
              kinds: {},
              columns: PAYLOAD.columns,
              rows: isIds ? [] : [sampleRow],
              ids: isIds ? manyDeletedIds : [],
              hidden: [],
            }),
          )
        }
        return serve(url, init)
      }),
    )
    const { container } = renderPage("/people?tab=all&show=deleted")
    expect(await screen.findByText("Deleted Contact 0")).toBeTruthy()
    await selectAll(container)
    const bar = must(container.querySelector<HTMLElement>("[data-action-bar]"))
    expect(within(bar).getByText("201 selected")).toBeTruthy()
    expect(within(bar).getByRole("button", { name: "Restore" })).toBeTruthy()
    expect(within(bar).queryByRole("button", { name: "Keep Y" })).toBeNull()
    fireEvent.click(within(bar).getByRole("button", { name: "Restore" }))
    await waitFor(() => expect(unsuppressSent).toEqual([{ ids: manyDeletedIds }]))
  })

  it("opens the drawer on a row click and closes it on the next", async () => {
    vi.stubGlobal("fetch", vi.fn(serve))
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    const drawer = must(container.querySelector("[data-drawer]"))
    const row = must(container.querySelector<HTMLElement>(".row"))
    fireEvent.click(row)
    expect(drawer.getAttribute("data-open")).toBe("true")
    expect(container.querySelector("[data-drawer] h2")?.textContent).toBe("Casey Delta")
    fireEvent.click(row)
    expect(drawer.getAttribute("data-open")).toBe("false")
  })

  it("shows the bar for an open person and stays on them after a label", async () => {
    vi.stubGlobal("fetch", vi.fn(serve))
    const scrollTo = vi.fn()
    Element.prototype.scrollTo = scrollTo
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    const names = () => [...container.querySelectorAll(".row .who b")].map((el) => el.textContent)
    const heading = () => container.querySelector("[data-drawer] h2")?.textContent
    const drawer = () => must(container.querySelector<HTMLElement>("[data-drawer]"))
    const bar = () => must(container.querySelector<HTMLElement>("[data-action-bar]"))
    const [first, second, third] = names()
    // Open the middle person: the bar names them, and Use worth is gone.
    fireEvent.click(must(container.querySelectorAll(".row")[1]))
    expect(within(bar()).getByText(second ?? "")).toBeTruthy()
    expect(within(bar()).queryByText(/Use worth/)).toBeNull()
    // Keep moves them out of the tab; the drawer stays on them, the list does not move or advance.
    scrollTo.mockClear()
    fireEvent.click(within(bar()).getByRole("button", { name: "Keep Y" }))
    await waitFor(() => expect(names()).toEqual([first, third]))
    expect(heading()).toBe(second)
    expect(drawer().getAttribute("data-open")).toBe("true")
    expect(within(drawer()).getAllByText("Keep").length).toBeGreaterThan(0)
    expect(scrollTo).not.toHaveBeenCalled()

    // Even after leaving the Skip tab's loaded list, pressing Delete on the bar shows the named confirmation bar.
    fireEvent.click(within(bar()).getByRole("button", { name: "Delete D" }))
    await waitFor(() => expect(bar().classList.contains("confirming")).toBe(true))
    expect(within(bar()).getByText(`Delete ${second}?`)).toBeTruthy()
  })
})

const DONE_TOAST =
  "Saved 12 messages from 3 conversations. Gmail isn't set up on this computer. " +
  "iMessage couldn't be read."

/** The logbook's routes: the POST answers `started`, every later status read answers `after`. */
function serveLogbook(started: Response, after = logbookStatus()) {
  const posts: unknown[] = []
  let posted = false
  const fetch = vi.fn((url: string, init?: RequestInit) => {
    if (!url.endsWith("/logbook")) return serve(url, init)
    if (init?.method !== "POST") return Promise.resolve(respond(posted ? after : logbookStatus()))
    posted = true
    posts.push(JSON.parse(typeof init.body === "string" ? init.body : "null"))
    return Promise.resolve(started)
  })
  return { fetch, posts }
}

const reader = () => document.querySelector<HTMLElement>("[data-logbook]")
const list = (container: HTMLElement) => must(container.querySelector<HTMLElement>(".people-page-list"))

describe("PeoplePage logbook", () => {
  it("has no download in the head: the share button follows the count", async () => {
    vi.stubGlobal("fetch", vi.fn(serve))
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    expect(screen.queryByRole("link", { name: /download/i })).toBeNull()
    expect(screen.queryByRole("button", { name: /download/i })).toBeNull()
  })

  it("opens the reader on what a build saved; Back finds the list, selection and scroll as they were", async () => {
    const done = logbookStatus({ status: "completed", people: ["p1", "p2", "p3"], result: RESULT })
    const route = serveLogbook(
      respond(logbookStatus({ status: "building", people: ["p1", "p2", "p3"] })),
      done,
    )
    vi.stubGlobal("fetch", route.fetch)
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    // A filtered, re-sorted list, scrolled, with everyone selected.
    fireEvent.change(screen.getByRole("searchbox", { name: "Search people" }), { target: { value: "e" } })
    fireEvent.click(screen.getByRole("button", { name: /^Interactions/ }))
    const viewport = must(container.querySelector<HTMLElement>("[data-viewport]"))
    viewport.scrollTop = 120
    await selectAll(container)
    const bar = must(container.querySelector<HTMLElement>("[data-action-bar]"))
    const order = [...container.querySelectorAll(".row .who b")].map((el) => el.textContent)
    fireEvent.click(within(bar).getByRole("button", { name: "Build logbook" }))

    await waitFor(() => expect(within(bar).getByRole("button", { name: "Building logbook…" })).toBeTruthy())
    expect(route.posts).toHaveLength(1)
    expect(
      screen.getByText(/^Building a logbook for 3 people\. Raw Gmail, iMessage and WhatsApp/),
    ).toBeTruthy()

    // Finished: the reader opens on the built entries, the list hidden and inert beneath it.
    await waitFor(() => expect(at()).toBe("/people/logbook?entry=casey-delta-p2&entry=family"), {
      timeout: 3000,
    })
    expect(screen.getByText(DONE_TOAST)).toBeTruthy()
    expect(reader()).toBeTruthy()
    expect(list(container).inert).toBe(true)
    expect(container.querySelector("[data-reading]")).toBeTruthy()
    // Keys the list would act on do nothing while reading.
    fireEvent.keyDown(document.body, { key: "y" })
    fireEvent.keyDown(document.body, { key: "Escape" })
    await waitFor(() => expect(at()?.split("?")[0]).toBe("/people"))
    expect(route.fetch.mock.calls.filter(([url]) => url.endsWith("/worth"))).toHaveLength(0)

    // Escape went Back: the same nodes, filters, sort, selection and scroll.
    expect(reader()).toBeNull()
    expect(list(container).inert).toBe(false)
    expect(container.querySelector<HTMLElement>("[data-viewport]")).toBe(viewport)
    expect(viewport.scrollTop).toBe(120)
    expect(screen.getByRole<HTMLInputElement>("searchbox", { name: "Search people" }).value).toBe("e")
    expect([...container.querySelectorAll(".row .who b")].map((el) => el.textContent)).toEqual(order)
    expect(within(bar).getByText("3 selected")).toBeTruthy()
  })

  it("views a saved logbook from the drawer and Back returns to the open drawer", async () => {
    saved = [savedEntry()]
    vi.stubGlobal("fetch", vi.fn(serve))
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    fireEvent.click(must(container.querySelector<HTMLElement>(".row")))
    const drawer = must(container.querySelector<HTMLElement>("[data-drawer]"))
    const view = within(drawer).getByRole("button", { name: "View logbook" })
    view.focus()
    fireEvent.click(view)

    await waitFor(() => expect(at()).toBe("/people/logbook?entry=casey-delta-p2"))
    // The most recent conversation opens; its text renders as text, never as markup.
    const pane = await waitFor(() => must(document.querySelector<HTMLElement>("[data-messages]")))
    await waitFor(() => expect(within(pane).getByText("<b>hi</b> <img src=x onerror=alert(1)>")).toBeTruthy())
    expect(pane.querySelector("img, b:not(.logbook-msg-sender)")).toBeNull()
    expect(within(pane).getByText("second line\nthird line", { normalizer: (text) => text })).toBeTruthy()
    expect(within(pane).getByText("You")).toBeTruthy()
    expect(within(pane).getByText("No text")).toBeTruthy()

    fireEvent.click(screen.getByRole("button", { name: "People" }))
    await waitFor(() => expect(at()?.split("?")[0]).toBe("/people"))
    expect(drawer.getAttribute("data-open")).toBe("true")
    expect(container.querySelector("[data-drawer] h2")?.textContent).toBe("Casey Delta")
    expect(document.activeElement).toBe(view)
  })

  it("offers one logbook action: View once saved, Build otherwise, on the bar only for a selection", async () => {
    saved = [savedEntry()]
    vi.stubGlobal("fetch", vi.fn(serve))
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    const rows = () => [...container.querySelectorAll<HTMLElement>(".row")]
    const row = (name: string) => must(rows().find((each) => each.textContent.includes(name)))
    const checkbox = (name: string) => must(row(name).querySelector<HTMLElement>("input[type=checkbox]"))
    const drawer = must(container.querySelector<HTMLElement>("[data-drawer]"))
    const bar = () => must(container.querySelector<HTMLElement>("[data-action-bar]"))
    const logbookButtons = (scope: HTMLElement) =>
      within(scope)
        .queryAllByRole("button")
        .map((button) => button.getAttribute("aria-label") ?? button.textContent)
        .filter((text) => /logbook/i.test(text))

    // The open person: the drawer holds their one action; the bar holds none.
    fireEvent.click(row("Casey Delta"))
    await waitFor(() => expect(within(drawer).getByRole("button", { name: "View logbook" })).toBeTruthy())
    expect(logbookButtons(drawer)).toEqual(["View logbook"])
    expect(logbookButtons(bar())).toEqual([])
    fireEvent.click(row("Riley Echo"))
    await waitFor(() => expect(logbookButtons(drawer)).toEqual(["Build logbook"]))
    fireEvent.click(row("Riley Echo"))

    // A selection: View when everyone has one, else Build, never both.
    fireEvent.click(checkbox("Casey Delta"))
    expect(logbookButtons(bar())).toEqual(["View logbook"])
    fireEvent.click(checkbox("Riley Echo"))
    expect(logbookButtons(bar())).toEqual(["Build logbook"])
    fireEvent.click(checkbox("Riley Echo"))
    fireEvent.click(within(bar()).getByRole("button", { name: "View logbook" }))
    await waitFor(() => expect(at()).toBe("/people/logbook?entry=casey-delta-p2"))
  })

  it("refreshes the person being read and keeps the reader's scope and Back", async () => {
    saved = [savedEntry()]
    const done = logbookStatus({ status: "completed", people: ["p2"], result: RESULT })
    const route = serveLogbook(respond(done), done)
    vi.stubGlobal("fetch", route.fetch)
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    fireEvent.click(must(container.querySelector<HTMLElement>(".row")))
    fireEvent.click(await screen.findByRole("button", { name: "View logbook" }))
    await waitFor(() => expect(at()).toBe("/people/logbook?entry=casey-delta-p2"))

    fireEvent.click(await screen.findByRole("button", { name: "Refresh logbook" }))
    await waitFor(() => expect(at()).toBe("/people/logbook?entry=casey-delta-p2&entry=family"))
    expect(route.posts).toEqual([{ people: ["p2"] }])
    // The refreshed scope replaced the reader's entry: Back still leads to People.
    fireEvent.click(screen.getByRole("button", { name: "People" }))
    await waitFor(() => expect(at()?.split("?")[0]).toBe("/people"))
  })

  it("still lists People when the saved logbooks can't be read, and says so instead of claiming none", async () => {
    saved = [savedEntry()]
    let failing = true
    vi.stubGlobal(
      "fetch",
      vi.fn((url: string, init?: RequestInit) =>
        failing && url.includes("/logbook/entries")
          ? Promise.resolve(respond({ error: "boom" }, 500))
          : serve(url, init),
      ),
    )
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    const notice = await waitFor(() => must(container.querySelector<HTMLElement>("[data-logbook-unread]")))
    expect(notice.textContent).toContain("Couldn't read saved logbooks.")

    failing = false
    fireEvent.click(within(notice).getByRole("button", { name: "Retry" }))
    await waitFor(() => expect(container.querySelector("[data-logbook-unread]")).toBeNull())
  })

  it("reads a saved logbook on a fresh load and shows exactly the conversation picked", async () => {
    saved = [
      savedEntry({ channels: ["gmail", "whatsapp"] }),
      savedEntry({ slug: "family", name: "Family", kind: "group", parent_id: null }),
    ]
    const fetch = vi.fn(serve)
    vi.stubGlobal("fetch", fetch)
    renderPage("/people/logbook?entry=casey-delta-p2")

    const nav = await screen.findByRole("navigation", { name: "Saved logbooks" })
    const dm = await within(nav).findByRole("button", { name: /WhatsApp direct messages/ })
    await waitFor(() => expect(dm.getAttribute("aria-current")).toBe("true"))
    const pane = () => must(document.querySelector<HTMLElement>("[data-conversation]"))
    // Whose logbook, which channel's conversation, and its body.
    expect(within(pane()).getByRole("heading", { name: "WhatsApp direct messages" })).toBeTruthy()
    expect(within(pane()).getByText("Casey Delta", { selector: ".logbook-eyebrow-name" })).toBeTruthy()
    expect(within(pane()).getByRole("img", { name: "WhatsApp" })).toBeTruthy()
    await within(pane()).findByText("<b>hi</b> <img src=x onerror=alert(1)>")
    // A direct message names no Senders line: its title already says who.
    expect(pane().querySelector("[data-participants]")).toBeNull()
    expect(within(nav).queryByText("Family")).toBeNull()

    // The thread: its title, Gmail, the mail store's people by role, and no trace of the DM.
    fireEvent.click(within(nav).getByRole("button", { name: /Dinner plans/ }))
    expect(within(pane()).getByRole("heading", { name: "Dinner plans" })).toBeTruthy()
    expect(within(pane()).getByRole("img", { name: "Gmail" })).toBeTruthy()
    expect(within(pane()).queryByText("<b>hi</b> <img src=x onerror=alert(1)>")).toBeNull()
    await within(pane()).findByText("See you at 7")
    const people = must(pane().querySelector<HTMLElement>("[data-participants]"))
    expect([...people.querySelectorAll("div")].map((line) => line.textContent)).toEqual([
      "FromCasey Delta <casey@example.com>",
      "ToCasey Delta <casey@example.com>, Jordan Bravo <jordan@example.com>",
      "CcRiley Echo <riley@example.com>",
    ])
    expect(
      within(nav)
        .getByRole("button", { name: /Dinner plans/ })
        .getAttribute("aria-current"),
    ).toBe("true")
    expect(dm.getAttribute("aria-current")).toBeNull()
    expect(new URLSearchParams((at() ?? "").split("?")[1]).get("conversation")).toBe(THREAD.path)
    // No build ran and nothing was posted to read it.
    expect(fetch.mock.calls.filter(([, init]) => init?.method === "POST")).toHaveLength(0)

    // The rail's filter: by name, and by channel.
    const filter = screen.getByRole("searchbox", { name: "Filter conversations" })
    fireEvent.change(filter, { target: { value: "dinner" } })
    expect(within(nav).queryByRole("button", { name: /WhatsApp direct messages/ })).toBeNull()
    expect(within(nav).getByText("1 of 2 conversations")).toBeTruthy()
    fireEvent.change(filter, { target: { value: "" } })
    fireEvent.click(
      within(screen.getByRole("group", { name: "Channels" })).getByRole("button", { name: "WhatsApp" }),
    )
    expect(within(nav).queryByRole("button", { name: /Dinner plans/ })).toBeNull()
    expect(within(nav).getByRole("button", { name: /WhatsApp direct messages/ })).toBeTruthy()

    // All logbooks starts fresh on the wider scope: the group shows.
    fireEvent.click(screen.getByRole("link", { name: "All logbooks" }))
    await waitFor(() => expect(at()).toBe("/people/logbook"))
    expect(
      await within(await screen.findByRole("navigation", { name: "Saved logbooks" })).findByText("Family"),
    ).toBeTruthy()

    fireEvent.click(screen.getByRole("button", { name: "People" }))
    await waitFor(() => expect(at()?.split("?")[0]).toBe("/people"))
  })

  it("jumps by month on the timeline and marks the month scrolled into view", async () => {
    // Rows measure 40px; the viewport really scrolls when the virtualizer asks it to.
    Object.defineProperty(HTMLElement.prototype, "offsetHeight", { configurable: true, get: () => 40 })
    Object.defineProperty(HTMLElement.prototype, "scrollHeight", { configurable: true, get: () => 100_000 })
    Element.prototype.scrollTo = function (this: Element, options?: ScrollToOptions | number) {
      if (typeof options !== "object") return
      this.scrollTop = options.top ?? this.scrollTop
      this.dispatchEvent(new Event("scroll"))
    }
    try {
      saved = [savedEntry()]
      dmMessages = monthlyMessages(2023, 24)
      vi.stubGlobal("fetch", vi.fn(serve))
      renderPage("/people/logbook?entry=casey-delta-p2")
      const timeline = await screen.findByRole("navigation", { name: "Timeline" })
      const viewport = must(document.querySelector<HTMLElement>("[data-messages]"))
      const month = (name: string) => within(timeline).getByRole("button", { name: new RegExp(`^${name},`) })
      // The day line at the top of the view: the mounted row whose offset is the scroll position.
      const topDay = () =>
        [...viewport.querySelectorAll<HTMLElement>("[data-index]")].find(
          (row) => row.style.transform === `translateY(${viewport.scrollTop}px)`,
        )?.textContent
      expect(
        within(timeline)
          .getAllByRole("heading")
          .map((year) => year.textContent),
      ).toEqual(["2023", "2024"])
      expect(within(timeline).getAllByRole("button", { name: /messages$/ })).toHaveLength(24)
      expect(month("Jan 2023").getAttribute("aria-current")).toBe("true")

      fireEvent.click(month("Mar 2024"))
      await waitFor(() => expect(topDay()).toBe("Fri, Mar 1, 2024"))
      expect(month("Mar 2024").getAttribute("aria-current")).toBe("true")
      expect(within(viewport).getByText("Hello 2024-03")).toBeTruthy()
      const march = viewport.scrollTop

      pick("Jump to month", "Jun 2023", timeline)
      await waitFor(() => expect(topDay()).toBe("Thu, Jun 1, 2023"))
      expect(month("Jun 2023").getAttribute("aria-current")).toBe("true")

      fireEvent.click(within(timeline).getByRole("button", { name: "Oldest" }))
      await waitFor(() => expect(viewport.scrollTop).toBe(0))
      await waitFor(() => expect(month("Jan 2023").getAttribute("aria-current")).toBe("true"))

      // Scrolling by hand back into March marks March.
      viewport.scrollTop = march + 20
      fireEvent.scroll(viewport)
      await waitFor(() => expect(month("Mar 2024").getAttribute("aria-current")).toBe("true"))
    } finally {
      Reflect.deleteProperty(HTMLElement.prototype, "scrollHeight")
    }
  })

  it("restores the selected email from its URL", async () => {
    vi.stubGlobal("fetch", vi.fn(serve))
    saved = [savedEntry({ channels: ["gmail", "whatsapp"] })]
    renderPage(`/people/logbook?entry=casey-delta-p2&conversation=${encodeURIComponent(THREAD.path)}`)
    expect(await screen.findByText("See you at 7")).toBeTruthy()
    expect(document.querySelector("[data-conversation]")?.getAttribute("data-conversation")).toBe(THREAD.path)
    expect(screen.queryByText("<b>hi</b> <img src=x onerror=alert(1)>")).toBeNull()
  })

  it("says when the named logbooks are not saved", async () => {
    vi.stubGlobal("fetch", vi.fn(serve))
    renderPage("/people/logbook?entry=gone-1234")
    expect(await screen.findByText("These logbooks aren't saved on this computer.")).toBeTruthy()
    fireEvent.click(screen.getByRole("link", { name: "All logbooks" }))
    expect(await screen.findByText("No saved logbooks yet. Build one from People.")).toBeTruthy()
  })

  it("builds the open person's logbook from the drawer and keeps it open", async () => {
    const done = logbookStatus({ status: "completed", people: ["p2"], result: RESULT })
    const route = serveLogbook(respond(done), done)
    vi.stubGlobal("fetch", route.fetch)
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    fireEvent.click(must(container.querySelector<HTMLElement>(".row")))
    const drawer = must(container.querySelector<HTMLElement>("[data-drawer]"))
    fireEvent.click(within(drawer).getByRole("button", { name: "Build logbook" }))

    await waitFor(() => expect(screen.getByText(DONE_TOAST)).toBeTruthy())
    expect(route.posts).toEqual([{ people: ["p2"] }])
    await waitFor(() => expect(at()).toBe("/people/logbook?entry=casey-delta-p2&entry=family"))
    expect(drawer.getAttribute("data-open")).toBe("true")
    expect(container.querySelector("[data-drawer] h2")?.textContent).toBe("Casey Delta")
  })

  it("stays on People when a build saved nothing", async () => {
    const empty = { ...RESULT, entries: [], messages: 0, files: 0 }
    const done = logbookStatus({ status: "completed", people: ["p2"], result: empty })
    vi.stubGlobal("fetch", serveLogbook(respond(done), done).fetch)
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    fireEvent.click(must(container.querySelector<HTMLElement>(".row")))
    fireEvent.click(
      within(must(container.querySelector<HTMLElement>("[data-drawer]"))).getByRole("button", {
        name: "Build logbook",
      }),
    )
    await waitFor(() => expect(screen.getByText(/^No messages found on this computer\./)).toBeTruthy())
    expect(at()?.split("?")[0]).toBe("/people")
  })

  it("says why a build was refused and keeps the selection", async () => {
    const refused = new Response(JSON.stringify({ error: "A logbook is already being built." }), {
      status: 409,
    })
    vi.stubGlobal("fetch", serveLogbook(refused).fetch)
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    await selectAll(container)
    const bar = must(container.querySelector<HTMLElement>("[data-action-bar]"))
    fireEvent.click(within(bar).getByRole("button", { name: "Build logbook" }))

    await waitFor(() =>
      expect(screen.getByText("Couldn't build the logbook. A logbook is already being built.")).toBeTruthy(),
    )
    expect(within(bar).getByText("3 selected")).toBeTruthy()
    expect(within(bar).getByRole("button", { name: "Build logbook" }).hasAttribute("disabled")).toBe(false)
  })

  it("reports a build that failed while it ran", async () => {
    const failed = logbookStatus({ status: "failed", people: ["p2"], error: "disk full" })
    vi.stubGlobal("fetch", serveLogbook(respond(failed), failed).fetch)
    const { container } = renderPage("/people?tab=no")
    await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(3))
    fireEvent.click(must(container.querySelector<HTMLElement>(".row")))
    const drawer = must(container.querySelector<HTMLElement>("[data-drawer]"))
    fireEvent.click(within(drawer).getByRole("button", { name: "Build logbook" }))

    await waitFor(() => expect(screen.getByText("Couldn't build the logbook. disk full")).toBeTruthy())
    expect(drawer.getAttribute("data-open")).toBe("true")
    expect(at()?.split("?")[0]).toBe("/people")
  })
})

it("changes the call from the Decision heading without opening the section", async () => {
  let sent: unknown = null
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith("/worth")) {
        if (typeof init?.body !== "string") throw new Error("Expected JSON body")
        sent = JSON.parse(init.body)
      }
      return serve(url, init)
    }),
  )
  const { container } = renderPage("/people?person=p1&sections=")
  await screen.findByRole("combobox", { name: "Edit decision" })
  pick("Edit decision", "Keep")
  await waitFor(() => expect(sent).toEqual({ ids: ["p1"], worth: "yes" }))
  await waitFor(() => expect(picked("Edit decision")).toBe("Keep"))
  const section = must(container.querySelector<HTMLElement>('[data-section="decision"]'))
  expect(section.getAttribute("data-open")).toBe("false")
  expect(within(section).getByRole("button", { name: "Decision" }).getAttribute("aria-expanded")).toBe(
    "false",
  )
})

it("saves a human relationship from the profile and refreshes its source", async () => {
  let changed = false
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      if (url.endsWith("/relationship")) {
        if (typeof init?.body !== "string") throw new Error("Expected JSON body")
        expect(JSON.parse(init.body)).toEqual({ parent_id: "p1", relationship_kind: "friend" })
        changed = true
        return Promise.resolve(
          respond({
            rows: [{ parent_id: "p1", relationship_kind: "friend", flag: "", reason: "worth_yes" }],
          }),
        )
      }
      if (url.includes("/person?"))
        return Promise.resolve(
          respond({ ...DETAIL, relationship_kind_source: changed ? "human" : "machine" }),
        )
      return serve(url, init)
    }),
  )
  renderPage("/people?person=p1&sections=relationship")
  await screen.findByRole("combobox", { name: "Edit relationship" })
  pick("Edit relationship", "Friend")
  await screen.findByText("Your choice · kept on refresh")
  expect(changed).toBe(true)
})

it("hides LinkedIn-only people until the Filters menu shows them, and keeps that in the URL", async () => {
  const people: Partial<Cells>[] = [
    {
      parent_id: "li:7001",
      name: "Morgan Example",
      channels: ["linkedin"],
      linkedin_only: true,
      reason: "unjudged",
    },
    {
      parent_id: "p1",
      name: "Jordan Bravo",
      channels: ["gmail"],
      interactions: 40,
      worth: "no",
      reason: "worth_no",
    },
  ]
  const payload: PeoplePayload = {
    counts: { total: 2, upload: 0, private: 2 },
    columns: [...PERSON_COLUMNS],
    rows: people.map((person) => PERSON_COLUMNS.map((column) => ({ ...BASE, ...person })[column])),
  }
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) =>
      url.includes("/page?") ? Promise.resolve(pageResponse(url, payload)) : serve(url, init),
    ),
  )
  const { container } = renderPage()
  await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(1))
  expect(container.querySelector(".row")?.textContent).toContain("Jordan Bravo")
  expect(screen.getByRole("button", { name: "Filters" }).textContent).toContain("Filters · 1")
  fireEvent.click(screen.getByRole("button", { name: "Filters" }))
  fireEvent.click(await screen.findByRole("checkbox", { name: "Hide LinkedIn-only people" }))
  await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(2))
  expect(screen.getByRole("button", { name: "Filters" }).textContent).toBe("Filters")
  expect(new URLSearchParams(must(at()).split("?")[1]).getAll("show")).toEqual(["linkedin_only"])
})

it("hides LinkedIn-only people when checked even if nobody is left, and shows it unchecked while it hides no one", async () => {
  const people: Partial<Cells>[] = [
    {
      parent_id: "li:7001",
      name: "Morgan Example",
      channels: ["linkedin"],
      linkedin_only: true,
      reason: "unjudged",
    },
    {
      parent_id: "li:7002",
      name: "Riley Example",
      channels: ["linkedin"],
      linkedin_only: true,
      reason: "unjudged",
    },
  ]
  const payload: PeoplePayload = {
    counts: { total: 2, upload: 0, private: 2 },
    columns: [...PERSON_COLUMNS],
    rows: people.map((person) => PERSON_COLUMNS.map((column) => ({ ...BASE, ...person })[column])),
  }
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) =>
      url.includes("/page?") ? Promise.resolve(pageResponse(url, payload)) : serve(url, init),
    ),
  )
  const { container } = renderPage()
  // Everyone is LinkedIn-only: left alone the hide steps aside, and the menu says it is off.
  await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(2))
  expect(screen.getByRole("button", { name: "Filters" }).textContent).toBe("Filters")
  fireEvent.click(screen.getByRole("button", { name: "Filters" }))
  const box = await screen.findByRole("checkbox", { name: "Hide LinkedIn-only people" })
  expect(box.getAttribute("aria-checked")).toBe("false")
  fireEvent.click(box)
  await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(0))
  expect(screen.getByRole("button", { name: "Filters" }).textContent).toContain("Filters · 1")
  expect(new URLSearchParams(must(at()).split("?")[1]).getAll("hide")).toEqual(["linkedin_only"])
  fireEvent.click(await screen.findByRole("button", { name: "Clear filters" }))
  await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(2))
})

it("keeps human edits and leaves out message actions for a LinkedIn-only person", async () => {
  // A LinkedIn import with no messages, no labels and no facts, beside a family with messages.
  const people: Partial<Cells>[] = [
    {
      parent_id: "li:7001",
      public_identifier: "synthetic-7001",
      name: "Morgan Example",
      title: "Engineer",
      company: "Example Labs",
      location: "San Francisco",
      channels: ["linkedin"],
      linkedin_only: true,
      reason: "unjudged",
    },
    {
      parent_id: "p1",
      name: "Jordan Bravo",
      channels: ["gmail", "linkedin"],
      interactions: 40,
      recency_days: 30,
      worth: "no",
      warmth: 2.5,
      relationship_kind: "family",
      reason: "worth_no",
    },
  ]
  const payload: PeoplePayload = {
    counts: { total: 2, upload: 0, private: 2 },
    columns: [...PERSON_COLUMNS],
    rows: people.map((person) => {
      const cells: Cells = { ...BASE, ...person }
      return PERSON_COLUMNS.map((column) => cells[column])
    }),
  }
  const sourceOnly: PersonDetail = {
    ...DETAIL,
    parent_id: "li:7001",
    linkedin_url: "https://www.linkedin.com/in/synthetic-7001",
    headline: "",
    relationship_kind_source: "",
    probabilities: {},
    relationship_to_owner: "",
    summary: "Builds things.",
    experiences: ["Engineer @ Example Labs, 2020-present"],
    education: ["BS, CS — State"],
    events: [],
    topics: [],
    employers: [],
    location: "San Francisco",
  }
  const sent: unknown[] = []
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      if (url.includes("/page?")) return Promise.resolve(pageResponse(url, payload))
      if (url.includes("/person?"))
        return Promise.resolve(respond(url.includes("li%3A7001") ? sourceOnly : DETAIL))
      if (url.endsWith("/worth") || url.endsWith("/relationship")) {
        if (typeof init?.body !== "string") throw new Error("Expected JSON body")
        sent.push(JSON.parse(init.body))
      }
      if (url.endsWith("/worth")) return Promise.resolve(worthResponse(init))
      if (url.endsWith("/relationship")) {
        return Promise.resolve(
          respond({
            rows: [{ parent_id: "li:7001", relationship_kind: "colleague", flag: "", reason: "worth_yes" }],
          }),
        )
      }
      return serve(url, init)
    }),
  )
  const { container } = renderPage("/people?sections=relationship&show=linkedin_only")
  await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(2))
  const row = (name: string) =>
    must([...container.querySelectorAll<HTMLElement>(".row")].find((each) => each.textContent.includes(name)))
  const drawer = must(container.querySelector<HTMLElement>("[data-drawer]"))
  const bar = () => must(container.querySelector<HTMLElement>("[data-action-bar]"))
  const messageActions = (scope: HTMLElement) =>
    within(scope)
      .queryAllByRole("button")
      .map((button) => button.textContent)
      .filter((text) => /logbook|Refresh signals/.test(text))

  // The LinkedIn-only person: the profile alone; no decision, signals, logbook or relationship.
  fireEvent.click(row("Morgan Example"))
  await within(drawer).findByRole("button", { name: "Rename" })
  expect(within(drawer).queryByRole("combobox", { name: "Edit decision" })).toBeNull()
  expect(messageActions(drawer)).toEqual([])
  expect(drawer.querySelector('[data-section="confidence"]')).toBeNull()
  expect(drawer.querySelector('[data-section="timeline"]')).toBeNull()
  expect(drawer.querySelector('[data-section="relationship"]')).toBeNull()
  expect(within(drawer).queryByRole("combobox", { name: "Edit relationship" })).toBeNull()
  expect(drawer.querySelector(".profile")?.textContent).toContain("Builds things.")
  expect([...drawer.querySelectorAll(".profile .fact-list li")].map((li) => li.textContent)).toEqual([
    "Engineer @ Example Labs, 2020-present",
    "BS, CS — State",
  ])
  expect(sent).toEqual([])

  // The family with messages keeps both.
  fireEvent.click(row("Jordan Bravo"))
  await waitFor(() => expect(messageActions(drawer)).toEqual(["Refresh signals", "Build logbook"]))
  fireEvent.click(row("Jordan Bravo"))

  // A selection of LinkedIn-only people has no signals or logbook; one with messages refreshes
  // only its people with messages. Nothing selected refreshes All.
  const head = must(container.querySelector<HTMLElement>("[data-bar] > .bar-actions"))
  expect(messageActions(head)).toEqual(["Refresh signals All"])
  fireEvent.click(must(row("Morgan Example").querySelector<HTMLElement>("input[type=checkbox]")))
  expect(messageActions(bar())).toEqual([])
  expect(messageActions(head)).toEqual([])
  expect(within(bar()).getByRole("button", { name: /^Keep/ })).toBeTruthy()
  fireEvent.click(must(row("Jordan Bravo").querySelector<HTMLElement>("input[type=checkbox]")))
  expect(messageActions(bar())).toEqual(["Build logbook"])
  expect(messageActions(head)).toEqual(["Refresh signals 1 selected"])
})

it("renders hydrated work experience, about, and education consistently in the local People drawer", async () => {
  const hydratedDetail: PersonDetail = {
    ...DETAIL,
    hydrated_context: {
      name: "Jordan Bravo",
      headline: "VP Engineering at Example Health",
      summary: "Built distributed systems and robotics orgs.",
      positions: [
        {
          title: "VP Engineering",
          company_name: "Example Health",
          company_headcount: 900,
          company_stage: "SERIES_D",
          is_current: true,
          start_date: "2026-03-01",
        },
        {
          title: "CTO",
          company_name: "Example Robotics",
          is_current: false,
          start_date: "2020-12-01",
          end_date: "2023-06-01",
        },
      ],
      education: [
        {
          school_name: "State University",
          degree: "MS",
          field_of_study: "Computer Science",
          start_year: 2001,
          end_year: 2002,
        },
      ],
    },
  }
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      if (url.includes("/person?")) return Promise.resolve(respond(hydratedDetail))
      return serve(url, init)
    }),
  )

  const { container } = renderPage("/people")
  await waitFor(() => expect(container.querySelectorAll(".row").length).toBeGreaterThan(0))
  const jordan = must(
    [...container.querySelectorAll<HTMLElement>(".row")].find((r) => r.textContent.includes("Jordan Bravo")),
  )
  fireEvent.click(jordan)

  const drawer = must(container.querySelector<HTMLElement>("[data-drawer]"))
  expect(await within(drawer).findByText("Work experience")).toBeTruthy()
  expect(within(drawer).getByText("VP Engineering")).toBeTruthy()
  expect(within(drawer).getByText("Example Robotics")).toBeTruthy()
  expect(within(drawer).getByText(/900 people · Series D/)).toBeTruthy()
  expect(within(drawer).getByText("Built distributed systems and robotics orgs.")).toBeTruthy()
  expect(within(drawer).getByText("State University")).toBeTruthy()
})

it("keeps the full-width People header and ScopePicker mounted when switching to a cloud set", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init?: RequestInit) => {
      if (url === "/api/search/scope") {
        return Promise.resolve(
          respond({
            sets: [
              {
                set_id: "set-team",
                name: "Team Network",
                is_personal: false,
                owned: false,
                person_count: 1200,
              },
            ],
            local_db: "/idx/local-search.duckdb",
          }),
        )
      }
      if (url.startsWith("/api/set-people?")) {
        return Promise.resolve(
          respond({
            totalCount: 1,
            resultsReturned: 1,
            hasMore: false,
            leads: [
              {
                person_id: "p-cloud-1",
                name: "Taylor Cloud",
                title: "Founder at Example Cloud",
                company: "Example Cloud",
                location: "San Francisco, CA",
                linkedin_url: "https://www.linkedin.com/in/taylor-cloud/",
                profile_picture_url: null,
                interaction_level: null,
                operators: [],
              },
            ],
          }),
        )
      }
      if (url === "/api/companies/attribution") {
        return Promise.resolve(respond({ attribution: {} }))
      }
      if (url === "/api/team/leaderboard") {
        return Promise.resolve(respond({ sources: [], entries: [], summary: {}, generated_at: "" }))
      }
      return serve(url, init)
    }),
  )

  const { container } = renderPage("/people")
  await waitFor(() => expect(container.querySelectorAll(".row").length).toBeGreaterThan(0))
  const headBefore = must(container.querySelector<HTMLElement>("[data-head]"))
  const pickerBefore = await screen.findByRole("combobox", { name: "Search in" })
  expect(picked("Search in")).toBe("Local index")

  pick("Search in", "Team Network · 1,200")
  expect(await screen.findByText("Taylor Cloud")).toBeTruthy()

  // Same header + ScopePicker node stays mounted (no unmount mid-select) and no max-w-[960px] cap.
  expect(container.querySelector("[data-head]")).toBe(headBefore)
  expect(screen.getByRole("combobox", { name: "Search in" })).toBe(pickerBefore)
  expect(headBefore.className).not.toContain("max-w-[960px]")
  expect(container.querySelector(".people-page-list [data-people]")).toBeTruthy()
  expect(container.querySelector("[data-set-people-grid]")).toBeTruthy()

  // Both People surfaces share the focus-bar row treatment and never underline person names on hover.
  const cloudRow = must(container.querySelector<HTMLElement>(".set-people-row"))
  expect(cloudRow.classList.contains("focus-bar")).toBe(true)
  const cloudName = screen.getByRole("button", { name: "Taylor Cloud" })
  expect(cloudName.className.split(/\s+/)).not.toContain("hover:underline")
  expect(cloudName.className.split(/\s+/)).toContain("font-semibold")
})

it("applies consistent focus-bar row classes without hover underline on Local Index People rows", async () => {
  vi.stubGlobal("fetch", vi.fn(serve))
  const { container } = renderPage("/people")
  await waitFor(() => expect(container.querySelectorAll(".row")).toHaveLength(4))
  const row = must(container.querySelector<HTMLElement>(".row"))
  expect(row.classList.contains("focus-bar")).toBe(true)
  expect(row.className.split(/\s+/)).not.toContain("hover:underline")
  const name = must(row.querySelector<HTMLElement>(".who b"))
  expect(name.className.split(/\s+/)).not.toContain("hover:underline")

  fireEvent.click(row)
  expect(row.getAttribute("data-open")).toBe("true")
  fireEvent.click(row)
  expect(row.getAttribute("data-open")).toBe("false")
})
