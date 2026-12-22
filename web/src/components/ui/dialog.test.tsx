import fs from "node:fs"
import path from "node:path"
import { useState } from "react"
import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger } from "./dialog"
import { Popover, PopoverContent, PopoverTrigger } from "./popover"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "./select"

class StubResizeObserver {
  observe = vi.fn()
  unobserve = vi.fn()
  disconnect = vi.fn()
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  document.body.style.pointerEvents = ""
})

function Harness() {
  return (
    <Dialog>
      <DialogTrigger>Rename search</DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Rename search</DialogTitle>
          <DialogDescription>Only the label changes.</DialogDescription>
        </DialogHeader>
      </DialogContent>
    </Dialog>
  )
}

function NestedSelectHarness() {
  const [open, setOpen] = useState(true)
  return (
    <>
      <button onClick={() => setOpen(false)}>Close externally</button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Edit Filters</DialogTitle>
            <DialogDescription>Nested select test.</DialogDescription>
          </DialogHeader>
          <Select defaultOpen defaultValue="metro_area">
            <SelectTrigger aria-label="Location kind">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="metro_area">Metro area</SelectItem>
              <SelectItem value="city">City</SelectItem>
            </SelectContent>
          </Select>
        </DialogContent>
      </Dialog>
    </>
  )
}

function NestedPopoverHarness() {
  return (
    <Dialog defaultOpen>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Edit Filters</DialogTitle>
          <DialogDescription>Nested popover test.</DialogDescription>
        </DialogHeader>
        <Popover modal={false} defaultOpen>
          <PopoverTrigger>Select seniority</PopoverTrigger>
          <PopoverContent>Seniority options</PopoverContent>
        </Popover>
      </DialogContent>
    </Dialog>
  )
}

describe("Dialog", () => {
  it("opens on its trigger, labelled by its title and described by its description", () => {
    render(<Harness />)
    expect(screen.queryByRole("dialog")).toBeNull()
    fireEvent.click(screen.getByRole("button", { name: "Rename search" }))
    const dialog = screen.getByRole("dialog", { name: "Rename search" })
    expect(dialog.getAttribute("data-state")).toBe("open")
    expect(dialog.getAttribute("aria-describedby")).toBe(screen.getByText("Only the label changes.").id)
  })

  it("closes on Escape", () => {
    render(<Harness />)
    fireEvent.click(screen.getByRole("button", { name: "Rename search" }))
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" })
    expect(screen.queryByRole("dialog")).toBeNull()
  })

  it("shares DismissableLayer with nested Select and restores body pointer-events on close", () => {
    vi.stubGlobal("ResizeObserver", StubResizeObserver)
    render(<NestedSelectHarness />)
    // Dialog and Select share one DismissableLayer context: Dialog yields pointer events while
    // Select is the top layer, and closing Dialog while Select is open clears body pointer-events.
    expect(document.body.style.pointerEvents).toBe("none")
    expect(screen.getByRole("dialog", { hidden: true }).style.pointerEvents).toBe("none")

    fireEvent.click(screen.getByRole("button", { name: "Close externally", hidden: true }))
    expect(screen.queryByRole("dialog", { hidden: true })).toBeNull()
    expect(document.body.style.pointerEvents).toBe("")
  })

  it("keeps a nested non-modal Popover interactive inside a modal Dialog", () => {
    vi.stubGlobal("ResizeObserver", StubResizeObserver)
    render(<NestedPopoverHarness />)
    const popover = screen.getByText("Seniority options")
    expect(popover.style.pointerEvents).toBe("auto")
  })

  it("bundles a single version of Radix layer and focus-scope singletons", () => {
    const webRoot = path.resolve(import.meta.dirname, "../../..")
    const pkgText = fs.readFileSync(path.join(webRoot, "package.json"), "utf8")
    const splitRadixDeps = [...pkgText.matchAll(/"(@radix-ui\/[^"]+)":/g)].map((m) => m[1])
    expect(splitRadixDeps).toEqual([])

    const lockfile = fs.readFileSync(path.join(webRoot, "pnpm-lock.yaml"), "utf8")
    const snapshots = lockfile.split("\nsnapshots:\n")[1] ?? ""
    expect(snapshots.length).toBeGreaterThan(0)
    for (const singleton of ["@radix-ui/react-dismissable-layer", "@radix-ui/react-focus-scope"]) {
      const escaped = singleton.replace("/", "\\/")
      const instances = new Set(
        [...snapshots.matchAll(new RegExp(`^  '${escaped}@([^']+)':`, "gm"))].map((m) => m[1]),
      )
      expect(
        instances.size,
        `${singleton} resolved to multiple instances: ${[...instances].join(", ")}`,
      ).toBe(1)
    }
  })
})
