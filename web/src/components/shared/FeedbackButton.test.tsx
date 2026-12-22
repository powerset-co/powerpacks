import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { MemoryRouter } from "react-router-dom"
import { afterEach, describe, expect, it, vi } from "vitest"

import {
  resetFeedbackContextForTest,
  useFeedbackScope,
  type FeedbackFocus,
  type FeedbackSlot,
} from "@/lib/feedbackContext"

import { FeedbackButton } from "./FeedbackButton"

const api = vi.hoisted(() => ({ sendFeedback: vi.fn() }))
vi.mock("@/lib/api/feedback", () => api)

function Scope({ slot, value }: { slot: FeedbackSlot; value: FeedbackFocus | null }) {
  useFeedbackScope(slot, value)
  return null
}

afterEach(() => {
  cleanup()
  resetFeedbackContextForTest()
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
})
