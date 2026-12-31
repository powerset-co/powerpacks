import { describe, expect, it } from "vitest"

import { DM, MESSAGES, THREAD, THREAD_PEOPLE, monthlyMessages, savedEntry } from "@/testing/logbook-fixture"

import {
  channelCounts,
  conversationMeta,
  conversationTitle,
  filterConversations,
  formatRefreshCadence,
  formatUpdatedAt,
  messageSenders,
  monthsByYear,
  participantRoles,
  readerMonths,
  readerHref,
  readerItems,
  readerScope,
  scopedEntries,
  span,
} from "./logbook"

describe("reader route", () => {
  it("names each entry in the query and reads them back in order", () => {
    const href = readerHref(["casey-delta-p2", "family & friends"])
    expect(href).toBe("/people/logbook?entry=casey-delta-p2&entry=family+%26+friends")
    expect(readerScope(new URLSearchParams(href.split("?")[1]))).toEqual([
      "casey-delta-p2",
      "family & friends",
    ])
    expect(readerHref([])).toBe("/people/logbook")
  })

  it("keeps the scope's order and drops unsaved slugs; unscoped is most recent first", () => {
    const old = savedEntry({ slug: "old", last_at: "2019-01-01T00:00:00Z" })
    const recent = savedEntry({ slug: "recent", last_at: "2025-01-01T00:00:00Z" })
    const undated = savedEntry({ slug: "undated", last_at: null })
    expect(scopedEntries([old, recent], ["old", "gone", "recent"]).map((e) => e.slug)).toEqual([
      "old",
      "recent",
    ])
    expect(scopedEntries([old, undated, recent], []).map((e) => e.slug)).toEqual(["recent", "old", "undated"])
  })
})

describe("readerItems", () => {
  it("puts a day line before each day and names the sender when it changes", () => {
    const items = readerItems(MESSAGES)
    expect(
      items.map((item) => (item.kind === "day" ? `day ${item.label}` : `${item.sender ?? "·"} ${item.time}`)),
    ).toEqual([
      "day Tue, Sep 3, 2024",
      "Casey Delta 2:05 PM",
      "· 2:06 PM",
      "day Wed, Sep 4, 2024",
      "You 9:00 AM",
    ])
  })

  it("keeps undated messages under No date and starts a new sender run after a day line", () => {
    const items = readerItems([
      { at: "", sender: "Casey Delta", text: "a" },
      { at: "2024-09-03", sender: "Casey Delta", text: "b" },
    ])
    expect(items.map((item) => (item.kind === "day" ? item.label : [item.sender, item.time]))).toEqual([
      "No date",
      ["Casey Delta", ""],
      "Tue, Sep 3, 2024",
      ["Casey Delta", ""],
    ])
  })

  it("orders messages newest-first when requested and places undated messages last", () => {
    const items = readerItems(MESSAGES, "newest")
    expect(
      items.map((item) => (item.kind === "day" ? `day ${item.label}` : `${item.sender ?? "·"} ${item.time}`)),
    ).toEqual([
      "day Wed, Sep 4, 2024",
      "You 9:00 AM",
      "day Tue, Sep 3, 2024",
      "Casey Delta 2:06 PM",
      "· 2:05 PM",
    ])

    const mixed = readerItems(
      [
        { at: "", sender: "Casey Delta", text: "undated" },
        { at: "2024-01-02 10:00", sender: "me", text: "older" },
        { at: "2024-02-05 11:00", sender: "me", text: "newest" },
        { at: "2024-01-05 10:00", sender: "me", text: "backfilled" },
      ],
      "newest",
    )
    expect(mixed.map((item) => (item.kind === "day" ? item.label : item.message.text))).toEqual([
      "Mon, Feb 5, 2024",
      "newest",
      "Fri, Jan 5, 2024",
      "backfilled",
      "Tue, Jan 2, 2024",
      "older",
      "No date",
      "undated",
    ])
  })
})

describe("words", () => {
  it("formats full-date spans and describes a conversation", () => {
    expect(span("2023-09-12T10:00:00Z", "2026-12-30T15:00:00Z")).toBe("Sep 12, 2023 – Dec 30, 2026")
    expect(span("2019-03-01T10:00:00Z", "2019-03-01T22:00:00Z")).toBe("Mar 1, 2019")
    expect(span("2019-03-01T10:00:00Z", "2019-03-20T10:00:00Z")).toBe("Mar 1, 2019 – Mar 20, 2019")
    expect(span(null, null)).toBe("")
    expect(conversationMeta(DM)).toBe("3 messages · Sep 3, 2024 – Sep 4, 2024")
    expect(conversationTitle(DM)).toBe("WhatsApp direct messages")
    expect(conversationTitle({ ...THREAD, title: "" })).toBe("No subject")
  })

  it("sums per-channel conversation counts across entries", () => {
    const entries = [
      savedEntry({ slug: "a", channels: ["gmail", "whatsapp"], channel_counts: { gmail: 2, whatsapp: 1 } }),
      savedEntry({
        slug: "b",
        channels: ["imessage", "whatsapp"],
        channel_counts: { imessage: 3, whatsapp: 4 },
      }),
    ]
    expect(channelCounts(entries)).toEqual({ gmail: 2, whatsapp: 5, imessage: 3 })
    expect(channelCounts([])).toEqual({})
  })

  it("formats last-updated timestamps and auto-refresh cadence labels", () => {
    expect(formatUpdatedAt("2026-12-30T14:22:00Z")).toMatch(/^Updated [A-Z][a-z]{2} \d{1,2}, 2026/)
    expect(formatUpdatedAt(null)).toBe("")
    expect(formatUpdatedAt("not-a-date")).toBe("")
    expect(
      formatRefreshCadence({
        enabled: true,
        time: "09:00",
        label: "9:00 AM",
        frequency: "daily",
        weekday: 0,
        day: 1,
        summary: "daily at 9:00 AM",
      }),
    ).toBe("Auto-refreshes daily at 9:00 AM")
    expect(
      formatRefreshCadence({
        enabled: false,
        time: "09:00",
        label: "9:00 AM",
        frequency: "daily",
        weekday: 0,
        day: 1,
        summary: "daily at 9:00 AM",
      }),
    ).toBe("Auto-refresh off")
    expect(formatRefreshCadence(null)).toBe("")
  })
})

describe("timeline", () => {
  it("places each month at its first day line and counts its messages", () => {
    const items = readerItems(monthlyMessages(2023, 14))
    const months = readerMonths(items)
    expect(months).toHaveLength(14)
    expect(months[0]).toMatchObject({ key: "2023-01", year: "2023", label: "Jan", index: 0, messages: 2 })
    expect(months[13]).toMatchObject({ key: "2024-02", label: "Feb", index: 39 })
    expect(items[39]).toMatchObject({ kind: "day", label: "Thu, Feb 1, 2024" })
    expect(monthsByYear(months).map(([year, rows]) => [year, rows.length])).toEqual([
      ["2023", 12],
      ["2024", 2],
    ])

    const newestMonths = readerMonths(readerItems(monthlyMessages(2023, 14), "newest"))
    expect(newestMonths[0]).toMatchObject({
      key: "2024-02",
      year: "2024",
      label: "Feb",
      index: 0,
      messages: 2,
    })
    expect(newestMonths[13]).toMatchObject({ key: "2023-01", year: "2023", label: "Jan", messages: 2 })
    expect(monthsByYear(newestMonths).map(([year, rows]) => [year, rows.length])).toEqual([
      ["2024", 2],
      ["2023", 12],
    ])
  })

  it("keeps a month appended out of order at its first place, and undated messages as No date", () => {
    const months = readerMonths(
      readerItems([
        { at: "2024-01-02 10:00", sender: "me", text: "a" },
        { at: "2024-02-02 10:00", sender: "me", text: "b" },
        { at: "2024-01-05 10:00", sender: "me", text: "backfilled" },
        { at: "", sender: "me", text: "undated" },
      ]),
    )
    expect(months.map(({ key, label, messages }) => [key, label, messages])).toEqual([
      ["2024-01", "Jan", 2],
      ["2024-02", "Feb", 1],
      ["undated", "No date", 1],
    ])
  })
})

describe("rail filter and people", () => {
  it("filters conversations by name and channel", () => {
    expect(filterConversations([DM, THREAD], "DINNER", new Set())).toEqual([THREAD])
    expect(filterConversations([DM, THREAD], "", new Set(["whatsapp"]))).toEqual([DM])
    expect(filterConversations([DM, THREAD], "direct", new Set(["gmail"]))).toEqual([])
  })

  it("lists the mail store's people by role and senders once each", () => {
    expect(
      participantRoles(THREAD_PEOPLE).map(({ role, people }) => [role, people.map((p) => p.name)]),
    ).toEqual([
      ["From", ["Casey Delta"]],
      ["To", ["Casey Delta", "Jordan Bravo"]],
      ["Cc", ["Riley Echo"]],
    ])
    expect(messageSenders(MESSAGES)).toEqual(["Casey Delta", "You"])
  })
})
