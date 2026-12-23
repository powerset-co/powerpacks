import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, renderHook, waitFor } from "@testing-library/react"
import type { ReactNode } from "react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { resetActivityForTest } from "@/lib/activity"
import { RUN, RUN_ID } from "@/testing/searches-fixture"

import { useSearchRun } from "./useSearchRun"

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  resetActivityForTest()
})

function renderRunHook(runId: string | null, client = new QueryClient()) {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return renderHook(({ id }: { id: string | null }) => useSearchRun(id), {
    wrapper,
    initialProps: { id: runId },
  })
}

describe("useSearchRun", () => {
  it("makes no request while runId is null", async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal("fetch", fetchMock)
    renderRunHook(null)
    await Promise.resolve()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it("does not retry a 404 unknown search with the default QueryClient", async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn(() =>
      Promise.resolve(
        new Response(JSON.stringify({ error: "unknown search: pending-run" }), {
          status: 404,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    )
    vi.stubGlobal("fetch", fetchMock)

    const { result } = renderRunHook("pending-run")
    await vi.advanceTimersByTimeAsync(15_000)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(result.current.error?.message).toBe("unknown search: pending-run")
  })

  it("returns the run payload when the server answers 200", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(new Response(JSON.stringify(RUN))))
    vi.stubGlobal("fetch", fetchMock)

    const { result } = renderRunHook(RUN_ID)
    await waitFor(() => expect(result.current.data?.search.run_id).toBe(RUN_ID))
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})
