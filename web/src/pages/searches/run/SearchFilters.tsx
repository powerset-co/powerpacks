import { CHIP, ReadRow, Row, TraitChips } from "@/components/shared"
import { FIELDS, FILTER_ROWS, fieldHasValue, filterTraits, previewTitle } from "@/lib/agent/searchFields"
import type { Pond } from "@/types/searches"

interface SearchFiltersProps {
  // The run's title: a quick search is titled by its query, a deep search by its role.
  title: string
  pond: Pond
}

// A one-pond run's search where the chain would sit: its query unless the title already is it,
// its traits (the soft ones, then every filter as a hard trait) and its Seniority and Role Keywords,
// as the chat card shows them. A pond saved without them (a deep run) shows its query alone.
export function SearchFilters({ title, pond }: SearchFiltersProps) {
  const values = new Map(Object.entries(pond.filters))
  const hard = filterTraits(pond.traits, values, values)
  const hardValues = new Set(hard.map((trait) => trait.value.trim().toLowerCase()))
  const soft = pond.traits.filter((trait) => !trait.hard && !hardValues.has(trait.value.trim().toLowerCase()))
  const rows = FILTER_ROWS.flatMap((key) =>
    FIELDS.filter(
      (field) => "key" in field.control && field.control.key === key && fieldHasValue(field, values),
    ),
  )
  return (
    <section className="run-filters" aria-label="Search filters">
      {pond.query !== title && (
        <Row label="Query">
          <span className="text-[13px]">{pond.query}</span>
        </Row>
      )}
      {soft.length + hard.length > 0 && (
        <Row label="Traits">
          <TraitChips traits={soft} />
          {hard.map((trait) => (
            <span key={trait.value} className={CHIP}>
              {trait.value}
            </span>
          ))}
        </Row>
      )}
      {rows.map((field) => (
        <ReadRow key={field.label} field={{ ...field, label: previewTitle(field) }} values={values} />
      ))}
    </section>
  )
}
