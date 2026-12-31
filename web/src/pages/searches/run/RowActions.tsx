import type { ToastMessage } from "@/components/shared"
import { recordActivity } from "@/lib/activity"
import { yourScore, type QueuedScore } from "@/lib/searches/feedback"
import type { ResultRow } from "@/lib/searches/ranking"
import { isPinned, PIN_TAG } from "@/lib/searches/tags"
import type { Candidate, FeedbackRecord, Ratings } from "@/types/searches"

import { ScoreDialog } from "../dialogs/ScoreDialog"
import type { Feedback } from "../hooks/useFeedback"
import type { SearchTags } from "../hooks/useSearchTags"
import { TagEditor } from "../toolbar/TagEditor"
import { PinButton } from "./PinButton"

/** What every row's controls share for one run; RunView memoizes it so rows re-render only
 *  when it changes (a tag edit, a queued score), not on the page's other renders. */
export interface RowContext {
  runId: string
  runTitle: string
  /** Workspace id or "local" for entity notes in the candidate drawer. */
  scope?: string
  rubric: Ratings["rubric"]
  tags: SearchTags
  queued: ReadonlyMap<string, QueuedScore>
  // The step showing is a refinement: its rows show the step's score and reasoning, not the traits.
  refined: boolean
  submit: Feedback["submit"]
  onSaved: (record: FeedbackRecord) => void
  onToast: (toast: ToastMessage) => void
}

const NO_TAGS: readonly string[] = []

interface RowTagsProps {
  candidate: Candidate
  context: RowContext
}

// The tag editor and the pin over a person's identity. Only a run's candidates carry them:
// the server tags and scores those alone.
export function RowTags({ candidate, context }: RowTagsProps) {
  const { tags } = context
  const id = candidate.person_id
  const applied = tags.tagged.assignments[id] ?? NO_TAGS
  return (
    <>
      <TagEditor
        personName={candidate.name}
        tags={tags.tagged.tags}
        applied={applied}
        disabled={tags.loading}
        onToggle={(tag) => {
          recordActivity("action", candidate.name, {
            action: "tag",
            tag,
            run_id: context.runId,
            person_id: id,
          })
          tags.toggle(id, tag)
        }}
        onRemove={tags.remove}
      />
      <PinButton
        name={candidate.name}
        pinned={isPinned(tags.tagged, id)}
        disabled={tags.loading}
        onToggle={() => {
          recordActivity("action", candidate.name, {
            action: isPinned(tags.tagged, id) ? "unpin" : "pin",
            run_id: context.runId,
            person_id: id,
          })
          tags.toggle(id, PIN_TAG)
        }}
      />
    </>
  )
}

interface RowScoreProps {
  result: ResultRow
  candidate: Candidate
  context: RowContext
}

// The score button over a person's reasoning: their saved score, and the dialog that sets it.
export function RowScore({ result, candidate, context }: RowScoreProps) {
  const score = yourScore(result, context.queued)
  return (
    <ScoreDialog
      runId={context.runId}
      candidate={candidate}
      rubric={context.rubric}
      score={score?.score ?? null}
      note={score?.note ?? ""}
      onSaved={(record) => {
        recordActivity("action", candidate.name, {
          action: "score",
          run_id: context.runId,
          person_id: candidate.person_id,
          score: record.human_judgment?.score ?? null,
        })
        context.onSaved(record)
      }}
      submit={context.submit}
      onToast={context.onToast}
    />
  )
}
