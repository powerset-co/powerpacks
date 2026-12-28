// Every filter a person can set on a prepared search, with the control each one is edited through.
// expand payload's `role_search_filters` keys; the skill writes them back under the same names.

import { FUNDING_STAGES as STAGES, SENIORITY_BANDS as BANDS } from "./companyFilters"
import type { FilterValue } from "@/types/searches"

import { ENTITY_TYPES, SECTOR_TYPES } from "./companyFilters"

/** The seniority bands the index knows, most senior first on the card. */
export const SENIORITY_BANDS = BANDS.map((band) => band.id).reverse()

export const DEGREE_LEVELS = ["Bachelors", "Masters", "MBA", "PhD", "MD", "JD"]

/** The funding stages, earliest first. */
export const FUNDING_STAGES = Object.keys(STAGES)

export const TEMPORALS = ["all", "current", "past"]

export type Control =
  /** A list of names: chips with inline edit and remove, and an add field (or a picker). */
  | { kind: "chips"; key: string; options?: string[]; readonly?: boolean }
  /** Several lists shown as one row, each chip labeled by its kind: the person's locations. */
  | { kind: "kinds"; keys: Record<string, string> }
  /** One line of text. */
  | { kind: "text"; key: string }
  /** A min and a max. */
  /** A min and a max; `scale` shows a number divided by it (dollars as millions). */
  | { kind: "pair"; keys: [string, string]; type: "number" | "date"; scale?: number }
  /** A min and a max from a vocabulary. */
  | { kind: "select-pair"; keys: [string, string]; options: string[] }
  /** A yes/no. */
  | { kind: "toggle"; key: string }

export interface Field {
  label: string
  control: Control
}

const LOCATION_KINDS = {
  metro_areas: "metro",
  cities: "city",
  states: "state",
  countries: "country",
  macro_regions: "region",
}

const COMPANY_LOCATION_KINDS = {
  company_metro_areas: "metro",
  company_cities: "city",
  company_states: "state",
  company_countries: "country",
  company_macro_regions: "region",
}

export const FIELDS: Field[] = [
  {
    label: "Seniority",
    control: { kind: "chips", key: "seniority_bands", options: SENIORITY_BANDS },
  },
  { label: "Keywords", control: { kind: "chips", key: "bm25_queries" } },
  { label: "Role query", control: { kind: "text", key: "semantic_query" } },
  { label: "Role ids", control: { kind: "chips", key: "role_ids", readonly: true } },
  { label: "Tracks", control: { kind: "chips", key: "role_tracks", readonly: true } },
  {
    label: "Years",
    control: { kind: "pair", keys: ["years_experience_min", "years_experience_max"], type: "number" },
  },
  { label: "Age", control: { kind: "pair", keys: ["age_min", "age_max"], type: "number" } },
  {
    label: "Position dates",
    control: { kind: "pair", keys: ["position_after_date", "position_before_date"], type: "date" },
  },
  { label: "Location", control: { kind: "kinds", keys: LOCATION_KINDS } },
  { label: "Companies", control: { kind: "chips", key: "company_names" } },
  { label: "Company ids", control: { kind: "chips", key: "company_ids", readonly: true } },
  {
    label: "Company query",
    control: { kind: "chips", key: "company_semantic_queries", readonly: true },
  },
  { label: "Investors", control: { kind: "chips", key: "investor_names" } },
  { label: "Company location", control: { kind: "kinds", keys: COMPANY_LOCATION_KINDS } },
  { label: "Sector", control: { kind: "chips", key: "sector_types" } },
  { label: "Entity type", control: { kind: "chips", key: "entity_types" } },
  {
    label: "Stage",
    control: {
      kind: "select-pair",
      keys: ["funding_stage_min", "funding_stage_max"],
      options: FUNDING_STAGES,
    },
  },
  {
    label: "Funding ($M)",
    control: {
      kind: "pair",
      keys: ["funding_amount_min", "funding_amount_max"],
      type: "number",
      scale: 1_000_000,
    },
  },
  {
    label: "Headcount",
    control: { kind: "pair", keys: ["headcount_min", "headcount_max"], type: "number" },
  },
  {
    label: "Valuation ($M)",
    control: { kind: "pair", keys: ["valuation_min", "valuation_max"], type: "number", scale: 1_000_000 },
  },
  {
    label: "Founded",
    control: { kind: "pair", keys: ["founded_year_min", "founded_year_max"], type: "number" },
  },
  {
    label: "Last funding",
    control: { kind: "pair", keys: ["last_funding_after", "last_funding_before"], type: "date" },
  },
  { label: "Stages", control: { kind: "chips", key: "stages" } },
  { label: "Company stages", control: { kind: "chips", key: "company_stages" } },
  { label: "Stage name", control: { kind: "text", key: "stage" } },
  { label: "YC batches", control: { kind: "chips", key: "yc_batches" } },
  { label: "Accelerators", control: { kind: "chips", key: "accelerators" } },
  { label: "Schools", control: { kind: "chips", key: "education_names" } },
  {
    label: "School ids",
    control: { kind: "chips", key: "education_ids", readonly: true },
  },
  { label: "Fields of study", control: { kind: "chips", key: "fields_of_study" } },
  {
    label: "Degree",
    control: { kind: "chips", key: "degree_levels", options: DEGREE_LEVELS },
  },
  {
    label: "Graduation year",
    control: { kind: "pair", keys: ["graduation_year_min", "graduation_year_max"], type: "number" },
  },
  {
    label: "X followers",
    control: { kind: "pair", keys: ["x_followers_min", "x_followers_max"], type: "number" },
  },
  {
    label: "LinkedIn followers",
    control: { kind: "pair", keys: ["li_followers_min", "li_followers_max"], type: "number" },
  },
  {
    label: "LinkedIn connections",
    control: { kind: "pair", keys: ["li_connections_min", "li_connections_max"], type: "number" },
  },
  {
    label: "Instagram followers",
    control: { kind: "pair", keys: ["ig_followers_min", "ig_followers_max"], type: "number" },
  },
  {
    label: "With you",
    control: { kind: "pair", keys: ["operator_interaction_min", "operator_interaction_max"], type: "number" },
  },
  {
    label: "With the workspace",
    control: { kind: "pair", keys: ["set_interaction_min", "set_interaction_max"], type: "number" },
  },
  { label: "Tech skills", control: { kind: "chips", key: "tech_skills" } },
]

/** The payload keys a field edits. */
export function fieldKeys(field: Field): string[] {
  const control = field.control
  switch (control.kind) {
    case "kinds":
      return Object.keys(control.keys)
    case "pair":
    case "select-pair":
      return [...control.keys]
    case "chips":
    case "text":
    case "toggle":
      return [control.key]
  }
}

/** A row under Other for a key the table doesn't name, with the control its value's shape needs. */
export function fieldFor(key: string, value: FilterValue | null | undefined): Field {
  const words = key.replaceAll("_", " ")
  const label = `${words.charAt(0).toUpperCase()}${words.slice(1)}`
  if (Array.isArray(value)) return { label, control: { kind: "chips", key } }
  if (typeof value === "boolean") return { label, control: { kind: "toggle", key } }
  return { label, control: { kind: "text", key } }
}

/** The filters by key: a key's value as the payload holds it, or null once removed. */
export type Values = Map<string, FilterValue | null>

/** True when any of the field's keys holds a value in `values`. */
export function fieldHasValue(field: Field, values: Values): boolean {
  return fieldKeys(field).some((key) => {
    const value = values.get(key)
    return value !== null && value !== undefined && !(Array.isArray(value) && value.length === 0)
  })
}

/**
 * The fields with a value now or as prepared (an emptied row stays until the card sends), in the
 * table's order, then any key the table doesn't name.
 */
export function filledFields(values: Values, prepared: Values): Field[] {
  const known = FIELDS.filter((field) => fieldHasValue(field, values) || fieldHasValue(field, prepared))
  const named = new Set(FIELDS.flatMap(fieldKeys))
  const other = [...values.keys()]
    .filter((key) => !named.has(key))
    .map((key) => fieldFor(key, values.get(key) ?? prepared.get(key)))
  return [...known, ...other]
}

/** A list value's names; a single name as a one-item list; nothing for the rest. */
export function names(value: FilterValue | null | undefined): string[] {
  if (Array.isArray(value)) return value
  return typeof value === "string" && value.trim() !== "" ? [value] : []
}

/** A one-line value as text; nothing for a list or an absent key. */
export function scalar(value: FilterValue | null | undefined): string {
  return value === null || value === undefined || Array.isArray(value) ? "" : String(value)
}

// What the search preview shows, as the cloud app's filter preview (network-search-app
// PowerSearchV2) shows it: the chat's search card and a saved run's panel both read these.

/** The three rows the cloud app shows first, in its order, by the key each edits. */
export const ROLE_QUERY = "semantic_query"
export const SENIORITY = "seniority_bands"
export const KEYWORDS = "bm25_queries"
export const LEAD_KEYS = [ROLE_QUERY, SENIORITY, KEYWORDS]

/**
 * Kept in the search but not shown, as the cloud app's filter preview hides them (its
 * `HIDDEN_FILTER_KEYS`, under our key names): the role ids (the role reads from Role Query and Role
 * Keywords), the role tracks, the company queries, customer types, tech skills, graduation years,
 * the current-only flags and the role/company passthroughs. They still go with the search, and Edit
 * Filters edits them.
 */
export const HIDDEN_KEYS = new Set([
  "role_ids",
  "role_agent_ids",
  "role_departments",
  "role_tracks",
  "is_current",
  "is_current_role",
  "is_current_company",
  "include_investors",
  "include_advisors",
  "include_board",
  "role_adjacent_patterns",
  "role_core_patterns",
  "company_semantic_queries",
  "company_semantic_query",
  "company_adjacency_queries",
  "company_sector_strategy",
  "customer_types",
  "technology_types",
  "role_query_type",
  "role_function",
  "seniority_intent",
  "csuite_shortcut_role_id",
  "tech_skills",
  "graduation_year_min",
  "graduation_year_max",
  "education_op",
])

/** True when the preview shows the field: none of its keys is hidden. */
export function previewShows(field: Field): boolean {
  return !fieldKeys(field).some((key) => HIDDEN_KEYS.has(key))
}

/** A field's row title in the preview: its label in title case; the keywords are the role's. */
export function previewTitle(field: Field): string {
  if (field.control.kind === "chips" && field.control.key === KEYWORDS) return "Role Keywords"
  if (field.control.kind === "pair" && field.control.keys[0] === "years_experience_min") return "Experience"
  return field.label.replace(/\b[a-z]/g, (letter) => letter.toUpperCase())
}

/** A min and a max as one line; an unset bound reads "any". */
export function range(low: string, high: string): string {
  return `${low === "" ? "any" : low} – ${high === "" ? "any" : high}`
}

/** A pair as the cloud app's pills read: years of experience and age in its words, else "low – high". */
export function pairText(key: string, low: string, high: string): string {
  if (key === "years_experience_min")
    return low && high ? `${low}–${high} years` : low ? `${low}+ years` : `≤ ${high} years`
  if (key === "age_min") return low && high ? `${low}–${high} years old` : low ? `${low}+` : `≤ ${high}`
  return range(low, high)
}

/** The only filters the preview shows as rows; every other filter shows as a hard trait. */
export const FILTER_ROWS = [SENIORITY, KEYWORDS]

/** A field's value in one line, as a derived hard trait reads it. */
export function fieldText(field: Field, values: Values): string {
  const control = field.control
  switch (control.kind) {
    case "chips": {
      const labels =
        control.key === "sector_types"
          ? SECTOR_TYPES
          : control.key === "entity_types"
            ? ENTITY_TYPES
            : undefined
      return names(values.get(control.key))
        .map((item) => (labels ? (labels[item] ?? item) : item))
        .join(", ")
    }
    case "kinds":
      return Object.keys(control.keys)
        .flatMap((key) => names(values.get(key)))
        .join(", ")
    case "text":
      return scalar(values.get(control.key))
    case "toggle":
      return values.get(control.key) === true ? "yes" : "no"
    case "select-pair":
      return range(scalar(values.get(control.keys[0])), scalar(values.get(control.keys[1])))
    case "pair": {
      const shown = (key: string) => {
        const value = values.get(key)
        return control.scale && typeof value === "number" ? String(value / control.scale) : scalar(value)
      }
      return pairText(control.keys[0], shown(control.keys[0]), shown(control.keys[1]))
    }
  }
}

export type HardTraitTemporalKind = "location" | "company"

/** Person location filter keys whose hard trait carries person-location temporal scope. */
export const PERSON_LOCATION_KEYS = new Set(Object.keys(LOCATION_KINDS))

/** Company-scoped filter keys whose hard traits share `is_current_company` temporal scope. */
export const COMPANY_TEMPORAL_KEYS = new Set([
  "company_names",
  "company_ids",
  "investor_names",
  ...Object.keys(COMPANY_LOCATION_KINDS),
  "sector_types",
  "entity_types",
  "technology_types",
  "customer_types",
  "customer_type",
  "funding_stage_min",
  "funding_stage_max",
  "stages",
  "company_stages",
  "stage",
  "funding_amount_min",
  "funding_amount_max",
  "valuation_min",
  "valuation_max",
  "headcount_min",
  "headcount_max",
  "founded_year_min",
  "founded_year_max",
  "last_funding_after",
  "last_funding_before",
  "yc_batches",
  "accelerators",
])

/** Which canonical temporal axis a hard trait's filter keys belong to, if any. */
export function hardTraitTemporalKind(keys: readonly string[]): HardTraitTemporalKind | undefined {
  if (keys.some((key) => PERSON_LOCATION_KEYS.has(key))) return "location"
  if (keys.some((key) => COMPANY_TEMPORAL_KEYS.has(key))) return "company"
  return undefined
}

/** Canonical company temporal scope derived from `is_current_company` (true/false/null). */
export function companyTemporalFromValues(values: Values): "current" | "past" | "all" {
  const current = values.get("is_current_company")
  if (current === true) return "current"
  if (current === false) return "past"
  return "all"
}

/** Canonical `is_current_company` filter value for a company temporal scope. */
export function companyFilterForTemporal(temporal: string): boolean | null {
  if (temporal === "current") return true
  if (temporal === "past") return false
  return null
}

function normalizeTemporal(temporal: string | undefined): string | undefined {
  return temporal === "current" || temporal === "past" || temporal === "all" ? temporal : undefined
}

/** A filter as the card shows it: a hard trait's text, filter keys, and temporal scope. */
export interface FilterTrait {
  value: string
  keys: string[]
  temporal: string
  temporalKind?: HardTraitTemporalKind
}

/**
 * The filters as hard traits, in order: each hard trait the search was prepared with, in its own
 * words while its filters are as prepared (re-read from the values once edited), then any other
 * filter set (by Edit Filters, or on a search saved before hard traits) as "Label: values". The
 * filter rows (Seniority, Role Keywords), the role query and the hidden keys make none.
 */
export function filterTraits(
  traits: readonly {
    value: string
    temporal?: string
    meaning?: string
    hard?: boolean
    keys?: string[]
  }[],
  values: Values,
  prepared: Values,
  softTraits?: readonly { value: string; temporal?: string; meaning?: string; hard?: boolean }[],
): FilterTrait[] {
  const filled = (key: string) => {
    const value = values.get(key)
    return value !== null && value !== undefined && !(Array.isArray(value) && value.length === 0)
  }
  const softPool = (softTraits ?? traits).filter((trait) => !trait.hard)
  const companyTemporal = companyTemporalFromValues(values)
  const companyTemporalChanged = companyTemporal !== companyTemporalFromValues(prepared)

  const makeTrait = (value: string, keys: string[], preparedTemporal?: string): FilterTrait => {
    const temporalKind = hardTraitTemporalKind(keys)
    let temporal: string
    if (temporalKind === "company") {
      temporal = companyTemporal
    } else if (temporalKind === "location") {
      const mirrored = softPool.find((soft) =>
        isSoftMirroredByHard(soft.value, { value, keys }, soft.meaning),
      )
      temporal = normalizeTemporal(mirrored?.temporal) ?? normalizeTemporal(preparedTemporal) ?? "current"
    } else {
      temporal = normalizeTemporal(preparedTemporal) ?? "all"
    }
    return temporalKind ? { value, keys, temporal, temporalKind } : { value, keys, temporal }
  }

  const derived = (field: Field, preparedTemporal?: string): FilterTrait =>
    makeTrait(`${previewTitle(field)}: ${fieldText(field, values)}`, fieldKeys(field), preparedTemporal)

  const out: FilterTrait[] = []
  const covered = new Set<string>()
  for (const trait of traits) {
    if (!trait.hard) continue
    const keys = trait.keys ?? []
    keys.forEach((key) => covered.add(key))
    if (!keys.some(filled)) continue
    const temporalKind = hardTraitTemporalKind(keys)
    const sameKeys = keys.every(
      (key) => JSON.stringify(values.get(key) ?? null) === JSON.stringify(prepared.get(key) ?? null),
    )
    const same = sameKeys && !(temporalKind === "company" && companyTemporalChanged)
    if (same) {
      out.push(makeTrait(trait.value, keys, trait.temporal))
    } else {
      const matching = FIELDS.filter(
        (field) => fieldKeys(field).some((key) => keys.includes(key)) && fieldHasValue(field, values),
      )
      if (matching.length > 0) {
        out.push(...matching.map((field) => derived(field, trait.temporal)))
      } else if (sameKeys) {
        out.push(makeTrait(trait.value, keys, trait.temporal))
      }
    }
  }
  const sectorStrategy = String(values.get("company_sector_strategy") ?? "")
    .trim()
    .toLowerCase()
  const softSector = sectorStrategy === "soft_union" || sectorStrategy === "staged"
  const shown = (field: Field) =>
    previewShows(field) &&
    !(field.control.kind === "chips" && field.control.readonly) &&
    !(softSector && fieldKeys(field).includes("sector_types")) &&
    !fieldKeys(field).some((key) => key === ROLE_QUERY || FILTER_ROWS.includes(key) || covered.has(key))
  out.push(
    ...filledFields(values, values)
      .filter((field) => shown(field) && fieldHasValue(field, values))
      .map((field) => derived(field)),
  )
  return out
}

const BOILERPLATE_WORDS = new Set([
  "a",
  "an",
  "at",
  "attended",
  "backed",
  "based",
  "by",
  "college",
  "company",
  "companies",
  "currently",
  "for",
  "from",
  "graduated",
  "has",
  "in",
  "is",
  "lived",
  "lives",
  "living",
  "located",
  "of",
  "school",
  "studied",
  "the",
  "to",
  "university",
  "went",
  "worked",
  "works",
])

function contentWords(text: string): string[] {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim()
    .split(/\s+/)
    .filter((word) => word.length > 1 && !BOILERPLATE_WORDS.has(word))
}

const COMPANY_LOCATION_KEYS = new Set(Object.keys(COMPANY_LOCATION_KINDS))
const COMPANY_LOCATION_TEXT = /\b(?:compan(?:y|ies)|employers?|headquartered|hq)\b/i
const PERSON_LOCATION_PREFIX = /^(?:based|lives?|lived|living|located)\s+in\b/i

/**
 * True when a soft trait is purely a visual restatement of one active hard trait pill on the card
 * (UI-only dedupe; the soft trait still stays in the payload for backend scoring).
 *
 * Conservative by design: multi-entity OR hard traits ("Google or Stripe"), bundled soft traits
 * ("Founder of a fintech company", "CS degree from Stanford"), and cross-axis person vs. company
 * location pairs ("Based in San Francisco" vs. "Company based in San Francisco") are never conflated.
 */
export function isSoftMirroredByHard(
  softValue: string,
  hard: Pick<FilterTrait, "value" | "keys">,
  softMeaning?: string,
): boolean {
  const softNorm = softValue.trim().toLowerCase()
  const hardNorm = hard.value.trim().toLowerCase()
  if (!softNorm || !hardNorm) return false
  const meaning = softMeaning?.trim().toLowerCase()
  const hardKind = hardTraitTemporalKind(hard.keys)
  const isCompanyLocation = hard.keys.some((key) => COMPANY_LOCATION_KEYS.has(key))
  if (hardKind === "location") {
    if (meaning === "company" || meaning === "investor" || COMPANY_LOCATION_TEXT.test(softNorm)) return false
  } else if (isCompanyLocation) {
    if (!COMPANY_LOCATION_TEXT.test(softNorm) && meaning !== "company") return false
  } else if (hardKind === "company") {
    if (meaning === "location" || PERSON_LOCATION_PREFIX.test(softNorm)) return false
  }
  if (softNorm === hardNorm) return true
  if (
    hard.keys.some((key) => key === "age_min" || key === "age_max") &&
    (/\b(age|years?\s+old)\b/i.test(softNorm) || /^(under|over)\s+\d+\b/i.test(softNorm))
  ) {
    return true
  }
  // Never collapse against a multi-value OR hard trait ("Google or Stripe").
  if (hardNorm.includes(" or ")) return false
  const softWords = contentWords(softNorm)
  if (softWords.length === 0) return false
  const hardWordSet = new Set(contentWords(hardNorm))
  return softWords.every((word) => hardWordSet.has(word))
}
