// Detects local Powerpacks artifact paths (.csv, .xlsx, .md, .json, etc.) inside chat replies
// so clicking them—or their artifact cards below a message—opens the side preview pane.

const ARTIFACT_EXTS = new Set([
  "csv",
  "tsv",
  "xlsx",
  "md",
  "markdown",
  "json",
  "jsonl",
  "txt",
  "yaml",
  "yml",
  "log",
])

export interface ArtifactRef {
  /** Normalized repo-relative path starting with `.powerpacks/`. */
  path: string
  /** File basename, e.g. `lp_outreach.csv`. */
  name: string
  /** Lowercase extension without dot, e.g. `csv`, `xlsx`, `md`. */
  ext: string
  /** Compact parent folder relative to `.powerpacks/`, e.g. `exports/lps`. */
  folder: string
}

/**
 * Normalizes a local `.powerpacks/...` artifact reference (relative path, absolute path containing
 * `/.powerpacks/`, or `file://` URL) into `.powerpacks/...`. Returns null if not a supported
 * artifact file inside `.powerpacks/`.
 */
export function parseArtifactPath(raw: string): string | null {
  let cleaned = raw.trim()
  if (!cleaned) return null
  if (cleaned.startsWith("file://")) {
    try {
      cleaned = decodeURIComponent(new URL(cleaned).pathname)
    } catch {
      return null
    }
  }
  const hash = cleaned.indexOf("#")
  if (hash !== -1) cleaned = cleaned.slice(0, hash)
  cleaned = cleaned.replace(/[),.;:]+$/, "")
  const marker = cleaned.lastIndexOf(".powerpacks/")
  if (marker === -1) return null
  // Require `.powerpacks/` to start at beginning or immediately after `/` (never `foo.powerpacks/`).
  if (marker > 0 && cleaned[marker - 1] !== "/") return null
  const rel = cleaned.slice(marker)
  if (rel.includes("..") || /\s/.test(rel)) return null
  const dot = rel.lastIndexOf(".")
  if (dot === -1) return null
  const ext = rel.slice(dot + 1).toLowerCase()
  if (!ARTIFACT_EXTS.has(ext)) return null
  return rel
}

export function artifactRefFromPath(path: string): ArtifactRef {
  const parts = path.split("/")
  const name = parts.at(-1) ?? path
  const dot = name.lastIndexOf(".")
  const ext = dot === -1 ? "" : name.slice(dot + 1).toLowerCase()
  const folder = parts.slice(1, -1).join("/")
  return { path, name, ext, folder }
}

const LINK_RE = /\[[^\]]+\]\(([^)\s]+)\)/g
const CODE_RE = /`([^`\n]+)`/g
const BARE_RE = /(?:file:\/\/[^\s)]+|(?:\/[^\s)]+)?\.powerpacks\/[^\s)`"'<>]+)/g

/** Extracts unique artifact files referenced in an agent message, preserving first-seen order. */
export function extractArtifacts(text: string): ArtifactRef[] {
  const seen = new Set<string>()
  const out: ArtifactRef[] = []
  const add = (candidate: string) => {
    const normalized = parseArtifactPath(candidate)
    if (!normalized || seen.has(normalized)) return
    seen.add(normalized)
    out.push(artifactRefFromPath(normalized))
  }
  for (const match of text.matchAll(LINK_RE)) {
    if (match[1]) add(match[1])
  }
  for (const match of text.matchAll(CODE_RE)) {
    if (match[1]) add(match[1])
  }
  for (const match of text.matchAll(BARE_RE)) {
    if (match[0]) add(match[0])
  }
  return out
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}
