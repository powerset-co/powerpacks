import { useState } from "react"

import { Badge } from "@/components/ui/badge"
import type { LocalRelationshipContext } from "@/lib/api/setPeople"
import { eventDate, sentence } from "@/lib/people/copy"
import { newestFirst } from "@/lib/people/events"
import { facetOf, facetText } from "@/lib/people/facets"

import { DetailsSection } from "./DetailsSection"
import { WarmthBar } from "./WarmthBar"

/**
 * Local Deep Context sections (Relationship & Facts, Timeline, Topics) shown inside
 * DirectoryPersonDrawer whenever the clicked person exists in this Mac's local network.
 */
export function LocalRelationshipSections({ context }: { context: LocalRelationshipContext }) {
  const [relationshipOpen, setRelationshipOpen] = useState(true)
  const [timelineOpen, setTimelineOpen] = useState(true)
  const [topicsOpen, setTopicsOpen] = useState(false)

  const kind = (context.relationship_kind ?? "").trim()
  const kindLabel = kind && kind !== "unknown" ? facetText(facetOf("relationship_kind"), kind) : ""
  const summary = (context.relationship_to_owner ?? "").trim()
  const events = context.events ?? []
  const shared = context.shared_context ?? []
  const topics = context.topics ?? []
  const tags = context.tags ?? []
  const note = (context.note ?? "").trim()
  const emails = context.emails ?? []
  const phones = context.phones ?? []
  const warmth = typeof context.warmth === "number" ? context.warmth : null

  const hasRelationshipBlock = Boolean(
    summary ||
    kindLabel ||
    warmth !== null ||
    shared.length ||
    tags.length ||
    note ||
    emails.length ||
    phones.length,
  )

  if (!hasRelationshipBlock && !events.length && !topics.length) return null

  return (
    <div className="flex min-w-0 flex-col gap-4" data-local-relationship-context>
      {hasRelationshipBlock ? (
        <DetailsSection
          sectionKey="local-relationship"
          title="Your relationship"
          badge={
            kindLabel ? (
              <Badge variant="muted" className="shrink-0">
                {kindLabel}
              </Badge>
            ) : undefined
          }
          open={relationshipOpen}
          onToggle={setRelationshipOpen}
        >
          <div className="flex flex-col gap-2.5 text-xs">
            {summary ? <p className="m-0 leading-relaxed text-foreground">{summary}</p> : null}
            <dl className="m-0 grid grid-cols-[96px_minmax(0,1fr)] gap-x-3 gap-y-1.5 text-xs">
              {warmth !== null ? (
                <>
                  <dt className="text-muted-foreground">Warmth</dt>
                  <dd className="m-0 inline-flex items-center gap-1.5 font-mono tabular-nums text-foreground">
                    <WarmthBar value={warmth} />
                    <span>{warmth.toFixed(1)} of 4</span>
                  </dd>
                </>
              ) : null}
              {shared.length > 0 ? (
                <>
                  <dt className="text-muted-foreground">Shared context</dt>
                  <dd className="m-0 flex flex-col gap-1 break-words text-foreground">
                    {shared.map((item, idx) => (
                      <span key={idx}>{sentence(item)}</span>
                    ))}
                  </dd>
                </>
              ) : null}
              {tags.length > 0 ? (
                <>
                  <dt className="text-muted-foreground">Tags</dt>
                  <dd className="m-0 flex flex-wrap gap-1">
                    {tags.map((tag) => (
                      <Badge key={tag} variant="muted">
                        {tag}
                      </Badge>
                    ))}
                  </dd>
                </>
              ) : null}
              {note ? (
                <>
                  <dt className="text-muted-foreground">Note</dt>
                  <dd className="m-0 break-words italic text-muted-foreground">{note}</dd>
                </>
              ) : null}
              {emails.length > 0 ? (
                <>
                  <dt className="text-muted-foreground">Email</dt>
                  <dd className="m-0 flex flex-col gap-0.5 break-all text-foreground">
                    {emails.map((email) => (
                      <span key={email}>{email}</span>
                    ))}
                  </dd>
                </>
              ) : null}
              {phones.length > 0 ? (
                <>
                  <dt className="text-muted-foreground">Phone</dt>
                  <dd className="m-0 flex flex-col gap-0.5 break-all text-foreground">
                    {phones.map((phone) => (
                      <span key={phone}>{phone}</span>
                    ))}
                  </dd>
                </>
              ) : null}
            </dl>
          </div>
        </DetailsSection>
      ) : null}

      {events.length > 0 ? (
        <DetailsSection
          sectionKey="local-timeline"
          title="Timeline"
          count={events.length}
          open={timelineOpen}
          onToggle={setTimelineOpen}
        >
          <ol className="relative m-0 flex list-none flex-col gap-2.5 pl-[18px]" data-local-timeline>
            {newestFirst(events).map((event, idx) => (
              <li
                key={`${event.date}-${idx}`}
                className="relative flex flex-col gap-0.5 text-[13px] leading-snug"
              >
                {idx < events.length - 1 ? (
                  <span
                    aria-hidden="true"
                    className="absolute -left-[14.5px] top-[10px] h-[calc(100%+10px)] w-px bg-line-strong"
                  />
                ) : null}
                <span
                  aria-hidden="true"
                  className={`absolute -left-[18px] top-[6px] z-10 size-2 rounded-full border-[1.5px] ${
                    idx === 0 ? "border-primary bg-primary" : "border-muted-foreground bg-card"
                  }`}
                />
                <time className="text-[11px] font-semibold tracking-wide tabular-nums text-muted-foreground">
                  {eventDate(event.date)}
                </time>
                <span className="break-words text-foreground">{event.summary}</span>
              </li>
            ))}
          </ol>
        </DetailsSection>
      ) : null}

      {topics.length > 0 ? (
        <DetailsSection
          sectionKey="local-topics"
          title="Topics"
          count={topics.length}
          open={topicsOpen}
          onToggle={setTopicsOpen}
        >
          <ul className="m-0 flex list-disc flex-col gap-1 pl-4 text-xs leading-relaxed text-foreground">
            {topics.map((topic) => (
              <li key={topic} className="break-words">
                {topic}
              </li>
            ))}
          </ul>
        </DetailsSection>
      ) : null}
    </div>
  )
}
