import { afterEach, describe, expect, it, vi } from "vitest"

import { downloadArtifact } from "./artifacts"

const createDesc = Object.getOwnPropertyDescriptor(URL, "createObjectURL")
const revokeDesc = Object.getOwnPropertyDescriptor(URL, "revokeObjectURL")

describe("downloadArtifact", () => {
  afterEach(() => {
    delete window.__TAURI__
    if (createDesc) Object.defineProperty(URL, "createObjectURL", createDesc)
    else Reflect.deleteProperty(URL, "createObjectURL")
    if (revokeDesc) Object.defineProperty(URL, "revokeObjectURL", revokeDesc)
    else Reflect.deleteProperty(URL, "revokeObjectURL")
    vi.restoreAllMocks()
  })

  it("uses native save_artifact in desktop mode and reports cancel vs save", async () => {
    const invoke = vi
      .fn()
      .mockResolvedValueOnce("/Users/arthur/Downloads/outreach.csv")
      .mockResolvedValueOnce(null)
    window.__TAURI__ = {
      core: { invoke },
      event: { listen: vi.fn() },
    }

    const saved = await downloadArtifact(".powerpacks/exports/outreach.csv", "outreach.csv")
    expect(saved).toEqual({ saved: true })
    expect(invoke).toHaveBeenCalledWith("save_artifact", {
      path: ".powerpacks/exports/outreach.csv",
    })

    const cancelled = await downloadArtifact(".powerpacks/exports/outreach.csv", "outreach.csv")
    expect(cancelled).toEqual({ saved: false })
  })

  it("falls back to Blob download in browsers or older desktop shells", async () => {
    window.__TAURI__ = {
      core: { invoke: vi.fn().mockRejectedValue("Command save_artifact not found") },
      event: { listen: vi.fn() },
    }
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("Group,Emails\nOak,5\n", { status: 200 }))
    const createObjectURL = vi.fn().mockReturnValue("blob:test-artifact")
    Object.defineProperty(URL, "createObjectURL", {
      value: createObjectURL,
      configurable: true,
      writable: true,
    })
    Object.defineProperty(URL, "revokeObjectURL", {
      value: vi.fn(),
      configurable: true,
      writable: true,
    })
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(vi.fn())

    const result = await downloadArtifact(".powerpacks/exports/outreach.csv", "outreach.csv")
    expect(result).toEqual({ saved: true })
    expect(fetchSpy).toHaveBeenCalledWith(
      "/api/artifact/download?path=.powerpacks%2Fexports%2Foutreach.csv",
      { cache: "no-store" },
    )
    expect(createObjectURL).toHaveBeenCalledTimes(1)
    expect(clickSpy).toHaveBeenCalledTimes(1)
  })
})
