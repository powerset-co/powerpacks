import { useMutation, useQueryClient } from "@tanstack/react-query"

import { DetailsSection, Select } from "@/components/shared"
import { writeWorth } from "@/lib/api/people"
import { label } from "@/lib/people/copy"
import type { WorthAction } from "@/lib/people/facets"
import type { Person, PersonDetail } from "@/types/people"

import type { SectionProps } from "./sections"
import { patchWorth } from "../hooks/useDecisions"
import { refetchPeople } from "../hooks/usePeopleList"

const CALLS = [
  { value: "yes", label: label("worth", "yes") },
  { value: "no", label: label("worth", "no") },
]

// The worth call as a selector beside the heading, so it changes without opening the section; under it
// whose call it was and the reason, and any notes.
export function DecisionSection({
  row,
  detail,
  onRefresh,
  ...section
}: SectionProps & {
  row: Person
  detail: PersonDetail | null
  onRefresh: () => void
}) {
  const client = useQueryClient()
  const save = useMutation({
    mutationFn: (worth: WorthAction) => writeWorth([row.parent_id], worth),
    onSuccess: (result) => {
      patchWorth(client, result.rows)
      void refetchPeople(client)
      onRefresh()
    },
  })
  const why = [row.worth_source === "human" ? "Your call" : "", detail?.worth_reason ?? ""]
    .filter(Boolean)
    .join(": ")
  return (
    <DetailsSection
      sectionKey="decision"
      title="Decision"
      badge={
        <Select
          aria-label="Edit decision"
          value={row.worth}
          placeholder={label("worth", "unjudged")}
          onChange={(choice) => {
            if (choice === "yes" || choice === "no") save.mutate(choice)
          }}
          disabled={save.isPending || row.in_progress}
          options={CALLS}
          className="h-7"
        />
      }
      {...section}
    >
      {save.isPending ? (
        <p>{save.variables === "no" ? "Removing from search and cloud…" : "Saving…"}</p>
      ) : why ? (
        <p>{why}</p>
      ) : null}
      {save.error ? (
        <p role="alert" className="text-destructive">
          {save.error.message}
        </p>
      ) : null}
      {detail?.worth_note ? <p className="note">{detail.worth_note}</p> : null}
      {detail?.note ? <p className="note">{detail.note}</p> : null}
    </DetailsSection>
  )
}
