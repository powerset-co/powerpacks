// The source families that have a pill: their names, one home for every page.

export type Channel = "gmail" | "imessage" | "whatsapp" | "linkedin" | "x" | "csv_import"

export interface ChannelMeta {
  title: string
}

export const CHANNELS: Readonly<Record<Channel, ChannelMeta>> = {
  gmail: { title: "Gmail" },
  imessage: { title: "iMessage" },
  whatsapp: { title: "WhatsApp" },
  linkedin: { title: "LinkedIn" },
  x: { title: "X" },
  csv_import: { title: "Contacts export" },
}

// Source names the search server sends that draw another family's pill: rendering.py shows
// twitter as X and phone under Messages, whose glyph is iMessage's.
const ALIASES: Readonly<Record<string, Channel>> = { twitter: "x", phone: "imessage" }

function isChannel(value: string): value is Channel {
  return Object.hasOwn(CHANNELS, value)
}

/** The family whose pill a source name draws, or null for a source with no pill. */
export function toChannel(value: string): Channel | null {
  return isChannel(value) ? value : (ALIASES[value] ?? null)
}

/** A row's source names as pill families, once each in first-seen order. The servers pass an
 *  unmapped channel name through unchanged (share model.py `_families`), so rows stay `string[]`. */
export function toChannels(values: readonly string[]): Channel[] {
  return [...new Set(values.map(toChannel).filter((channel) => channel !== null))]
}
