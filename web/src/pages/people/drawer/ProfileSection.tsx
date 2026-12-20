import { FactList, HydratedProfileSections } from "@/components/shared"
import type { PersonDetail } from "@/types/people"

import { Pair } from "./Pair"

function hasStructuredProfile(detail: PersonDetail): boolean {
  const hc = detail.hydrated_context
  if (!hc) return false
  return Boolean(
    (hc.positions?.length ?? 0) > 0 || (hc.summary ?? "").trim() || (hc.education?.length ?? 0) > 0,
  )
}

/**
 * Consistent hydrated profile block (Work experience, About, Education) for Local People.
 * Uses the exact same HydratedProfileSections component as Companies and Set People when
 * hydrated_context is present, falling back to plain imported LinkedIn lines otherwise.
 */
export function ProfileSection({
  detail,
  showLocation = true,
}: {
  detail: PersonDetail
  showLocation?: boolean
}) {
  if (hasStructuredProfile(detail)) {
    const hc = detail.hydrated_context
    return (
      <div className="dsec profile">
        <HydratedProfileSections
          positions={hc?.positions}
          summary={hc?.summary ?? detail.summary}
          education={hc?.education}
        />
      </div>
    )
  }

  const hasFallback = Boolean(
    detail.summary ||
    detail.experiences.length ||
    detail.education.length ||
    (showLocation && detail.location),
  )
  if (!hasFallback) return null

  return (
    <div className="dsec profile">
      {detail.summary ? <p>{detail.summary}</p> : null}
      <dl className="kv">
        {showLocation ? <Pair term="Location">{detail.location}</Pair> : null}
        <Pair term="Work">{detail.experiences.length ? <FactList items={detail.experiences} /> : null}</Pair>
        <Pair term="Education">{detail.education.length ? <FactList items={detail.education} /> : null}</Pair>
      </dl>
    </div>
  )
}
