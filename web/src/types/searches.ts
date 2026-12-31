// Search JSON shapes, field for field with results_web/model.py dataclasses.

// model.py:31-36 and 658 fix the rendered groups.
export type SearchGroupKey = "send_worthy" | "chat_worthy" | "wrong_timing_relationship" | "passed"

// model.py:166 validates these decisions.
export type PinDecision = "introduce" | "review" | "not_supported"

export interface SearchCard {
  run_id: string
  title: string
  company: string
  status: string
  created_at: string
  updated_at: string
  search_version: string
  candidates: number
  ponds_run: number
  cost_usd: number
  pinned: number
  ce_scored: number
  score_5: number
  score_4: number
  score_3: number
}

export interface TeamMember {
  name: string
  title: string
  linkedin_url: string
  location: string
  started_on: string
}

export interface TeamSimilarity {
  rank: number
  candidate_count: number
  score: number
  method: string
  closest_names: string[]
}

export interface TraitScore {
  name: string
  score: number
  confidence: number
  reason: string
  meaning: string
  /** A filter the search applied: met by every result, written from a template, never LLM-scored. */
  hard: boolean
}

export interface Position {
  position_index: number
  title: string
  company: string
  company_url: string
  start_date: string
  end_date: string
  is_current: boolean
  description: string
  headcount: number
  stage: string
  funding: number
  // The company's logo from the local companies index; runs saved before it have none.
  logo_url: string
}

export interface Education {
  school: string
  degree: string
  field_of_study: string
  start_year: number
  end_year: number
}

export interface PondCandidate {
  person_id: string
  title: string
  company: string
  location: string
  avatar_url: string
  final_score: number
  traits: TraitScore[]
  name: string
  linkedin_url: string
  reasoning: string
  vertical_sources: string[]
  matched_positions: number[]
  summary: string
  profile_location: string
  positions: Position[]
  education: Education[]
  source_channel: string
  source_operator: string
  cross_encoder_score: number | null
  cross_encoder_score_1_to_5: number | null
  cross_encoder_score_type: string
  cross_encoder_threshold: number | null
  cross_encoder_passed: boolean | null
  cross_encoder_status: string
  // The person's own headline; the row shows it under their current role.
  headline: string
}

export interface CandidatePond {
  run_id: string
  pond_n: number
  query: string
}

export interface MoveLikelihood {
  label: string
  why: string
}

export interface CandidateJudgment {
  domain_score: number | null
  opportunity_cap: number | null
  overall_score: number | null
  domain_reason: string
  opportunity_reason: string
  company_context: string
  model: string
  status: string
}

export interface PinJudgment {
  decision: PinDecision | null
  reason: string
  model: string
  status: string
}

/** A filter's value as the search payload holds it: names, one line, a number or a toggle. */
export type FilterValue = string[] | string | number | boolean

/** One trait a search asked for: its value and the temporal it applies to. */
export interface Trait {
  value: string
  temporal: string
  meaning: string
  /** A filter shown as a trait (a hard trait); `keys` are the filters it stands for. */
  hard?: boolean
  keys?: string[]
}

export interface Pond {
  run_id: string
  pond_n: number
  query: string
  diagnosis: string
  move: string
  reviewed_count: number
  below_threshold: boolean
  result_count: number
  cost_usd: number
  candidates: PondCandidate[]
  /** A quick search records the filters and traits it ran with; a deep-search pond has none. */
  filters: Record<string, FilterValue>
  traits: Trait[]
}

export interface NetworkSource {
  channel: string
  total_interactions: number
  operator_count: number
}

export interface GmailAccountDetail {
  email: string
  interactions: number
}

export interface NetworkOperator {
  operator_id: string
  operator_name: string
  channels: string[]
  gmail_interactions: number | null
  message_interactions: number | null
  gmail_account_details: GmailAccountDetail[]
  /** This member's closeness to the person, 0-4; null when their install has not scored them. */
  warmth: number | null
}

export interface PersonAttribution {
  person_id: string
  sources: NetworkSource[]
  operators: NetworkOperator[]
  total_interactions: number
  /** The highest warmth among the members. */
  warmth: number | null
}

export interface Candidate {
  person_id: string
  name: string
  linkedin_url: string
  title: string
  company: string
  location: string
  avatar_url: string
  move_likelihood: MoveLikelihood | null
  why: string
  found_run: string
  found_pond: number
  found_query: string
  queries: string[]
  ponds: CandidatePond[]
  human_score: number | null
  human_note: string
  candidate_judgment: CandidateJudgment | null
  network_attribution: PersonAttribution | null
  taste_score: number | null
  pin_confidence: number | null
  pin_judgment: PinJudgment | null
  team_similarity: TeamSimilarity | null
}

export interface CandidateGroup {
  key: SearchGroupKey
  label: string
  candidates: Candidate[]
}

export interface SearchStep {
  id: string
  parent: string | null
  criteria: string | null
  query_type: string | null
  shown: number
  scored: number | null
  cost_usd: number
  created_at: string
  sql: string | null
}

export interface SearchResult {
  run_id: string
  title: string
  company: string
  created_at: string
  total_cost_usd: number
  ponds: Pond[]
  groups: CandidateGroup[]
  jd_text: string
  candidates: Candidate[]
  team: TeamMember[]
  team_fetched_at: string
  team_status: string
  steps: SearchStep[]
  current_step: string | null
  /** A Powerset-ranked search: how many people the API turned down (read apart, BadResultsPayload). */
  bad_count: number
  /** Its first good people are in and the rest are still downloading. */
  partial: boolean
  /** Workspace id when the search ran against a cloud workspace; omitted/null for local runs. */
  set_id?: string | null
}

/** The people a Powerset-ranked search turned down; "loading" while they download, "failed" when
 *  the download broke. */
export interface BadResultsPayload {
  status: "loading" | "ready" | "failed"
  candidates: PondCandidate[]
}

/** One person's full profile, fetched when the drawer opens: a set run's rows carry only their
 *  current and matched roles. */
export interface PersonProfile {
  headline: string
  summary: string
  positions: Position[]
  education: Education[]
}

export interface PersonPayload {
  profile: PersonProfile
}

export interface CatalogPayload {
  searches: SearchCard[]
}

// human_ratings.py:6-14 has numeric keys; JSON object keys are strings.
export interface Ratings {
  rubric: Record<string, string>
  legacy: Record<string, number>
}

export interface SearchRunPayload {
  search: SearchResult
  ratings: Ratings
}

export interface Tagged {
  tags: string[]
  assignments: Record<string, string[]>
}

export interface TagsPayload {
  tagged: Tagged | null
}

// POST /searches/feedback (results_web/server.py _save_feedback). A judgment without a scale
// was saved on the old ten-point rubric (human_ratings.convert_rating).
export interface HumanJudgment {
  score: number
  scale: 5 | 10
}

/** One feedback row. `person_id` is "" for feedback on the whole search; a judgment needs a person. */
export interface FeedbackRecord {
  run_id: string
  person_id: string
  comment: string
  human_judgment: HumanJudgment | null
}

/** The server's answer to a stored record: "submitted" reached Powerset; "saved_locally" did
 *  not, and `api` carries the sender's status ("needs_auth" when Powerset needs a sign-in). */
export type FeedbackReply =
  { ok: boolean; status: "submitted" } | { ok: boolean; status: "saved_locally"; api: { status: string } }

// search_scope.py: where chat searches by default.
export interface SearchSet {
  set_id: string
  name: string
  is_personal: boolean
  /** The signed-in account created it. */
  owned: boolean
  /** People a search of this set reaches. */
  person_count: number
}

export interface SearchScope {
  sets: SearchSet[]
  /** This Mac's local index, when it has one. */
  local_db: string | null
}

/** One member of a Powerset set (GET /v2/sets/{id}). */
export interface SetMember {
  user_id: string
  role: string
  name: string | null
  email: string | null
  /** People this member brings to the set. */
  person_count: number
  joined_at: string
}

/** One Powerset set with its members, for the Sets page. */
export interface SetDetail {
  id: string
  name: string
  /** Your role in it. */
  role: string
  member_count: number
  person_count: number
  members: SetMember[]
}

/** Where one chat searches, pinned at its first message: a set, or this Mac's local index. */
export type ChatScope = { set_id: string } | { local_db: string }
