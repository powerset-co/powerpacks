import { body, failure } from "@/lib/api/http"
import { invoke, isDesktop } from "@/lib/desktop"

export interface ArtifactSheet {
  name: string
  head: string[]
  rows: string[][]
  total_rows: number
  truncated: boolean
}

export interface ArtifactPreview {
  path: string
  name: string
  ext: string
  kind: "table" | "markdown" | "json" | "text"
  size_bytes: number
  modified_at: string
  download_url: string
  sheets?: ArtifactSheet[]
  text?: string
  truncated?: boolean
}

export function artifactKey(path: string) {
  return ["artifact", "preview", path] as const
}

export function artifactDownloadUrl(path: string): string {
  return `/api/artifact/download?path=${encodeURIComponent(path)}`
}

export async function fetchArtifactPreview(path: string, signal?: AbortSignal): Promise<ArtifactPreview> {
  const response = await fetch(`/api/artifact/preview?path=${encodeURIComponent(path)}`, {
    signal,
    cache: "no-store",
  })
  if (!response.ok) throw await failure(response, "Couldn't load file preview.")
  return body<ArtifactPreview>(response)
}

/**
 * Downloads an artifact. Inside the desktop app, prefers the native Save As dialog (`save_artifact`)
 * so macOS WKWebView saves reliably; falls back to a Blob download in plain browsers or older
 * desktop binaries without the command.
 */
export async function downloadArtifact(path: string, filename: string): Promise<{ saved: boolean }> {
  if (isDesktop()) {
    try {
      const savedPath = await invoke("save_artifact", { path })
      return { saved: typeof savedPath === "string" && savedPath.length > 0 }
    } catch (error: unknown) {
      const msg = error instanceof Error ? error.message : String(error)
      // Older desktop shell binary without save_artifact: fall through to Blob download.
      if (!msg.includes("save_artifact")) throw error
    }
  }
  const response = await fetch(artifactDownloadUrl(path), { cache: "no-store" })
  if (!response.ok) throw await failure(response, "Couldn't download file.")
  const blob = await response.blob()
  const url = URL.createObjectURL(blob)
  const link = document.createElement("a")
  link.href = url
  link.download = filename
  document.body.append(link)
  link.click()
  link.remove()
  // Delay revoking the Blob URL so WebKit finishes initiating the save.
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
  return { saved: true }
}
