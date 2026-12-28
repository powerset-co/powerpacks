import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"

import {
  resetFeedbackContextForTest,
  useFeedbackScope,
  type FeedbackFocus,
  type FeedbackSlot,
} from "@/lib/feedbackContext"

import { DebugMenu } from "./DebugMenu"
import { FeedbackButton } from "./FeedbackButton"

const api = vi.hoisted(() => ({ sendFeedback: vi.fn() }))
const debugMocks = vi.hoisted(() => ({
  isDesktop: vi.fn(() => false),
  desktopPlatform: vi.fn(() => "macos"),
  fetchDebugState: vi.fn(),
  resetData: vi.fn(),
  skipSetup: vi.fn(),
}))
vi.mock("@/lib/api/feedback", () => api)
vi.mock("@/lib/desktop", () => ({
  isDesktop: debugMocks.isDesktop,
  desktopPlatform: debugMocks.desktopPlatform,
}))
vi.mock("@/lib/api/debug", () => ({
  DEBUG_KEY: ["debug"],
  fetchDebugState: debugMocks.fetchDebugState,
  resetData: debugMocks.resetData,
  skipSetup: debugMocks.skipSetup,
}))

const DOCK_SIDE_KEY = "feedback.dock-side"
const DEFAULT_INNER_WIDTH = window.innerWidth

function Scope({ slot, value }: { slot: FeedbackSlot; value: FeedbackFocus | null }) {
  useFeedbackScope(slot, value)
  return null
}

function setViewportWidth(width: number): void {
  Object.defineProperty(window, "innerWidth", { value: width, configurable: true, writable: true })
}

afterEach(() => {
  cleanup()
  resetFeedbackContextForTest()
  localStorage.clear()
  setViewportWidth(DEFAULT_INNER_WIDTH)
  document.body.style.pointerEvents = ""
  document.documentElement.style.removeProperty("--debug-menu-clearance")
  debugMocks.isDesktop.mockReturnValue(false)
  vi.clearAllMocks()
})

describe("FeedbackButton", () => {
  it("falls back to page context when no entity is open", async () => {
    api.sendFeedback.mockResolvedValue(undefined)
    render(
      <MemoryRouter initialEntries={["/accounts"]}>
        <FeedbackButton />
      </MemoryRouter>,
    )
    fireEvent.click(screen.getByRole("button", { name: "Send feedback" }))
    expect(screen.getByText(/Page: Accounts/)).toBeTruthy()
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Gmail status looks stale." } })
    fireEvent.click(screen.getByRole("button", { name: "Send" }))
    expect(await screen.findByText("Sent. Thank you.")).toBeTruthy()
    expect(api.sendFeedback).toHaveBeenCalledWith("Gmail status looks stale.", {
      kind: "page",
      page: "/accounts",
      url: "/accounts",
      label: "Accounts",
    })
  })

  it("auto-targets the highest-priority open entity and lets the user switch to the page", async () => {
    api.sendFeedback.mockResolvedValue(undefined)
    const search: FeedbackFocus = {
      kind: "search_run",
      label: "Staff Engineer",
      run_id: "staff-eng",
      run_title: "Staff Engineer",
    }
    const candidate: FeedbackFocus = {
      kind: "search_candidate",
      label: "Jordan Bravo",
      detail: "Staff Engineer · Acme",
      run_id: "staff-eng",
      run_title: "Staff Engineer",
      person_id: "p-jordan",
      candidate_name: "Jordan Bravo",
      linkedin_url: "https://www.linkedin.com/in/jordan-bravo",
    }
    const { rerender } = render(
      <MemoryRouter initialEntries={["/searches/run?run_id=staff-eng"]}>
        <Scope slot="search" value={search} />
        <Scope slot="drawer" value={candidate} />
        <FeedbackButton />
      </MemoryRouter>,
    )

    fireEvent.click(screen.getByRole("button", { name: "Send feedback" }))
    expect(screen.getByText("Candidate: Jordan Bravo · Staff Engineer · Acme")).toBeTruthy()
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Wrong seniority." } })
    fireEvent.click(screen.getByRole("button", { name: "Send" }))
    expect(await screen.findByText("Sent. Thank you.")).toBeTruthy()
    expect(api.sendFeedback).toHaveBeenLastCalledWith(
      "Wrong seniority.",
      expect.objectContaining({
        kind: "search_candidate",
        run_id: "staff-eng",
        person_id: "p-jordan",
        active_scopes: {
          drawer: { kind: "search_candidate", label: "Jordan Bravo" },
          search: { kind: "search_run", label: "Staff Engineer" },
        },
      }),
    )
    fireEvent.click(screen.getByRole("button", { name: "Done" }))

    // Close the drawer: active context automatically falls back to the search run underneath.
    rerender(
      <MemoryRouter initialEntries={["/searches/run?run_id=staff-eng"]}>
        <Scope slot="search" value={search} />
        <Scope slot="drawer" value={null} />
        <FeedbackButton />
      </MemoryRouter>,
    )
    fireEvent.click(screen.getByRole("button", { name: "Send feedback" }))
    expect(screen.getByText("Search: Staff Engineer")).toBeTruthy()
    // User can also switch explicitly to the page scope.
    fireEvent.click(screen.getByRole("radio", { name: "Searches page" }))
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Sidebar flickers." } })
    fireEvent.click(screen.getByRole("button", { name: "Send" }))
    expect(await screen.findByText("Sent. Thank you.")).toBeTruthy()
    expect(api.sendFeedback).toHaveBeenLastCalledWith(
      "Sidebar flickers.",
      expect.objectContaining({ kind: "page", label: "Searches" }),
    )
  })

  it("defaults to right-side non-modal docking and switches sides with quick dock controls", () => {
    render(
      <MemoryRouter initialEntries={["/agent"]}>
        <FeedbackButton />
      </MemoryRouter>,
    )

    const dock = document.querySelector("[data-feedback-dock]")
    expect(dock?.getAttribute("data-feedback-dock")).toBe("right")
    expect(dock instanceof HTMLElement ? dock.style.right : null).toBe("16px")

    // Quick dock button on collapsed bar switches to left without opening the panel.
    fireEvent.click(screen.getByRole("button", { name: "Dock left" }))
    expect(dock?.getAttribute("data-feedback-dock")).toBe("left")
    expect(dock instanceof HTMLElement ? dock.style.left : null).toBe("calc(var(--sidebar-w, 0px) + 16px)")
    expect(screen.queryByRole("dialog")).toBeNull()

    // Open panel stays non-modal (does not disable page pointer events) and reflects left dock.
    fireEvent.click(screen.getByRole("button", { name: "Send feedback" }))
    const dialog = screen.getByRole("dialog", { name: "Send feedback" })
    expect(dialog.getAttribute("data-dock-side")).toBe("left")
    expect(document.body.style.pointerEvents).toBe("")
    expect(screen.getByRole("button", { name: "Dock left" }).getAttribute("aria-pressed")).toBe("true")
    expect(screen.getByRole("button", { name: "Dock right" }).getAttribute("aria-pressed")).toBe("false")

    // Switching sides while open keeps the draft text intact.
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Draft stays intact." } })
    fireEvent.click(screen.getByRole("button", { name: "Dock right" }))
    expect(dialog.getAttribute("data-dock-side")).toBe("right")
    expect(dock?.getAttribute("data-feedback-dock")).toBe("right")
    expect(screen.getByRole("button", { name: "Dock right" }).getAttribute("aria-pressed")).toBe("true")
    expect(screen.getByDisplayValue("Draft stays intact.")).toBeTruthy()
  })

  it("drags to snap across the viewport midpoint and distinguishes clicks from drags", () => {
    setViewportWidth(1000)
    render(
      <MemoryRouter initialEntries={["/people"]}>
        <FeedbackButton />
      </MemoryRouter>,
    )

    const trigger = screen.getByRole("button", { name: "Send feedback" })
    const dock = document.querySelector("[data-feedback-dock]")
    expect(dock?.getAttribute("data-feedback-dock")).toBe("right")

    // Drag across viewport midpoint (500) to the left edge; trailing click must not open the panel.
    fireEvent.pointerDown(trigger, { button: 0, pointerId: 1, clientX: 920, clientY: 600 })
    fireEvent.pointerMove(window, { pointerId: 1, clientX: 180, clientY: 600 })
    expect(document.querySelector("[data-feedback-snap-preview='left']")).toBeTruthy()
    fireEvent.pointerUp(window, { pointerId: 1, clientX: 180, clientY: 600 })
    fireEvent.click(trigger)
    expect(dock?.getAttribute("data-feedback-dock")).toBe("left")
    expect(localStorage.getItem(DOCK_SIDE_KEY)).toBe('"left"')
    expect(screen.queryByRole("dialog")).toBeNull()

    // Small pointer movement (< 6px) counts as a click and opens the panel on the current side.
    fireEvent.pointerDown(trigger, { button: 0, pointerId: 2, clientX: 180, clientY: 600 })
    fireEvent.pointerMove(window, { pointerId: 2, clientX: 182, clientY: 601 })
    fireEvent.pointerUp(window, { pointerId: 2, clientX: 182, clientY: 601 })
    fireEvent.click(trigger)
    const dialog = screen.getByRole("dialog", { name: "Send feedback" })
    expect(dialog.getAttribute("data-dock-side")).toBe("left")

    // Dragging the open panel's header across midpoint snaps both panel and dock to the right.
    const handle = document.querySelector("[data-feedback-drag-handle]")
    expect(handle).toBeTruthy()
    if (handle) {
      fireEvent.pointerDown(handle, { button: 0, pointerId: 3, clientX: 180, clientY: 400 })
      fireEvent.pointerMove(window, { pointerId: 3, clientX: 820, clientY: 400 })
      expect(document.querySelector("[data-feedback-snap-preview='right']")).toBeTruthy()
      fireEvent.pointerUp(window, { pointerId: 3, clientX: 820, clientY: 400 })
    }
    expect(dialog.getAttribute("data-dock-side")).toBe("right")
    expect(dock?.getAttribute("data-feedback-dock")).toBe("right")
    expect(localStorage.getItem(DOCK_SIDE_KEY)).toBe('"right"')
  })

  it("persists the chosen dock side in localStorage across remounts and falls back on invalid values", () => {
    const first = render(
      <MemoryRouter initialEntries={["/agent"]}>
        <FeedbackButton />
      </MemoryRouter>,
    )
    fireEvent.click(screen.getByRole("button", { name: "Dock left" }))
    expect(localStorage.getItem(DOCK_SIDE_KEY)).toBe('"left"')
    first.unmount()

    const second = render(
      <MemoryRouter initialEntries={["/agent"]}>
        <FeedbackButton />
      </MemoryRouter>,
    )
    expect(document.querySelector("[data-feedback-dock]")?.getAttribute("data-feedback-dock")).toBe("left")
    fireEvent.click(screen.getByRole("button", { name: "Send feedback" }))
    expect(screen.getByRole("dialog", { name: "Send feedback" }).getAttribute("data-dock-side")).toBe("left")
    second.unmount()

    localStorage.setItem(DOCK_SIDE_KEY, '"invalid"')
    render(
      <MemoryRouter initialEntries={["/agent"]}>
        <FeedbackButton />
      </MemoryRouter>,
    )
    expect(document.querySelector("[data-feedback-dock]")?.getAttribute("data-feedback-dock")).toBe("right")
  })

  it("submits context-aware feedback on either side and isolates keydown events from page shortcuts", async () => {
    api.sendFeedback.mockResolvedValue(undefined)
    const chat: FeedbackFocus = {
      kind: "chat",
      label: "Fintech CTOs",
      chat: {
        thread_id: "thread-1",
        title: "Fintech CTOs",
        run_id: null,
        artifact_path: null,
      },
    }
    const pageKeySpy = vi.fn()
    document.addEventListener("keydown", pageKeySpy)
    try {
      render(
        <MemoryRouter initialEntries={["/agent"]}>
          <Scope slot="chat" value={chat} />
          <FeedbackButton />
        </MemoryRouter>,
      )

      // Dock left and verify keydown isolation + context-aware submission.
      fireEvent.click(screen.getByRole("button", { name: "Dock left" }))
      fireEvent.click(screen.getByRole("button", { name: "Send feedback" }))
      const textbox = screen.getByRole("textbox")
      fireEvent.keyDown(textbox, { key: "j" })
      expect(pageKeySpy).not.toHaveBeenCalled()

      fireEvent.change(textbox, { target: { value: "Left-docked chat feedback." } })
      fireEvent.click(screen.getByRole("button", { name: "Send" }))
      expect(await screen.findByText("Sent. Thank you.")).toBeTruthy()
      expect(api.sendFeedback).toHaveBeenLastCalledWith(
        "Left-docked chat feedback.",
        expect.objectContaining({
          kind: "chat",
          label: "Fintech CTOs",
          page: "/agent",
        }),
      )
      fireEvent.click(screen.getByRole("button", { name: "Done" }))
      expect(screen.queryByRole("dialog")).toBeNull()

      // Switch to right side, verify Escape closes panel without leaking to page shortcuts, then submit.
      fireEvent.click(screen.getByRole("button", { name: "Dock right" }))
      fireEvent.click(screen.getByRole("button", { name: "Send feedback" }))
      fireEvent.keyDown(screen.getByRole("textbox"), { key: "Escape" })
      expect(screen.queryByRole("dialog")).toBeNull()
      expect(pageKeySpy).not.toHaveBeenCalled()

      fireEvent.click(screen.getByRole("button", { name: "Send feedback" }))
      fireEvent.change(screen.getByRole("textbox"), { target: { value: "Right-docked chat feedback." } })
      fireEvent.click(screen.getByRole("button", { name: "Send" }))
      expect(await screen.findByText("Sent. Thank you.")).toBeTruthy()
      expect(api.sendFeedback).toHaveBeenLastCalledWith(
        "Right-docked chat feedback.",
        expect.objectContaining({
          kind: "chat",
          label: "Fintech CTOs",
          page: "/agent",
        }),
      )
    } finally {
      document.removeEventListener("keydown", pageKeySpy)
    }
  })

  it("coexists cleanly with mounted DebugMenu on the right side without obscuring its expanded menu", async () => {
    debugMocks.isDesktop.mockReturnValue(true)
    debugMocks.fetchDebugState.mockResolvedValue({ enabled: true, setupSkipped: false })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })

    const view = render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/agent"]}>
          <DebugMenu />
          <FeedbackButton />
        </MemoryRouter>
      </QueryClientProvider>,
    )

    const debugTrigger = await screen.findByRole("button", { name: "Debug menu" })
    expect(document.documentElement.style.getPropertyValue("--debug-menu-clearance")).toBe("40px")

    fireEvent.click(screen.getByRole("button", { name: "Send feedback" }))
    const dialog = screen.getByRole("dialog", { name: "Send feedback" })
    expect(dialog.style.bottom).toBe("calc(56px + var(--debug-menu-clearance, 0px))")

    // Opening Debug menu while right-docked feedback is open stacks DebugMenu (z-85) above Feedback (z-80).
    fireEvent.click(debugTrigger)
    const debugMenu = screen.getByRole("menu", { name: "Debug" })
    expect(debugMenu.parentElement?.className).toContain("z-[85]")
    expect(dialog.className).toContain("z-[80]")

    // Docking feedback to the left drops back to baseline 56px.
    fireEvent.click(screen.getByRole("button", { name: "Dock left" }))
    expect(dialog.style.bottom).toBe("56px")

    view.unmount()
    expect(document.documentElement.style.getPropertyValue("--debug-menu-clearance")).toBe("")
  })
})
