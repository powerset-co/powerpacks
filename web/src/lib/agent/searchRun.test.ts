import { describe, expect, it } from "vitest"

import type { Entry } from "@/types/agent"

import { chatRun } from "./searchRun"

function command(id: string, text: string, output = ""): Entry {
  return { kind: "command", id, command: text, status: "done", exitCode: 0, output, durationMs: 1 }
}

describe("chatRun", () => {
  it("picks the newest listed run the chat's commands named", () => {
    const entries = [
      command(
        "a",
        "uv run python search_network_pipeline.py run --ledger .powerpacks/search/swe-sf/pipeline.ledger.json",
      ),
      { kind: "user" as const, id: "u", text: "again" },
      command("b", "uv run python deep_search_loop.py --run-dir .powerpacks/deep-search/staff-eng-jd"),
      command("c", "cat .powerpacks/search/not-listed/decision.json"),
    ]
    expect(chatRun(entries, new Set(["swe-sf", "staff-eng-jd"]))).toBe("staff-eng-jd")
  })

  it("never pulls up an old listed run during decision.json or prepare of a duplicate slug", () => {
    const allocated = JSON.stringify(
      {
        primitive: "search_network_pipeline",
        status: "preview_ready",
        query: "engineers with industrial automation experience",
        payload_json: "/repo/.powerpacks/search/industrial-automation-a1b2c3d4/expand_search_request.json",
        preview: { filters: {}, traits: [] },
      },
      null,
      2,
    )
    const entries = [
      command(
        "d",
        "mkdir -p .powerpacks/search/industrial-automation && cat > .powerpacks/search/industrial-automation/decision.json <<'EOF'\n{}\nEOF",
      ),
      command(
        "p",
        "uv run python search_network_pipeline.py prepare --output-dir .powerpacks/search/industrial-automation",
        `\n${allocated}\n`,
      ),
    ]
    expect(chatRun(entries, new Set(["industrial-automation"]))).toBeNull()
    expect(chatRun(entries, new Set(["industrial-automation", "industrial-automation-a1b2c3d4"]))).toBe(
      "industrial-automation-a1b2c3d4",
    )
  })

  it("is null before a search is saved", () => {
    expect(chatRun([command("a", "cat packs/search/skills/search/SKILL.md")], new Set(["x"]))).toBeNull()
  })
})
