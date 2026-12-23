import { Appear, Chip, CountRoll, SearchField, type ToastMessage } from "@/components/shared"
import { Button } from "@/components/ui/button"
import { plural } from "@/lib/copy"
import { copyRows, csvFilename, downloadCsv } from "@/lib/searches/exports"
import {
  filterRows,
  liveFilters,
  operatorOptions,
  saveLabels,
  taggedCount,
  type ResultFilters,
  type ScoreOf,
} from "@/lib/searches/filters"
import { hasJudgeLabel } from "@/lib/searches/person"
import type { ResultRow } from "@/lib/searches/ranking"
import { heldTags } from "@/lib/searches/tags"
import { cn } from "@/lib/utils"
import type { Tagged } from "@/types/searches"
import { errorText } from "@/lib/api/http"

import { ClearTags } from "./ClearTags"
import { OperatorPicker } from "./OperatorPicker"
import { ResultCount } from "./ResultCount"
import { ScoreFilter } from "./ScoreFilter"
import { TagFilters } from "./TagFilters"

export interface ResultsToolbarProps {
  // The search title: the CSV filename's words.
  title: string
  // Every row of the panel, before filtering, and the people the filters keep (one row each):
  // the table shows exactly these, so the count never disagrees with it.
  rows: readonly ResultRow[]
  shown: readonly ResultRow[]
  // The overall table has 1–5 scores to filter on; a pond's trait table does not.
  scored: boolean
  tagged: Tagged
  filters: ResultFilters
  // What export compares and writes: the person's own score, else the overall.
  exportScore: ScoreOf
  onFiltersChange: (filters: ResultFilters) => void
  onUntag: (personIds: readonly string[]) => void
  onClearTags: () => void
  onAnnounce: (toast: ToastMessage) => void
  // A Powerset-ranked search: the people it turned down, shown in the table's place when picked.
  bad?: { count: number; shown: boolean; onToggle: (shown: boolean) => void }
  // True while the active tab's rows (e.g. bad results) are still downloading.
  loading?: boolean
  // Placement from the page.
  className?: string
}

// rendering.py _results_toolbar, plus the cloud results page's search box: Tagged (n), Overall score, Operators, tag filter, Labels (when a
// row has one),
// then the count and Untag all on page / Copy / CSV / Clear all. Export and copy take every
// filtered row, never only the mounted ones.
export function ResultsToolbar({
  title,
  rows,
  shown,
  scored,
  tagged,
  filters,
  exportScore,
  onFiltersChange,
  onUntag,
  onClearTags,
  onAnnounce,
  bad,
  loading = false,
  className,
}: ResultsToolbarProps) {
  const live = liveFilters(filters, rows, tagged)
  const count = taggedCount(rows, tagged)
  const exported = filterRows(rows, filters, tagged, exportScore)
  const total = new Set(rows.map((row) => row.row.person_id)).size
  const labelled = rows.some((row) => hasJudgeLabel(row.candidate))
  const change = (patch: Partial<ResultFilters>) => onFiltersChange({ ...live, ...patch })

  const exportCsv = () => {
    const ids = exported.map((row) => row.row.person_id)
    downloadCsv(exported, exportScore, csvFilename(title, heldTags(tagged, ids)))
    onAnnounce({ message: `Exported ${plural(exported.length, "result")}.` })
  }
  const copy = () => {
    copyRows(exported, exportScore).then(
      () => onAnnounce({ message: `Copied ${plural(exported.length, "result")}.` }),
      (error: unknown) => onAnnounce({ message: `Couldn't copy. ${errorText(error)}`, error: true }),
    )
  }

  return (
    <div
      className={cn("flex min-h-11 flex-wrap items-center gap-2.5 py-2", className)}
      role="toolbar"
      aria-label="Results"
      data-results-toolbar
    >
      <Appear show={count > 0}>
        <Chip pressed={live.taggedOnly} onClick={() => change({ taggedOnly: !live.taggedOnly })}>
          {/* One span: the chip spaces its children apart. */}
          <span>
            Tagged (<CountRoll value={count} />)
          </span>
        </Chip>
      </Appear>
      {bad ? (
        <Chip pressed={bad.shown} count={bad.count} onClick={() => bad.onToggle(!bad.shown)}>
          Bad results
        </Chip>
      ) : null}
      {scored ? <ScoreFilter scores={live.scores} onChange={(scores) => change({ scores })} /> : null}
      <OperatorPicker
        operators={operatorOptions(rows)}
        selected={live.operators}
        onChange={(operators) => change({ operators })}
      />
      <Appear show={live.taggedOnly && tagged.tags.length > 0}>
        <TagFilters tags={tagged.tags} selected={live.tags} onChange={(tags) => change({ tags })} />
      </Appear>
      {/* Last in the group, so its arrival moves nothing; only when some row carries a label. */}
      <Appear show={labelled}>
        <Chip
          pressed={live.labels}
          title="Show or hide Taste, Suggested pin and Team similarity labels"
          onClick={() => {
            saveLabels(!live.labels)
            change({ labels: !live.labels })
          }}
        >
          Labels
        </Chip>
      </Appear>
      <span className="ml-auto inline-flex flex-wrap items-center gap-1.5">
        <SearchField
          className="w-56"
          data-results-search
          placeholder="Search by name or company..."
          aria-label="Search results by name or company"
          value={live.text}
          onChange={(event) => change({ text: event.target.value })}
        />
        {loading ? (
          <span
            className="whitespace-nowrap text-xs font-semibold tabular-nums text-muted-foreground"
            data-result-count
          >
            Loading…
          </span>
        ) : (
          <ResultCount key={bad?.shown ? "bad" : "good"} shown={shown.length} total={total} />
        )}
        <Appear show={live.taggedOnly && shown.length > 0}>
          <Button variant="ghost" size="sm" onClick={() => onUntag(shown.map((row) => row.row.person_id))}>
            Untag all on page
          </Button>
        </Appear>
        <Button size="sm" shape="pill" disabled={!exported.length} onClick={copy}>
          Copy
        </Button>
        <Button variant="primary" size="sm" shape="pill" disabled={!exported.length} onClick={exportCsv}>
          CSV
        </Button>
        <Appear show={live.taggedOnly && shown.length > 0}>
          <ClearTags onClear={onClearTags} />
        </Appear>
      </span>
    </div>
  )
}
