import { body, failure } from "@/lib/api/http"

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

/** Downloads an artifact through a Blob URL so both browser and Tauri desktop webviews save it cleanly. */
export async function downloadArtifact(path: string, filename: string): Promise<void> {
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
  // Delay revoking the Blob URL so WebKit / Tauri desktop webviews finish initiating the save.
  setTimeout(() => URL.revokeObjectURL(url), 60_000)
}
