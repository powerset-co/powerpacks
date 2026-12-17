import { QueryClient, QueryClientProvider } from "@tanstack/react-query"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { ArtifactPane } from "./ArtifactPane"

function renderPane(props: Partial<Parameters<typeof ArtifactPane>[0]> = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const onClose = props.onClose ?? vi.fn()
  const onOpenArtifact = props.onOpenArtifact ?? vi.fn()
  return {
    onClose,
    onOpenArtifact,
    ...render(
      <QueryClientProvider client={client}>
        <ArtifactPane
          path={props.path ?? ".powerpacks/exports/lps/lp_outreach.xlsx"}
          onClose={onClose}
          onOpenArtifact={onOpenArtifact}
          onBackToSearch={props.onBackToSearch}
        />
      </QueryClientProvider>,
    ),
  }
}

afterEach(() => {
  vi.restoreAllMocks()
})

describe("ArtifactPane", () => {
  it("renders multi-sheet table preview, filters rows, switches sheets, and exposes Download", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          path: ".powerpacks/exports/lps/lp_outreach.xlsx",
          name: "lp_outreach.xlsx",
          ext: "xlsx",
          kind: "table",
          size_bytes: 4096,
          modified_at: "2026-12-16T00:00:00Z",
          download_url: "/api/artifact/download?path=.powerpacks%2Fexports%2Flps%2Flp_outreach.xlsx",
          sheets: [
            {
              name: "Groups & Individuals",
              head: ["Group", "Emails"],
              rows: [
                ["Oak Endowment", "5"],
                ["Pine Capital", "2"],
              ],
              total_rows: 2,
              truncated: false,
            },
            {
              name: "Historical Decisions",
              head: ["Date", "Decision"],
              rows: [["2026-05-01", "Deferred to Q3"]],
              total_rows: 1,
              truncated: false,
            },
          ],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    )

    renderPane()

    expect(await screen.findByText("Oak Endowment")).toBeTruthy()
    expect(screen.getByText("Pine Capital")).toBeTruthy()
    expect(screen.getByRole("button", { name: /download/i })).toBeTruthy()

    // Filter rows
    fireEvent.change(screen.getByLabelText("Filter table rows"), { target: { value: "Oak" } })
    await waitFor(() => {
      expect(screen.queryByText("Pine Capital")).toBeNull()
    })
    expect(screen.getByText("Oak Endowment")).toBeTruthy()

    // Switch to second tab
    fireEvent.click(screen.getByRole("tab", { name: /Historical Decisions/i }))
    fireEvent.change(screen.getByLabelText("Filter table rows"), { target: { value: "" } })
    expect(await screen.findByText("Deferred to Q3")).toBeTruthy()
  })

  it("renders markdown preview with Preview/Raw toggle", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          path: ".powerpacks/exports/lps/audit.md",
          name: "audit.md",
          ext: "md",
          kind: "markdown",
          size_bytes: 512,
          modified_at: "2026-12-16T00:00:00Z",
          download_url: "/api/artifact/download?path=.powerpacks%2Fexports%2Flps%2Faudit.md",
          text: "# LP Audit\n\nVerified **3** rows.",
          truncated: false,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    )

    renderPane({ path: ".powerpacks/exports/lps/audit.md" })

    expect(await screen.findByRole("heading", { name: "LP Audit" })).toBeTruthy()
    fireEvent.click(screen.getByRole("button", { name: "Raw" }))
    expect(screen.getByText(/# LP Audit/)).toBeTruthy()
  })
})
