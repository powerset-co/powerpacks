import { useEffect, useMemo, useRef } from "react"

import { Drawer } from "@/components/shared"
import { EntityNotes } from "@/components/shared/EntityNotes"
import { Button } from "@/components/ui/button"
import { useDrawerSwap } from "@/hooks/useDrawerSwap"
import { recordActivity } from "@/lib/activity"
import { useFeedbackScope, type FeedbackFocus } from "@/lib/feedbackContext"
import type { Person } from "@/types/people"

import type { DetailState } from "../hooks/usePersonDetail"
import "../styles/drawer.css"
import { DetailSections } from "./DetailSections"
import { DetailFailed, DetailLoading } from "./DetailStatus"
import { RefreshSignals } from "../head/RefreshSignals"
import { LogbookButton } from "./DrawerActions"
import { DrawerHeader } from "./DrawerHeader"
import type { SectionState } from "./sections"

interface PersonDrawerProps {
  // The person shown; stays set while the drawer animates shut.
  row: Person | null
  open: boolean
  section: SectionState
  detail: DetailState
  saving: boolean
  building: boolean
  onLogbook: () => void
  onView: (slugs: string[]) => void
  onClose: () => void
  onRetry: () => void
  onRestore: (ids: readonly string[]) => void
}

// The person in the shared drawer. Which sections are open carries across people.
export function PersonDrawer(props: PersonDrawerProps) {
  const { open, section, saving, building, onLogbook, onView, onClose, onRetry, onRestore } = props
  const next = useMemo(() => ({ row: props.row, detail: props.detail }), [props.row, props.detail])
  const swap = useDrawerSwap(props.row?.parent_id ?? null, next, open)
  const { row, detail } = swap.content

  const ready = !row?.deleted && detail.status === "ready" ? detail.detail : null
  const activeRow = open ? props.row : null
  const focus = useMemo<FeedbackFocus | null>(() => {
    if (!activeRow) return null
    return {
      kind: "person",
      label: activeRow.name,
      detail: [activeRow.title, activeRow.company].filter(Boolean).join(" · ") || undefined,
      person: {
        parent_id: activeRow.parent_id,
        name: activeRow.name,
        public_identifier: activeRow.public_identifier,
        linkedin_url: ready?.linkedin_url.length ? ready.linkedin_url : null,
        title: activeRow.title,
        company: activeRow.company,
        worth: activeRow.worth,
        worth_source: activeRow.worth_source,
        reason: activeRow.reason,
        labels: activeRow.labels,
        confidence: activeRow.confidence,
        channels: activeRow.channels,
        interactions: activeRow.interactions,
        logbook: activeRow.logbook?.length ? activeRow.logbook : null,
      },
    }
  }, [activeRow, ready?.linkedin_url])
  useFeedbackScope("drawer", focus)

  const loggedId = useRef<string | null>(null)
  useEffect(() => {
    const id = activeRow?.parent_id ?? null
    if (id === loggedId.current) return
    loggedId.current = id
    if (!activeRow) return
    recordActivity("drawer_open", activeRow.name, {
      drawer: "person",
      person_id: activeRow.parent_id,
      worth: activeRow.worth,
    })
  }, [activeRow])

  const closeWithLog = () => {
    if (activeRow) {
      recordActivity("drawer_close", activeRow.name, { drawer: "person", person_id: activeRow.parent_id })
    }
    onClose()
  }
  return (
    <Drawer
      open={open}
      label="Person"
      contentKey={swap.shownId}
      leaving={swap.leaving}
      onTransitionEnd={swap.onTransitionEnd}
    >
      {row ? (
        <>
          <DrawerHeader row={row} detail={ready} onClose={closeWithLog} onRefresh={onRetry} />
          {row.deleted ? (
            <div className="dsec">
              <p className="dim">
                Deleted from your network, local search, and Powerset cloud. They will not be re-imported or
                re-synced unless you restore them.
              </p>
              <div>
                <Button
                  variant="ok"
                  shape="pill"
                  disabled={saving || swap.leaving}
                  onClick={() => onRestore([row.parent_id])}
                >
                  Restore
                </Button>
              </div>
            </div>
          ) : (
            <>
              {row.in_progress ? (
                <p className="dim">{row.name} is being updated; finish the run first.</p>
              ) : null}
              {/* Signals and the logbook read messages; a LinkedIn-only person has none. */}
              {row.linkedin_only ? null : (
                <div className="drawer-actions">
                  <RefreshSignals people={[row.parent_id]} icon onDone={onRetry} />
                  <LogbookButton
                    row={row}
                    disabled={saving || swap.leaving || row.in_progress}
                    building={building}
                    onBuild={onLogbook}
                    onView={() => {
                      if (row.logbook) onView([row.logbook])
                    }}
                  />
                </div>
              )}
              <EntityNotes entityType="person" entityId={row.parent_id} entityName={row.name} scope="local" />
              {detail.status === "loading" ? <DetailLoading /> : null}
              {detail.status === "failed" ? <DetailFailed onRetry={onRetry} /> : null}
              {ready ? (
                <DetailSections row={row} detail={ready} section={section} onRefresh={onRetry} />
              ) : null}
            </>
          )}
        </>
      ) : null}
    </Drawer>
  )
}
