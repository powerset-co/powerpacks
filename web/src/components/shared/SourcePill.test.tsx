import { cleanup, render } from "@testing-library/react"
import { afterEach, describe, expect, it } from "vitest"

import { SourcePill } from "./SourcePill"
import { SourcePills } from "./SourcePills"

afterEach(cleanup)

describe("SourcePill", () => {
  it.each([
    ["gmail", "Gmail"],
    ["imessage", "iMessage"],
    ["whatsapp", "WhatsApp"],
    ["linkedin", "LinkedIn"],
  ] as const)("draws %s as a grey titled icon with no box", (channel, title) => {
    const { container } = render(<SourcePill channel={channel} />)
    const pill = container.querySelector(`[data-c="${channel}"]`)
    expect(pill?.className).toContain("text-muted-foreground")
    expect(pill?.className).not.toContain("border")
    expect(pill?.getAttribute("title")).toBe(title)
    expect(pill?.querySelector("svg")?.getAttribute("aria-label")).toBe(title)
  })

  it("fills the brand marks and strokes the outlines", () => {
    const { container } = render(<SourcePills channels={["gmail", "imessage", "whatsapp", "linkedin"]} />)
    const fills = [...container.querySelectorAll("svg")].map((svg) => svg.getAttribute("fill"))
    expect(fills).toEqual(["none", "none", "currentColor", "currentColor"])
  })

  it.each([
    [undefined, "h-5", "[&_svg]:size-[11px]"],
    ["sm", "h-5", "[&_svg]:size-[11px]"],
    ["md", "h-6", "[&_svg]:size-3.5"],
  ] as const)("size %s draws a %s pill with %s glyphs", (size, height, glyph) => {
    const { container } = render(<SourcePills channels={["gmail", "linkedin"]} size={size} />)
    for (const pill of container.querySelectorAll("[data-c]")) {
      expect(pill.className).toContain(height)
      expect(pill.className).toContain(glyph)
    }
  })
})
