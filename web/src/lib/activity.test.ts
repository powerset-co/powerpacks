import { afterEach, describe, expect, it, vi } from "vitest"

import { failure } from "@/lib/api/http"

import {
  drainPendingActivity,
  flushActivity,
  recentActivity,
  recordActivity,
  resetActivityForTest,
  startActivityFlush,
} from "./activity"

afterEach(() => {
  resetActivityForTest()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe("activity log", () => {
  it("records semantic actions, coalesces rapid search edits, and drains pending once", () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date("2026-12-21T15:00:00Z"))
    recordActivity("page_view", "People", { key: "people" }, "/people")
    recordActivity("search", "str", { surface: "people" }, "/people")
    vi.advanceTimersByTime(500)
    recordActivity("search", "stripe", { surface: "people" }, "/people")
    recordActivity("drawer_open", "Jordan Bravo", { drawer: "person", person_id: "p1" }, "/people?person=p1")

    const trail = recentActivity()
    expect(trail.map((event) => `${event.kind}:${event.target}`)).toEqual([
      "page_view:People",
      "search:stripe",
      "drawer_open:Jordan Bravo",
    ])
    expect(drainPendingActivity()).toHaveLength(3)
    expect(drainPendingActivity()).toEqual([])
  })

  it("flushes batches to POST /api/activity and captures outbound link clicks", async () => {
    const fetchMock = vi.fn((_url: string, _init?: RequestInit) =>
      Promise.resolve(new Response(JSON.stringify({ ok: true, count: 1 }))),
    )
    vi.stubGlobal("fetch", fetchMock)
    const stop = startActivityFlush()

    const link = document.createElement("a")
    link.href = "https://www.linkedin.com/in/jordan-bravo"
    link.textContent = "LinkedIn"
    link.addEventListener("click", (event) => event.preventDefault())
    document.body.appendChild(link)
    link.click()
    link.remove()

    await flushActivity()
    stop()

    expect(fetchMock).toHaveBeenCalledOnce()
    const [url, init] = fetchMock.mock.calls[0] ?? []
    expect(url).toBe("/api/activity")
    const body: unknown = JSON.parse(typeof init?.body === "string" ? init.body : "null")
    expect(body).toMatchObject({
      events: [
        {
          kind: "link_open",
          target: "https://www.linkedin.com/in/jordan-bravo",
        },
      ],
    })
  })

  it("captures failed API responses from http.failure without looping on /api/activity", async () => {
    const failed = new Response(JSON.stringify({ error: "Upstream 502" }), { status: 502 })
    Object.defineProperty(failed, "url", { value: "http://127.0.0.1:8765/api/companies/search?q=secret" })
    const err = await failure(failed, "fallback")
    expect(err.message).toBe("Upstream 502")
    expect(recentActivity()).toMatchObject([
      {
        kind: "error",
        target: "Upstream 502",
        detail: { source: "api", status: 502, endpoint: "/api/companies/search" },
      },
    ])
  })
})
