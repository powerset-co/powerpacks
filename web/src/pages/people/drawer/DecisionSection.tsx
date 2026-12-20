import { useMutation, useQueryClient } from "@tanstack/react-query"

import { DetailsSection, Select } from "@/components/shared"
import { writeWorth } from "@/lib/api/people"
import { label } from "@/lib/people/copy"
import type { Person, PersonDetail } from "@/types/people"

import type { SectionProps } from "./sections"
import { patchWorth } from "../hooks/useDecisions"
import { refetchPeople } from "../hooks/usePeopleList"

const CALLS = [
  { value: "yes", label: label("worth", "yes") },
  { value: "delete", label: "Delete" },
]

// The worth call as a selector beside the heading, so it changes without opening the section; under it
// whose call it was and the reason, a flag that keeps the family off the upload, and any notes.
export function DecisionSection({
  row,
  detail,
  onRefresh,
  onDelete,
  ...section
}: SectionProps & {
  row: Person
  detail: PersonDetail | null
  onRefresh: () => void
  onDelete: (ids: readonly string[]) => void
}) {
  const client = useQueryClient()
  const save = useMutation({
    mutationFn: () => writeWorth([row.parent_id], "yes"),
    onSuccess: (result) => {
      patchWorth(client, result.rows)
      void refetchPeople(client)
      onRefresh()
    },
  })
  const why = [row.worth_source === "human" ? "Your call" : "", detail?.worth_reason ?? ""]
    .filter(Boolean)
    .join(": ")
  // Only "yes" is a held value: a machine "no" shows as placeholder until kept or deleted.
  const selected = row.worth === "yes" ? "yes" : ""
  return (
    <DetailsSection
      sectionKey="decision"
      title="Decision"
      badge={
        <Select
          aria-label="Edit decision"
          value={selected}
          placeholder={label("worth", row.worth || "unjudged")}
          onChange={(choice) => {
            if (choice === "delete") {
              onDelete([row.parent_id])
              return
            }
            save.mutate()
          }}
          disabled={save.isPending || row.in_progress}
          options={CALLS}
          className="h-7"
        />
      }
      {...section}
    >
      {save.isPending ? <p>Saving…</p> : why ? <p>{why}</p> : null}
      {save.error ? (
        <p role="alert" className="text-destructive">
          {save.error.message}
        </p>
      ) : null}
      {row.flag ? (
        <p className="dim">
          {row.worth_source === "human" && row.worth === "yes"
            ? `${label("reason", row.flag)}: uploads on your call`
            : `${label("reason", row.flag)}: kept off the upload`}
        </p>
      ) : null}
      {detail?.worth_note ? <p className="note">{detail.worth_note}</p> : null}
      {detail?.note ? <p className="note">{detail.note}</p> : null}
    </DetailsSection>
  )
}
