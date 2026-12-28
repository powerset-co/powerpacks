import { GripVertical, PanelLeft, PanelRight } from "lucide-react"
import { Dialog as DialogPrimitive } from "radix-ui"
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
} from "react"
import { useLocation } from "react-router-dom"

import { sendFeedback } from "@/lib/api/feedback"
import { useActiveFeedbackContext, type FeedbackFocus } from "@/lib/feedbackContext"
import { pageAt } from "@/lib/nav"
import { readStored, writeStored } from "@/lib/storage"
import { cn } from "@/lib/utils"

import { FeedbackForm } from "./FeedbackForm"
import { CLOSE_MARK, FlagIcon } from "./icons/actions"

type TargetScope = "primary" | "page"
type DockSide = "left" | "right"

const DOCK_SIDE_KEY = "feedback.dock-side"
const DEFAULT_SIDE: DockSide = "right"
const DRAG_THRESHOLD_PX = 6

const KIND_LABEL: Record<FeedbackFocus["kind"], string> = {
  person: "Person",
  directory_person: "Person",
  search_candidate: "Candidate",
  search_run: "Search",
  company: "Company",
  review_card: "LinkedIn review",
  chat: "Chat",
  logbook: "Logbook",
}

function parseDockSide(raw: unknown): DockSide | null {
  return raw === "left" || raw === "right" ? raw : null
}

function snapSideFor(clientX: number, viewportWidth: number): DockSide {
  if (viewportWidth <= 0) return DEFAULT_SIDE
  return clientX < viewportWidth / 2 ? "left" : "right"
}

function placeholderFor(focus: FeedbackFocus | null, scope: TargetScope): string {
  if (scope === "page" || focus === null) return "What's working, what isn't, or what looks wrong?"
  if (focus.kind === "search_run") return "What should change about this search?"
  if (focus.kind === "person" || focus.kind === "directory_person" || focus.kind === "search_candidate") {
    return "What's wrong or missing for this person?"
  }
  if (focus.kind === "review_card") return "Wrong match or missing info for this profile?"
  return "What's working, what isn't, or what looks wrong?"
}

function dockPosition(side: DockSide, dragOffsetX: number | null): CSSProperties {
  // Left dock clears the side nav (--sidebar-w, 0px when no sidebar is mounted).
  const anchor: CSSProperties =
    side === "left" ? { left: "calc(var(--sidebar-w, 0px) + 16px)" } : { right: "16px" }
  return dragOffsetX === null ? anchor : { ...anchor, transform: `translateX(${dragOffsetX}px)` }
}

function panelStyle(side: DockSide, dragOffsetX: number | null): CSSProperties {
  const width =
    side === "left"
      ? "min(384px, calc(100vw - var(--sidebar-w, 0px) - 32px))"
      : "min(384px, calc(100vw - 32px))"
  // Right dock lifts above DebugMenu (bottom-14 right-4, h-8) when desktop debugging is active.
  const bottom = side === "right" ? "calc(56px + var(--debug-menu-clearance, 0px))" : "56px"
  const maxHeight =
    side === "right" ? "calc(100dvh - 72px - var(--debug-menu-clearance, 0px))" : "calc(100dvh - 72px)"
  return { ...dockPosition(side, dragOffsetX), width, bottom, maxHeight }
}

function snapIndicatorStyle(side: DockSide): CSSProperties {
  return side === "left" ? { left: "calc(var(--sidebar-w, 0px) + 4px)" } : { right: "4px" }
}

interface DragPreview {
  offsetX: number
  targetSide: DockSide
}

interface ActiveDrag {
  pointerId: number
  startX: number
  startY: number
  lastX: number
  moved: boolean
}

function useDockDrag(onSnap: (side: DockSide) => void) {
  const [drag, setDrag] = useState<DragPreview | null>(null)
  const activeRef = useRef<ActiveDrag | null>(null)
  const suppressClickRef = useRef(false)
  const suppressTimerRef = useRef<number | null>(null)
  const onSnapRef = useRef(onSnap)
  const detachRef = useRef<() => void>(() => undefined)

  useEffect(() => {
    onSnapRef.current = onSnap
  }, [onSnap])

  const clearSuppressTimer = useCallback(() => {
    if (suppressTimerRef.current !== null) {
      window.clearTimeout(suppressTimerRef.current)
      suppressTimerRef.current = null
    }
  }, [])

  useEffect(
    () => () => {
      detachRef.current()
      clearSuppressTimer()
    },
    [clearSuppressTimer],
  )

  const startDrag = useCallback(
    (event: ReactPointerEvent<HTMLElement>, options: { ignoreButtons: boolean }) => {
      if (event.button !== 0) return
      if (options.ignoreButtons && event.target instanceof Element && event.target.closest("button")) return

      detachRef.current()
      clearSuppressTimer()
      suppressClickRef.current = false

      const start: ActiveDrag = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startY: event.clientY,
        lastX: event.clientX,
        moved: false,
      }
      activeRef.current = start

      const finish = () => {
        activeRef.current = null
        setDrag(null)
        detachRef.current()
      }

      const onMove = (moveEvent: PointerEvent) => {
        const current = activeRef.current
        if (!current) return
        if (moveEvent.pointerId !== current.pointerId) return
        const dx = moveEvent.clientX - current.startX
        const dy = moveEvent.clientY - current.startY
        if (!current.moved && Math.hypot(dx, dy) < DRAG_THRESHOLD_PX) return
        current.moved = true
        current.lastX = moveEvent.clientX
        setDrag({ offsetX: dx, targetSide: snapSideFor(moveEvent.clientX, window.innerWidth) })
      }

      const onUp = (upEvent: PointerEvent) => {
        const current = activeRef.current
        if (!current) return
        if (upEvent.pointerId !== current.pointerId) return
        const finalX =
          current.moved && upEvent.clientX === 0 && upEvent.clientY === 0 ? current.lastX : upEvent.clientX
        const moved =
          current.moved ||
          Math.hypot(finalX - current.startX, upEvent.clientY - current.startY) >= DRAG_THRESHOLD_PX
        finish()
        if (!moved) return
        suppressClickRef.current = true
        suppressTimerRef.current = window.setTimeout(() => {
          suppressClickRef.current = false
          suppressTimerRef.current = null
        }, 0)
        onSnapRef.current(snapSideFor(finalX, window.innerWidth))
      }

      const onCancel = (cancelEvent: PointerEvent) => {
        const current = activeRef.current
        if (!current) return
        if (cancelEvent.pointerId !== current.pointerId) return
        finish()
      }

      window.addEventListener("pointermove", onMove)
      window.addEventListener("pointerup", onUp)
      window.addEventListener("pointercancel", onCancel)
      detachRef.current = () => {
        window.removeEventListener("pointermove", onMove)
        window.removeEventListener("pointerup", onUp)
        window.removeEventListener("pointercancel", onCancel)
        detachRef.current = () => undefined
      }
    },
    [clearSuppressTimer],
  )

  const onTriggerPointerDown = useCallback(
    (event: ReactPointerEvent<HTMLButtonElement>) => startDrag(event, { ignoreButtons: false }),
    [startDrag],
  )

  const onHeaderPointerDown = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => startDrag(event, { ignoreButtons: true }),
    [startDrag],
  )

  const consumeSuppressedClick = useCallback(() => {
    if (!suppressClickRef.current) return false
    suppressClickRef.current = false
    clearSuppressTimer()
    return true
  }, [clearSuppressTimer])

  return { drag, onTriggerPointerDown, onHeaderPointerDown, consumeSuppressedClick }
}

/** The app's single persistent feedback widget, dockable to either the left or right edge via
 *  drag-to-snap or quick dock controls. Opens a non-modal, side-anchored panel pre-scoped to
 *  whatever entity is currently open (drawer, search, candidate, company, review card, chat,
 *  logbook) or the current page, and ships the recent semantic activity trail. */
export function FeedbackButton() {
  const { pathname, search } = useLocation()
  const page = pageAt(pathname)
  const { primary, buildPayload } = useActiveFeedbackContext(pathname, search, page.label)
  const [open, setOpen] = useState(false)
  const [scope, setScope] = useState<TargetScope>("primary")
  const [side, setSide] = useState<DockSide>(
    () => readStored("local", DOCK_SIDE_KEY, parseDockSide) ?? DEFAULT_SIDE,
  )
  const notes = useRef<HTMLTextAreaElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)

  const dockTo = useCallback((next: DockSide) => {
    setSide(next)
    writeStored("local", DOCK_SIDE_KEY, next)
  }, [])

  const { drag, onTriggerPointerDown, onHeaderPointerDown, consumeSuppressedClick } = useDockDrag(dockTo)

  const effectiveScope: TargetScope = primary ? scope : "page"

  const handleOpenChange = (next: boolean) => {
    if (next) setScope("primary")
    setOpen(next)
  }

  const handleTriggerClick = () => {
    if (consumeSuppressedClick()) return
    handleOpenChange(!open)
  }

  const oppositeSide: DockSide = side === "right" ? "left" : "right"
  const quickDockButton = (
    <button
      type="button"
      aria-label={oppositeSide === "left" ? "Dock left" : "Dock right"}
      title={oppositeSide === "left" ? "Dock left" : "Dock right"}
      onClick={() => dockTo(oppositeSide)}
      className={cn(
        "grid w-7 cursor-pointer place-items-center rounded-none border-0 bg-transparent text-muted-foreground transition-colors duration-fast ease-out hover:bg-surface-2 hover:text-foreground",
        side === "right" ? "border-r border-line" : "border-l border-line",
      )}
    >
      {oppositeSide === "left" ? (
        <PanelLeft className="size-3.5" aria-hidden="true" />
      ) : (
        <PanelRight className="size-3.5" aria-hidden="true" />
      )}
    </button>
  )

  return (
    <DialogPrimitive.Root open={open} onOpenChange={handleOpenChange} modal={false}>
      {drag ? (
        <div
          aria-hidden="true"
          data-feedback-snap-preview={drag.targetSide}
          style={snapIndicatorStyle(drag.targetSide)}
          className="pointer-events-none fixed inset-y-4 z-[74] w-1 bg-primary/50"
        />
      ) : null}

      <div
        data-feedback-dock={side}
        data-dragging={drag ? "true" : undefined}
        style={dockPosition(side, drag?.offsetX ?? null)}
        className={cn(
          "fixed bottom-4 z-[75] inline-flex h-8 items-stretch rounded-none border border-line-strong bg-card shadow-[var(--shadow-2)]",
          drag ? "select-none transition-none" : "transition-[left] duration-med ease-out",
        )}
      >
        {!open && side === "right" ? quickDockButton : null}
        <button
          ref={triggerRef}
          type="button"
          aria-label="Send feedback"
          aria-expanded={open}
          aria-haspopup="dialog"
          title="Send feedback · drag to dock left or right"
          data-feedback-button
          onPointerDown={onTriggerPointerDown}
          onClick={handleTriggerClick}
          className={cn(
            "inline-flex touch-none items-center gap-1.5 rounded-none border-0 bg-transparent px-2.5 text-[12px] font-medium transition-colors duration-fast ease-out hover:bg-surface-2 hover:text-foreground",
            drag ? "cursor-grabbing" : "cursor-pointer",
            open ? "bg-surface-2 text-foreground" : "text-muted-foreground",
          )}
        >
          <GripVertical className="size-3 shrink-0 text-faint" aria-hidden="true" />
          <FlagIcon className="size-[13px] shrink-0" />
          <span>Feedback</span>
        </button>
        {!open && side === "left" ? quickDockButton : null}
      </div>

      <DialogPrimitive.Portal>
        <DialogPrimitive.Content
          data-feedback-panel
          data-dock-side={side}
          data-dragging={drag ? "true" : undefined}
          style={panelStyle(side, drag?.offsetX ?? null)}
          className={cn(
            "rise-in fixed z-[80] flex flex-col gap-4 overflow-y-auto rounded-none border border-line-strong bg-card p-5 text-foreground shadow-[var(--shadow-2)] outline-none",
            drag ? "select-none transition-none" : "transition-[left] duration-med ease-out",
          )}
          // Typing or pressing Escape inside the feedback panel must not reach page shortcuts.
          onKeyDown={(event) => {
            event.stopPropagation()
            if (event.key === "Escape") {
              event.preventDefault()
              setOpen(false)
            }
          }}
          onOpenAutoFocus={(event) => {
            event.preventDefault()
            notes.current?.focus()
          }}
          onCloseAutoFocus={(event) => {
            event.preventDefault()
            triggerRef.current?.focus()
          }}
          onPointerDownOutside={(event) => event.preventDefault()}
          onInteractOutside={(event) => event.preventDefault()}
          onFocusOutside={(event) => event.preventDefault()}
        >
          <div className="grid gap-1.5">
            <div
              data-feedback-drag-handle
              onPointerDown={onHeaderPointerDown}
              className={cn(
                "flex touch-none select-none items-center justify-between gap-2",
                drag ? "cursor-grabbing" : "cursor-grab",
              )}
            >
              <div className="flex min-w-0 items-center gap-1.5">
                <GripVertical className="size-3.5 shrink-0 text-faint" aria-hidden="true" />
                <DialogPrimitive.Title className="m-0 text-[15px] font-semibold leading-tight">
                  Send feedback
                </DialogPrimitive.Title>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                <div
                  role="group"
                  aria-label="Dock side"
                  className="inline-flex items-center border border-line"
                >
                  <button
                    type="button"
                    aria-label="Dock left"
                    aria-pressed={side === "left"}
                    title="Dock left"
                    onClick={() => dockTo("left")}
                    className={cn(
                      "grid size-7 cursor-pointer place-items-center rounded-none border-0 transition-colors duration-fast ease-out",
                      side === "left"
                        ? "bg-surface-2 text-foreground"
                        : "bg-transparent text-muted-foreground hover:bg-secondary hover:text-foreground",
                    )}
                  >
                    <PanelLeft className="size-3.5" aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    aria-label="Dock right"
                    aria-pressed={side === "right"}
                    title="Dock right"
                    onClick={() => dockTo("right")}
                    className={cn(
                      "grid size-7 cursor-pointer place-items-center rounded-none border-0 border-l border-line transition-colors duration-fast ease-out",
                      side === "right"
                        ? "bg-surface-2 text-foreground"
                        : "bg-transparent text-muted-foreground hover:bg-secondary hover:text-foreground",
                    )}
                  >
                    <PanelRight className="size-3.5" aria-hidden="true" />
                  </button>
                </div>
                <DialogPrimitive.Close
                  aria-label="Close"
                  className="grid size-7 cursor-pointer place-items-center rounded-none border-0 bg-transparent text-[15px] leading-none text-muted-foreground transition-colors duration-fast ease-out hover:bg-secondary hover:text-foreground"
                >
                  {CLOSE_MARK}
                </DialogPrimitive.Close>
              </div>
            </div>
            <DialogPrimitive.Description className="m-0 text-[12px] leading-normal text-muted-foreground">
              {primary && effectiveScope === "primary"
                ? `${KIND_LABEL[primary.kind]}: ${primary.label}${primary.detail ? ` · ${primary.detail}` : ""}`
                : `Page: ${page.label} · Sent with recent activity to the Powerset team.`}
            </DialogPrimitive.Description>
          </div>
          {primary ? (
            <div role="radiogroup" aria-label="Feedback context" className="grid grid-cols-2 gap-1.5">
              <button
                type="button"
                role="radio"
                aria-checked={effectiveScope === "primary"}
                onClick={() => setScope("primary")}
                className={cn(
                  "min-w-0 cursor-pointer truncate rounded-none border px-2.5 py-1.5 text-left text-[12px] transition-colors duration-fast ease-out",
                  effectiveScope === "primary"
                    ? "border-line-strong bg-surface-2 font-medium text-foreground"
                    : "border-line bg-transparent text-muted-foreground hover:bg-secondary hover:text-foreground",
                )}
                title={`${KIND_LABEL[primary.kind]}: ${primary.label}`}
              >
                {primary.label}
              </button>
              <button
                type="button"
                role="radio"
                aria-checked={effectiveScope === "page"}
                onClick={() => setScope("page")}
                className={cn(
                  "min-w-0 cursor-pointer truncate rounded-none border px-2.5 py-1.5 text-left text-[12px] transition-colors duration-fast ease-out",
                  effectiveScope === "page"
                    ? "border-line-strong bg-surface-2 font-medium text-foreground"
                    : "border-line bg-transparent text-muted-foreground hover:bg-secondary hover:text-foreground",
                )}
              >
                {page.label} page
              </button>
            </div>
          ) : null}
          <FeedbackForm
            notes={notes}
            placeholder={placeholderFor(primary, effectiveScope)}
            send={(comment) => sendFeedback(comment, buildPayload(effectiveScope))}
          />
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  )
}
