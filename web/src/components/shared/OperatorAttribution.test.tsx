import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react"
import { afterEach, beforeAll, describe, expect, it } from "vitest"

import { DirectoryPersonDrawer } from "@/components/shared/DirectoryPersonDrawer"
import { OperatorBadges, WarmthCell } from "@/components/shared/OperatorAttribution"
import type { SetPersonDetail } from "@/lib/api/setPeople"
import { buildOperatorAttribution } from "@/lib/operatorAttribution"
import type { PersonAttribution } from "@/types/searches"

beforeAll(() => {
  Object.defineProperty(window, "matchMedia", {
    configurable: true,
    value: (media: string) => ({
      matches: true,
      media,
      addEventListener: () => undefined,
      removeEventListener: () => undefined,
    }),
  })
})

afterEach(cleanup)

describe("OperatorAttribution (Option C)", () => {
  it("orders operators left-to-right from highest warmth to lowest and enriches emails + phones", () => {
    const attribution: PersonAttribution = {
      person_id: "p-1",
      sources: [{ channel: "gmail", total_interactions: 120, operator_count: 2 }],
      operators: [
        {
          operator_id: "op-low",
          operator_name: "Arthur Chen",
          channels: ["linkedin"],
          gmail_interactions: null,
          message_interactions: null,
          gmail_account_details: [],
          warmth: 1.2,
        },
        {
          operator_id: "op-high",
          operator_name: "Jonathan Swanson",
          channels: ["gmail", "whatsapp", "imessage", "linkedin"],
          gmail_interactions: 99,
          message_interactions: 42,
          gmail_account_details: [
            { email: "jonathan@thumbtack.com", interactions: 60 },
            { email: "jonathan.swanson@gmail.com", interactions: 39 },
          ],
          warmth: 2.5,
        },
      ],
      total_interactions: 141,
      warmth: 2.5,
    }
    const directory = {
      byId: new Map([
        [
          "op-high",
          {
            whatsapp: ["+14155550192"],
            imessage: ["4155550192"],
          },
        ],
      ]),
      byName: new Map(),
    }

    const { operators, topWarmth } = buildOperatorAttribution(attribution, null, directory)
    expect(topWarmth).toBe(2.5)
    expect(operators.map((op) => op.operator_name)).toEqual(["Jonathan Swanson", "Arthur Chen"])

    render(
      <div>
        <OperatorBadges operators={operators} personName="Patrick Collison" />
        <WarmthCell warmth={topWarmth} operators={operators} personName="Patrick Collison" />
      </div>,
    )

    const buttons = screen.getAllByRole("button")
    expect(buttons[0]?.getAttribute("aria-label")).toBe(
      "Jonathan Swanson connection sources for Patrick Collison",
    )
    expect(buttons[1]?.getAttribute("aria-label")).toBe("Arthur Chen connection sources for Patrick Collison")

    // Clicking Jonathan's badge pins his source popover with emails, formatted phone numbers, and zero message counts.
    if (!buttons[0]) throw new Error("expected lead operator badge")
    fireEvent.click(buttons[0])
    expect(screen.getByText("Jonathan Swanson")).toBeTruthy()
    expect(screen.getByText("jonathan@thumbtack.com")).toBeTruthy()
    expect(screen.getByText("jonathan.swanson@gmail.com")).toBeTruthy()
    expect(screen.getAllByText("+1 (415) 555-0192")).toHaveLength(2)
    expect(screen.getByText("Connected")).toBeTruthy()
    expect(screen.queryByText(/99 emails/i)).toBeNull()
    expect(screen.queryByText(/42 messages/i)).toBeNull()
  })

  it("does not dump unrelated leaderboard Gmail mailboxes when per-contact gmail_account_details is empty", () => {
    const attribution: PersonAttribution = {
      person_id: "p-contact",
      sources: [{ channel: "gmail", total_interactions: 0, operator_count: 1 }],
      operators: [
        {
          operator_id: "op-sample",
          operator_name: "Casey Sample",
          channels: ["gmail"],
          gmail_interactions: 0,
          message_interactions: null,
          gmail_account_details: [],
          warmth: 0.69,
        },
      ],
      total_interactions: 0,
      warmth: 0.69,
    }
    const directory = {
      byId: new Map([
        [
          "op-sample",
          {
            gmail: [
              "casey@personal.example",
              "casey@work.example",
              "casey@advisory.example",
              "casey@fund.example",
            ],
          },
        ],
      ]),
      byName: new Map(),
    }

    const { operators } = buildOperatorAttribution(attribution, null, directory)
    expect(operators[0]?.emails).toEqual([])
  })

  it("shows unknown-warmth indicator when connected without warmth and keeps '—' when unconnected", () => {
    render(<WarmthCell warmth={null} operators={[]} personName="Unconnected Person" />)
    expect(screen.getByText("—")).toBeTruthy()
    expect(screen.queryByRole("button")).toBeNull()
    expect(document.querySelector("[data-warmth-unknown]")).toBeNull()
    cleanup()

    const attribution: PersonAttribution = {
      person_id: "p-li",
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
    }
    const { operators, topWarmth } = buildOperatorAttribution(attribution)
    expect(topWarmth).toBeNull()

    render(
      <div>
        <OperatorBadges operators={operators} personName="Taylor Park" />
        <WarmthCell warmth={topWarmth} operators={operators} personName="Taylor Park" />
      </div>,
    )

    const warmthLabel = "Warmth breakdown for Taylor Park"
    const warmthButton = screen.getByRole("button", { name: warmthLabel })
    expect(warmthButton.textContent).toBe("?")
    expect(warmthButton.querySelector("[data-warmth-unknown]")).toBeTruthy()
    expect(screen.queryByText("—")).toBeNull()

    fireEvent.click(warmthButton)
    const breakdown = screen.getByRole("region", { name: warmthLabel })
    expect(within(breakdown).getByText("Unknown")).toBeTruthy()
    expect(within(breakdown).getByText(/No warmth score yet/)).toBeTruthy()
    expect([...breakdown.querySelectorAll("li")].map((li) => li.textContent)).toEqual(["RQRiley Quinn?"])
    expect(breakdown.querySelector("li [data-warmth-unknown]")).toBeTruthy()

    const sourceLabel = "Riley Quinn connection sources for Taylor Park"
    fireEvent.click(screen.getByRole("button", { name: sourceLabel }))
    const sourcePopover = screen.getByRole("region", { name: sourceLabel })
    expect(within(sourcePopover).getByText("LinkedIn")).toBeTruthy()
    expect(sourcePopover.querySelector("[data-warmth-unknown]")).toBeTruthy()
  })

  it("includes unscored operators alongside scored operators in the WarmthCell breakdown popover", () => {
    const attribution: PersonAttribution = {
      person_id: "p-mixed",
      sources: [
        { channel: "gmail", total_interactions: 15, operator_count: 1 },
        { channel: "linkedin", total_interactions: 0, operator_count: 1 },
      ],
      operators: [
        {
          operator_id: "op-scored",
          operator_name: "Jonathan Swanson",
          channels: ["gmail"],
          gmail_interactions: 15,
          message_interactions: null,
          gmail_account_details: [],
          warmth: 2.5,
        },
        {
          operator_id: "op-unscored",
          operator_name: "Riley Quinn",
          channels: ["linkedin"],
          gmail_interactions: null,
          message_interactions: null,
          gmail_account_details: [],
          warmth: null,
        },
      ],
      total_interactions: 15,
      warmth: 2.5,
    }
    const { operators, topWarmth } = buildOperatorAttribution(attribution)
    render(<WarmthCell warmth={topWarmth} operators={operators} personName="Alex Rivera" />)

    const label = "Warmth breakdown for Alex Rivera"
    const trigger = screen.getByRole("button", { name: label })
    expect(trigger.textContent).toBe("2.5")
    fireEvent.click(trigger)
    const popover = screen.getByRole("region", { name: label })
    expect([...popover.querySelectorAll("li")].map((li) => li.textContent)).toEqual([
      "JSJonathan Swanson2.5",
      "RQRiley Quinn?",
    ])
    expect(popover.querySelector("li [data-warmth-unknown]")).toBeTruthy()
    expect(within(popover).getByText(/No warmth score yet/)).toBeTruthy()
  })

  it("shows unknown-warmth indicator with explanation popover on unscored drawer operator cards", () => {
    const attribution: PersonAttribution = {
      person_id: "p-drawer",
      sources: [{ channel: "linkedin", total_interactions: 0, operator_count: 2 }],
      operators: [
        {
          operator_id: "op-scored",
          operator_name: "Jonathan Swanson",
          channels: ["gmail"],
          gmail_interactions: 20,
          message_interactions: null,
          gmail_account_details: [],
          warmth: 2.8,
        },
        {
          operator_id: "op-unscored",
          operator_name: "Riley Quinn",
          channels: ["linkedin"],
          gmail_interactions: null,
          message_interactions: null,
          gmail_account_details: [],
          warmth: null,
        },
      ],
      total_interactions: 20,
      warmth: 2.8,
    }
    const { operators } = buildOperatorAttribution(attribution)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    const detail: SetPersonDetail = { id: "p-drawer", full_name: "Taylor Park" }
    client.setQueryData(["directory-person-detail", "set-1", "p-drawer", ""], detail)

    render(
      <QueryClientProvider client={client}>
        <DirectoryPersonDrawer
          scope="set-1"
          selected={{ person_id: "p-drawer", name: "Taylor Park" }}
          operators={operators}
          onClose={() => undefined}
        />
      </QueryClientProvider>,
    )

    expect(screen.getByText("Connected via")).toBeTruthy()
    expect(screen.getByText("2.8")).toBeTruthy()
    const unknownLabel = "Warmth unknown for Riley Quinn"
    const unknownTrigger = screen.getByRole("button", { name: unknownLabel })
    expect(unknownTrigger.textContent).toBe("?")
    expect(unknownTrigger.querySelector("[data-warmth-unknown]")).toBeTruthy()

    fireEvent.click(unknownTrigger)
    const popover = screen.getByRole("region", { name: unknownLabel })
    expect(within(popover).getByText("Unknown")).toBeTruthy()
    expect(within(popover).getByText(/No warmth score yet/)).toBeTruthy()
  })
})
