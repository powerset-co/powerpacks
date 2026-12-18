export interface DeepContextSourceInfo {
  available: boolean
  path: string
  people: number
  facts: number
  labels: number
  error: string | null
}

export interface GmailSourceInfo {
  available: boolean
  path: string
  messages: number
  conversations: number
  error: string | null
}

export interface WhatsAppSourceInfo {
  available: boolean
  path: string
  messages: number
  chats: number
  error: string | null
}

export interface IMessageSourceInfo {
  available: boolean
  exists: boolean
  permission_needed: boolean
  path: string
  messages: number
  chats: number
  error: string | null
}

export interface LogbookSourceInfo {
  available: boolean
  path: string
  entries: number
}

export interface MemorySources {
  deep_context: DeepContextSourceInfo
  gmail: GmailSourceInfo
  whatsapp: WhatsAppSourceInfo
  imessage: IMessageSourceInfo
  logbook: LogbookSourceInfo
  estimated_seconds: number
}

export interface MemoryStats {
  schema_version: string
  entities: number
  threads: number
  human_threads: number
  automated_threads: number
  facts: number
  channels: Record<string, number>
  db_bytes: number
  built_at: string
  build_seconds: number
  complete: boolean
}

export interface MemoryProgress {
  status: string
  mode?: string
  stage: string
  done: number
  total: number
  percent: number
  message: string
  started_at: string
  updated_at?: string
  elapsed_seconds: number
  error?: string | null
}

export interface MemoryStatus {
  built: boolean
  building: boolean
  db_exists: boolean
  sources: MemorySources
  stats: MemoryStats | null
  progress: MemoryProgress | null
  error: string | null
}

export type MemoryScope = "all" | "people" | "threads"
export type MemoryChannel = "all" | "gmail" | "whatsapp" | "imessage"

export interface MemoryParticipant {
  name: string
  address: string
  parent_id: string
}

export interface MemoryThreadEvidence {
  thread_id: string
  channel: string
  subject: string
  snippet_html: string
  last_at: string
  is_two_way: boolean
  score: number
}

export interface MemoryPersonHit {
  parent_id: string
  display_name: string
  aliases: string[]
  title: string
  company: string
  headline: string
  location: string
  school: string
  linkedin_url: string
  warmth: number
  relationship_kind: string
  labels: string[]
  tags: string[]
  summary: string
  snippet_html: string
  thread_count: number
  two_way_threads: number
  last_interaction_at: string
  channels: string[]
  has_logbook: boolean
  logbook_slug: string
  matching_threads: MemoryThreadEvidence[]
  score: number
}

export interface MemoryThreadHit {
  thread_id: string
  channel: string
  subject: string
  participants: MemoryParticipant[]
  snippet: string
  snippet_html: string
  message_count: number
  sent_count: number
  is_two_way: boolean
  is_automated: boolean
  first_at: string
  last_at: string
  gmail_url: string | null
  score: number
}

export interface MemoryQueryPlan {
  mode: string
  layers: string[]
  terms: string[]
  hide_automated: boolean
  channel: string
  from_filter: string
  in_filter: string
}

export interface MemorySearchResponse {
  query: string
  took_ms: number
  plan: MemoryQueryPlan
  people: MemoryPersonHit[]
  threads: MemoryThreadHit[]
}

export interface MemoryEntityFact {
  kind: string
  text: string
  event_date: string
  source: string
}

export interface MemoryPersonThreadSummary {
  thread_id: string
  channel: string
  subject: string
  participants: MemoryParticipant[]
  snippet: string
  message_count: number
  sent_count: number
  is_two_way: boolean
  is_automated: boolean
  first_at: string
  last_at: string
  gmail_url: string | null
}

export interface MemoryPersonDetail {
  parent_id: string
  display_name: string
  aliases: string[]
  emails: string[]
  phones: string[]
  linkedin_url: string
  public_identifier: string
  headline: string
  title: string
  company: string
  location: string
  school: string
  warmth: number
  relationship_kind: string
  labels: string[]
  tags: string[]
  summary: string
  thread_count: number
  two_way_threads: number
  last_interaction_at: string
  channels: string[]
  has_logbook: boolean
  logbook_slug: string
  facts: MemoryEntityFact[]
  threads: MemoryPersonThreadSummary[]
}

export interface MemoryLinkedPerson {
  parent_id: string
  display_name: string
  warmth: number
  company: string
  title: string
}

export interface MemoryVerbatimMessage {
  id: string
  sender: string
  sender_address: string
  is_from_me: boolean
  sent_at: string
  subject: string
  body: string
}

export interface MemoryThreadDetail {
  thread_id: string
  channel: string
  subject: string
  participants: MemoryParticipant[]
  linked_people: MemoryLinkedPerson[]
  message_count: number
  sent_count: number
  is_two_way: boolean
  is_automated: boolean
  first_at: string
  last_at: string
  snippet: string
  body_excerpt: string
  gmail_url: string | null
  messages: MemoryVerbatimMessage[]
  truncated: boolean
  verbatim_unavailable: string | null
}
