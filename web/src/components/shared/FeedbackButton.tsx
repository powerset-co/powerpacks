import { useRef, useState } from "react"
import { useLocation } from "react-router-dom"

import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { sendFeedback } from "@/lib/api/feedback"
import { useActiveFeedbackContext, type FeedbackFocus } from "@/lib/feedbackContext"
import { pageAt } from "@/lib/nav"
import { cn } from "@/lib/utils"

import { FeedbackForm } from "./FeedbackForm"
import { FlagIcon } from "./icons/actions"

type TargetScope = "primary" | "page"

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

function placeholderFor(focus: FeedbackFocus | null, scope: TargetScope): string {
  if (scope === "page" || focus === null) return "What's working, what isn't, or what looks wrong?"
  if (focus.kind === "search_run") return "What should change about this search?"
  if (focus.kind === "person" || focus.kind === "directory_person" || focus.kind === "search_candidate") {
    return "What's wrong or missing for this person?"
  }
  if (focus.kind === "review_card") return "Wrong match or missing info for this profile?"
  return "What's working, what isn't, or what looks wrong?"
}

/** The app's single persistent feedback trigger in the bottom-right corner. Opens a context-aware
 *  dialog pre-scoped to whatever entity is currently open (drawer, search, candidate, company,
 *  review card, chat, logbook) or the current page, and ships the recent semantic activity trail. */
export function FeedbackButton() {
  const { pathname, search } = useLocation()
  const page = pageAt(pathname)
  const { primary, buildPayload } = useActiveFeedbackContext(pathname, search, page.label)
  const [open, setOpen] = useState(false)
  const [scope, setScope] = useState<TargetScope>("primary")
  const notes = useRef<HTMLTextAreaElement>(null)

  const effectiveScope: TargetScope = primary ? scope : "page"

  const handleOpenChange = (next: boolean) => {
    if (next) setScope("primary")
    setOpen(next)
  }

  return (
    <Dialog open={open} onOpenChange={handleOpenChange}>
      <DialogTrigger
        type="button"
        aria-label="Send feedback"
        data-feedback-button
        className="fixed bottom-4 right-4 z-[75] inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-none border border-line-strong bg-card px-2.5 text-[12px] font-medium text-muted-foreground shadow-[var(--shadow-2)] transition-colors duration-fast ease-out hover:border-muted-foreground hover:bg-surface-2 hover:text-foreground"
      >
        <FlagIcon className="size-[13px] shrink-0" />
        <span>Feedback</span>
      </DialogTrigger>
      <DialogContent
        className="w-[min(464px,calc(100%-32px))] gap-5 p-6"
        // Typing a note must not reach the page's own keyboard shortcuts.
        onKeyDown={(event) => event.stopPropagation()}
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          notes.current?.focus()
        }}
      >
        <DialogHeader>
          <DialogTitle className="text-[15px] font-semibold">Send feedback</DialogTitle>
          <DialogDescription className="text-[12px]">
            {primary && effectiveScope === "primary"
              ? `${KIND_LABEL[primary.kind]}: ${primary.label}${primary.detail ? ` · ${primary.detail}` : ""}`
              : `Page: ${page.label} · Sent with recent activity to the Powerset team.`}
          </DialogDescription>
        </DialogHeader>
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
      </DialogContent>
    </Dialog>
  )
}
