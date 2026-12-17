import { describe, expect, it } from "vitest"

import { extractArtifacts, parseArtifactPath } from "./artifacts"

describe("parseArtifactPath", () => {
  it("normalizes relative, absolute, and file:// .powerpacks paths", () => {
    expect(parseArtifactPath(".powerpacks/exports/lps/out.csv")).toBe(".powerpacks/exports/lps/out.csv")
    expect(parseArtifactPath("/Users/alice/.powerpacks/app/.powerpacks/exports/lps/out.xlsx")).toBe(
      ".powerpacks/exports/lps/out.xlsx",
    )
    expect(
      parseArtifactPath("file:///Users/alice/.powerpacks/app/.powerpacks/exports/lps/audit.md#L1-L20"),
    ).toBe(".powerpacks/exports/lps/audit.md")
  })

  it("rejects paths outside .powerpacks, traversal, and non-artifact extensions", () => {
    expect(parseArtifactPath("/etc/passwd")).toBeNull()
    expect(parseArtifactPath(".powerpacks/../.env")).toBeNull()
    expect(parseArtifactPath(".powerpacks/deep-context.sqlite")).toBeNull()
    expect(parseArtifactPath("https://example.com/file.csv")).toBeNull()
  })
})

describe("extractArtifacts", () => {
  it("extracts deduplicated artifacts from markdown links, inline code, and bare paths", () => {
    const text = [
      "Saved [LP outreach](.powerpacks/exports/lps/lp_outreach.csv) and `.powerpacks/exports/lps/lp_outreach.xlsx`.",
      "Audit: /Users/alice/.powerpacks/app/.powerpacks/exports/lps/lp_outreach_audit.md.",
      "Duplicate link: `.powerpacks/exports/lps/lp_outreach.csv`.",
    ].join("\n")
    expect(extractArtifacts(text)).toEqual([
      {
        path: ".powerpacks/exports/lps/lp_outreach.csv",
        name: "lp_outreach.csv",
        ext: "csv",
        folder: "exports/lps",
      },
      {
        path: ".powerpacks/exports/lps/lp_outreach.xlsx",
        name: "lp_outreach.xlsx",
        ext: "xlsx",
        folder: "exports/lps",
      },
      {
        path: ".powerpacks/exports/lps/lp_outreach_audit.md",
        name: "lp_outreach_audit.md",
        ext: "md",
        folder: "exports/lps",
      },
    ])
  })
})
