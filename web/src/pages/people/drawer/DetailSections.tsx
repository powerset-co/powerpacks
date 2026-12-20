import { DetailsSection } from "@/components/shared"
import { eventDate } from "@/lib/people/copy"
import { newestFirst } from "@/lib/people/events"
import type { Person, PersonDetail } from "@/types/people"

import { ConfidenceSection } from "./ConfidenceSection"
import { DecisionSection } from "./DecisionSection"
import { FactsSection } from "./FactsSection"
import { ProfileSection } from "./ProfileSection"
import { RelationshipSection } from "./RelationshipSection"
import type { SectionState } from "./sections"

interface DetailSectionsProps {
  row: Person
  detail: PersonDetail
  section: SectionState
  onRefresh: () => void
  onDelete: (ids: readonly string[]) => void
}

// The drawer's sections in page order: the call (folded), then what we know, then how it reads.
// A section with nothing to say is left out. A LinkedIn-only person has no messages, so nothing
// to decide or read: their profile alone.
export function DetailSections({ row, detail, section, onRefresh, onDelete }: DetailSectionsProps) {
  if (row.linkedin_only) return <ProfileSection detail={detail} />
  return (
    <>
      <ProfileSection detail={detail} showLocation={false} />
      <DecisionSection
        row={row}
        detail={detail}
        onRefresh={onRefresh}
        onDelete={onDelete}
        {...section("decision")}
      />
      <FactsSection detail={detail} {...section("facts")} />
      {detail.events.length ? (
        <DetailsSection
          sectionKey="timeline"
          title="Timeline"
          count={detail.events.length}
          {...section("timeline")}
        >
          <ol className="timeline">
            {newestFirst(detail.events).map((event, position) => (
              <li key={position}>
                <time>{eventDate(event.date)}</time>
                <span>{event.summary}</span>
              </li>
            ))}
          </ol>
        </DetailsSection>
      ) : null}
      <RelationshipSection row={row} detail={detail} onRefresh={onRefresh} {...section("relationship")} />
      {detail.topics.length ? (
        <DetailsSection
          sectionKey="topics"
          title="Topics"
          count={detail.topics.length}
          {...section("topics")}
        >
          <ul className="plain">
            {detail.topics.map((topic) => (
              <li key={topic}>{topic}</li>
            ))}
          </ul>
        </DetailsSection>
      ) : null}
      {detail.dossier_html ? (
        <DetailsSection sectionKey="dossier" title="Dossier" {...section("dossier")}>
          <div className="dossier" dangerouslySetInnerHTML={{ __html: detail.dossier_html }} />
        </DetailsSection>
      ) : null}
      <ConfidenceSection detail={detail} {...section("confidence")} />
    </>
  )
}
