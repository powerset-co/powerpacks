const DATE_FMT = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
})

const SHORT_DATE_FMT = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
})

const DATETIME_FMT = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  hour: "numeric",
  minute: "2-digit",
})

export function formatBytes(bytes: number): string {
  if (bytes <= 0) return "0 B"
  if (bytes < 1024) return `${bytes} B`
  const kb = bytes / 1024
  if (kb < 1024) return `${kb.toFixed(0)} KB`
  const mb = kb / 1024
  if (mb < 1024) return `${mb.toFixed(1)} MB`
  return `${(mb / 1024).toFixed(2)} GB`
}

export function formatCount(n: number): string {
  return n.toLocaleString("en-US")
}

export function formatDuration(seconds: number): string {
  if (seconds < 1) return "<1s"
  if (seconds < 60) return `~${Math.round(seconds)}s`
  const mins = Math.floor(seconds / 60)
  const rem = Math.round(seconds % 60)
  return rem > 0 ? `~${mins}m ${rem}s` : `~${mins}m`
}

export function formatRelativeDate(iso: string): string {
  if (!iso) return ""
  const parsed = new Date(iso)
  if (Number.isNaN(parsed.getTime())) return iso.slice(0, 10)
  const now = new Date()
  const diffDays = Math.floor((now.getTime() - parsed.getTime()) / 86_400_000)
  if (diffDays === 0) return "Today"
  if (diffDays === 1) return "Yesterday"
  if (diffDays > 1 && diffDays < 7) return `${diffDays}d ago`
  if (parsed.getFullYear() === now.getFullYear()) return SHORT_DATE_FMT.format(parsed)
  return DATE_FMT.format(parsed)
}

export function formatDateTime(iso: string): string {
  if (!iso) return ""
  const parsed = new Date(iso)
  if (Number.isNaN(parsed.getTime())) return iso
  return DATETIME_FMT.format(parsed)
}

export function formatLabel(label: string): string {
  if (label === "lp") return "LP"
  return label.replace(/_/g, " ").replace(/\b\w/g, (ch) => ch.toUpperCase())
}

export function channelLabel(channel: string): string {
  if (channel === "gmail") return "Gmail"
  if (channel === "whatsapp") return "WhatsApp"
  if (channel === "imessage") return "iMessage"
  return channel
}
