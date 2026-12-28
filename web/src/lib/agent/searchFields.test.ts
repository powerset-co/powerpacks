import { describe, expect, it } from "vitest"

import type { FilterValue } from "@/types/searches"

import {
  COMPANY_TEMPORAL_KEYS,
  PERSON_LOCATION_KEYS,
  type Values,
  companyFilterForTemporal,
  companyTemporalFromValues,
  filterTraits,
  hardTraitTemporalKind,
  isSoftMirroredByHard,
} from "./searchFields"

const map = (entries: [string, FilterValue | null][]): Values => new Map(entries)

describe("temporal filter-key helpers", () => {
  it("classifies person location, company, and non-temporal filter keys", () => {
    expect([...PERSON_LOCATION_KEYS]).toEqual([
      "metro_areas",
      "cities",
      "states",
      "countries",
      "macro_regions",
    ])
    expect(PERSON_LOCATION_KEYS.has("company_cities")).toBe(false)
    expect(COMPANY_TEMPORAL_KEYS.has("company_names")).toBe(true)
    expect(COMPANY_TEMPORAL_KEYS.has("company_cities")).toBe(true)
    expect(COMPANY_TEMPORAL_KEYS.has("investor_names")).toBe(true)
    expect(COMPANY_TEMPORAL_KEYS.has("metro_areas")).toBe(false)

    expect(hardTraitTemporalKind(["metro_areas"])).toBe("location")
    expect(hardTraitTemporalKind(["cities", "countries"])).toBe("location")
    expect(hardTraitTemporalKind(["company_names"])).toBe("company")
    expect(hardTraitTemporalKind(["company_metro_areas"])).toBe("company")
    expect(hardTraitTemporalKind(["headcount_min", "headcount_max"])).toBe("company")
    expect(hardTraitTemporalKind(["years_experience_min"])).toBeUndefined()
    expect(hardTraitTemporalKind(["education_names"])).toBeUndefined()
    expect(hardTraitTemporalKind([])).toBeUndefined()
  })

  it("maps is_current_company canonically between boolean/null and temporal strings", () => {
    expect(companyTemporalFromValues(map([["is_current_company", true]]))).toBe("current")
    expect(companyTemporalFromValues(map([["is_current_company", false]]))).toBe("past")
    expect(companyTemporalFromValues(map([["is_current_company", null]]))).toBe("all")
    expect(companyTemporalFromValues(map([]))).toBe("all")

    expect(companyFilterForTemporal("current")).toBe(true)
    expect(companyFilterForTemporal("past")).toBe(false)
    expect(companyFilterForTemporal("all")).toBeNull()
  })
})

describe("filterTraits temporal handling", () => {
  it("preserves prepared temporal on person location and defaults non-temporal hard traits to all", () => {
    const values = map([
      ["cities", ["San Francisco"]],
      ["years_experience_min", 5],
      ["education_names", ["Stanford"]],
    ])
    const traits = [
      { value: "Based in San Francisco", temporal: "current", hard: true, keys: ["cities"] },
      { value: "Over 5 years of experience", temporal: "all", hard: true, keys: ["years_experience_min"] },
    ]
    expect(filterTraits(traits, values, values, [])).toEqual([
      {
        value: "Based in San Francisco",
        keys: ["cities"],
        temporal: "current",
        temporalKind: "location",
      },
      {
        value: "Over 5 years of experience",
        keys: ["years_experience_min"],
        temporal: "all",
      },
      {
        value: "Schools: Stanford",
        keys: ["education_names"],
        temporal: "all",
      },
    ])
  })

  it("derives person location temporal from a mirrored soft trait, else prepared temporal or current", () => {
    const values = map([["cities", ["San Francisco"]]])
    const prepared = [{ value: "Based in San Francisco", temporal: "current", hard: true, keys: ["cities"] }]
    expect(
      filterTraits(prepared, values, values, [{ value: "Based in San Francisco", temporal: "past" }]),
    ).toEqual([
      {
        value: "Based in San Francisco",
        keys: ["cities"],
        temporal: "past",
        temporalKind: "location",
      },
    ])
    // Newly derived person location filter (no prepared hard trait) defaults to current.
    expect(filterTraits([], values, map([]), [])).toEqual([
      {
        value: "Location: San Francisco",
        keys: ["metro_areas", "cities", "states", "countries", "macro_regions"],
        temporal: "current",
        temporalKind: "location",
      },
    ])
  })

  it("derives company temporal from is_current_company and re-derives label when scope changes", () => {
    const prepared = map([
      ["company_names", ["Stripe"]],
      ["is_current_company", true],
    ])
    const traits = [{ value: "Works at Stripe", temporal: "current", hard: true, keys: ["company_names"] }]

    expect(filterTraits(traits, prepared, prepared, [])).toEqual([
      {
        value: "Works at Stripe",
        keys: ["company_names"],
        temporal: "current",
        temporalKind: "company",
      },
    ])

    const pastValues = map([
      ["company_names", ["Stripe"]],
      ["is_current_company", false],
    ])
    expect(filterTraits(traits, pastValues, prepared, [])).toEqual([
      {
        value: "Companies: Stripe",
        keys: ["company_names"],
        temporal: "past",
        temporalKind: "company",
      },
    ])

    const allValues = map([
      ["company_names", ["Stripe"]],
      ["is_current_company", null],
    ])
    expect(filterTraits(traits, allValues, prepared, [])).toEqual([
      {
        value: "Companies: Stripe",
        keys: ["company_names"],
        temporal: "all",
        temporalKind: "company",
      },
    ])
  })

  it("keeps hidden-only prepared company traits when is_current_company changes", () => {
    const prepared = map([
      ["technology_types", ["AI/ML"]],
      ["is_current_company", true],
    ])
    const values = map([
      ["technology_types", ["AI/ML"]],
      ["is_current_company", false],
    ])
    const traits = [
      { value: "Company builds AI/ML", temporal: "current", hard: true, keys: ["technology_types"] },
    ]
    expect(filterTraits(traits, values, prepared, [])).toEqual([
      {
        value: "Company builds AI/ML",
        keys: ["technology_types"],
        temporal: "past",
        temporalKind: "company",
      },
    ])
  })

  it("does not conflate person location and company location across temporal axes", () => {
    const personHard = { value: "Based in San Francisco", keys: ["cities"] }
    const companyHard = { value: "Company based in San Francisco", keys: ["company_cities"] }

    expect(isSoftMirroredByHard("Based in San Francisco", companyHard, "location")).toBe(false)
    expect(isSoftMirroredByHard("Based in San Francisco", companyHard)).toBe(false)
    expect(isSoftMirroredByHard("Company based in San Francisco", personHard, "company")).toBe(false)
    expect(isSoftMirroredByHard("Company based in San Francisco", personHard, "location")).toBe(false)
    expect(isSoftMirroredByHard("Based in San Francisco", personHard, "location")).toBe(true)
    expect(isSoftMirroredByHard("Company based in San Francisco", companyHard, "company")).toBe(true)
    expect(isSoftMirroredByHard("Company based in San Francisco", companyHard, "location")).toBe(true)

    const values = map([
      ["cities", ["San Francisco"]],
      ["company_cities", ["San Francisco"]],
      ["is_current_company", false],
    ])
    const prepared = map([
      ["cities", ["San Francisco"]],
      ["company_cities", ["San Francisco"]],
      ["is_current_company", true],
    ])
    const traits = [
      { value: "Based in San Francisco", temporal: "current", hard: true, keys: ["cities"] },
      { value: "Company based in San Francisco", temporal: "current", hard: true, keys: ["company_cities"] },
    ]
    const soft = [
      { value: "Company based in San Francisco", temporal: "past", meaning: "location" },
      { value: "Based in San Francisco", temporal: "current", meaning: "location" },
    ]
    expect(filterTraits(traits, values, prepared, soft)).toEqual([
      {
        value: "Based in San Francisco",
        keys: ["cities"],
        temporal: "current",
        temporalKind: "location",
      },
      {
        value: "Company Location: San Francisco",
        keys: [
          "company_metro_areas",
          "company_cities",
          "company_states",
          "company_countries",
          "company_macro_regions",
        ],
        temporal: "past",
        temporalKind: "company",
      },
    ])
  })
})
