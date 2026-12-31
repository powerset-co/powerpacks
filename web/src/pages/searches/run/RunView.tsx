import { useQueryClient } from "@tanstack/react-query"
import { useCallback, useEffect, useMemo, useState } from "react"

import type { ToastMessage } from "@/components/shared"
import { recordActivity } from "@/lib/activity"
import { isDesktop } from "@/lib/desktop"
import { useFeedbackScope, type FeedbackFocus } from "@/lib/feedbackContext"
import { exportScoreOf, queuedScores, withScore } from "@/lib/searches/feedback"
import { filterRows, keptRows, labelsShown, NO_FILTERS, type ResultFilters } from "@/lib/searches/filters"
import { panelSections, pondRows, rankResults } from "@/lib/searches/ranking"
import type { FeedbackRecord, SearchRunPayload } from "@/types/searches"

import { FeedbackStatus } from "../dialogs/FeedbackStatus"
import type { Feedback } from "../hooks/useFeedback"
import { searchRunKey, useBadResults } from "../hooks/useSearchRun"
import { useSearchTags } from "../hooks/useSearchTags"
import { ResultsToolbar } from "../toolbar/ResultsToolbar"
import type { RowContext } from "./RowActions"
import { SearchRun } from "./SearchRun"
import { ChatStepTrail, StepTrail } from "./StepTrail"

interface RunViewProps {
  payload: SearchRunPayload
  status: string | undefined
  feedback: Feedback
  onToast: (toast: ToastMessage) => void
}

/**
 * One open run with its controls: the tags (loaded per run), the toolbar's filters, the
 * people they keep, and each person's own score. The pane is keyed to the run, so filters
 * start fresh on every run. The table and the count read the same filtered rows.
 */
export function RunView({ payload, status, feedback, onToast }: RunViewProps) {
  const { search, ratings } = payload
  const runId = search.run_id
  const queryClient = useQueryClient()
  const tags = useSearchTags(runId, onToast)
  const [filters, setFilters] = useState<ResultFilters>(() => ({ ...NO_FILTERS, labels: labelsShown() }))
  // The table opens on the latest pond; a screened run's pond card, picked again, shows every pond.
  const latest = Math.max(search.ponds.length - 1, 0)
  const [pondAt, setPond] = useState(latest)
  const [pondOnly, setPondOnly] = useState<number | null>(search.ponds.length ? latest : null)

  // The people the Powerset search turned down take the table's place when asked for; the same
  // filters, tags and export then work on them.
  const [showBad, setShowBad] = useState(false)
  const bad = useBadResults(runId, showBad).data
  const badRows = showBad && bad?.status === "ready" ? bad.candidates : undefined
  const loadingBad = showBad && !badRows && bad?.status !== "failed"

  const results = useMemo(() => rankResults(search), [search])
  const sections = useMemo(() => {
    const first = search.ponds[0]
    if (showBad) {
      return badRows && first
        ? [{ heading: null, rows: pondRows(search, { ...first, candidates: badRows }) }]
        : []
    }
    const all = panelSections(search, results, pondAt)
    const pond = pondOnly === null ? undefined : search.ponds[pondOnly]
    if (results.mode !== "ranked" || !pond) return all
    const found = new Set(pond.candidates.map((row) => row.person_id))
    return all.map((section) => ({
      ...section,
      rows: section.rows.filter((row) => found.has(row.row.person_id)),
    }))
  }, [search, results, pondAt, pondOnly, showBad, badRows])
  const rows = useMemo(() => sections.flatMap((section) => section.rows), [sections])
  const kept = useMemo(() => new Set(keptRows(rows, filters, tags.tagged)), [rows, filters, tags.tagged])
  const shownSections = useMemo(
    () =>
      sections
        .map((section) => ({ ...section, rows: section.rows.filter((row) => kept.has(row)) }))
        .filter((section) => section.rows.length),
    [sections, kept],
  )
  const shown = useMemo(() => filterRows(rows, filters, tags.tagged), [rows, filters, tags.tagged])
  const people = new Set(rows.map((row) => row.row.person_id)).size

  const queued = useMemo(
    () => queuedScores(feedback.pending, runId, ratings.legacy),
    [feedback.pending, runId, ratings.legacy],
  )
  // The row shows a saved score at once; the server returns it on the next read.
  const saved = useCallback(
    (record: FeedbackRecord) => {
      queryClient.setQueryData<SearchRunPayload>(searchRunKey(runId), (current) =>
        current ? withScore(current, record) : current,
      )
    },
    [queryClient, runId],
  )

  const searchFocus = useMemo<FeedbackFocus>(
    () => ({
      kind: "search_run",
      label: search.title || runId,
      detail: search.company || undefined,
      run_id: runId,
      run_title: search.title,
      pond_index: pondOnly ?? pondAt,
      show_bad: showBad,
      filter_text: filters.text.trim() || null,
    }),
    [runId, search.title, search.company, pondOnly, pondAt, showBad, filters.text],
  )
  useFeedbackScope("search", searchFocus)

  useEffect(() => {
    recordActivity("search", search.title || runId, { surface: "search_run", run_id: runId })
  }, [runId, search.title])

  const refined = (search.steps.find((step) => step.id === search.current_step)?.parent ?? null) !== null
  const workspaceScope = search.set_id?.trim()
  const rowContext = useMemo<RowContext>(
    () => ({
      runId,
      runTitle: search.title,
      scope: workspaceScope && workspaceScope.length > 0 ? workspaceScope : "local",
      rubric: ratings.rubric,
      tags,
      queued,
      refined,
      submit: feedback.submit,
      onSaved: saved,
      onToast,
    }),
    [
      runId,
      search.title,
      workspaceScope,
      ratings.rubric,
      tags,
      queued,
      refined,
      feedback.submit,
      saved,
      onToast,
    ],
  )

  return (
    <SearchRun
      search={search}
      status={status}
      mode={results.mode}
      pondAt={pondAt}
      pondOnly={pondOnly}
      onPond={(index) => {
        setPond(index)
        recordActivity("tab_switch", `pond_${index + 1}`, {
          surface: "search_run",
          run_id: runId,
          pond: index + 1,
        })
      }}
      onPondOnly={(index: number) => {
        setPondOnly((current) => (current === index ? null : index))
        recordActivity("tab_switch", `pond_${index + 1}`, {
          surface: "search_run",
          run_id: runId,
          pond: index + 1,
        })
      }}
      people={loadingBad ? search.bad_count : people}
      sections={shownSections}
      filtered={shown.length < people}
      labels={filters.labels}
      loading={
        !showBad || badRows
          ? undefined
          : bad?.status === "failed"
            ? "Couldn't load bad results. Run the search again."
            : "Loading bad results…"
      }
      toolbar={
        <ResultsToolbar
          title={search.title}
          rows={rows}
          shown={shown}
          loading={loadingBad}
          scored={results.mode === "ranked"}
          tagged={tags.tagged}
          filters={filters}
          exportScore={exportScoreOf(queued)}
          bad={
            search.bad_count > 0
              ? {
                  count: search.bad_count,
                  shown: showBad,
                  onToggle: (next) => {
                    setShowBad(next)
                    recordActivity("tab_switch", next ? "bad_results" : "results", {
                      surface: "search_run",
                      run_id: runId,
                      tab: next ? "bad" : "good",
                    })
                  },
                }
              : undefined
          }
          onFiltersChange={(next) => {
            setFilters(next)
            if (next.text.trim() && next.text !== filters.text) {
              recordActivity("search", next.text.trim(), { surface: "search_results", run_id: runId })
            }
          }}
          onUntag={tags.untag}
          onClearTags={tags.clear}
          onAnnounce={onToast}
        />
      }
      headerActions={<FeedbackStatus runId={runId} feedback={feedback} onToast={onToast} />}
      trail={
        isDesktop() ? (
          <ChatStepTrail search={search} status={status} />
        ) : (
          <StepTrail search={search} onGoBack={null} disabled />
        )
      }
      rowContext={rowContext}
    />
  )
}
