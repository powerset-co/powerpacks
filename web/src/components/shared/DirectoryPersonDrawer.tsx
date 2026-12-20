import { useQuery } from "@tanstack/react-query"
import { useEffect, useMemo } from "react"

import { useDrawerSwap } from "@/hooks/useDrawerSwap"
import { errorText } from "@/lib/api/http"
import { fetchSetPersonDetail, type SetPersonDetail } from "@/lib/api/setPeople"
import type { OperatorAttributionItem } from "@/lib/operatorAttribution"
import { LinkedInLink } from "@/pages/searches/run/LinkedInLink"

import { Drawer, DrawerClose } from "./Drawer"
import { HydratedProfileSections } from "./HydratedProfileSections"
import { OperatorSourceList } from "./OperatorAttribution"
import { ProxiedLinkedinAvatar } from "./ProxiedLinkedinAvatar"
import { WarmthBar } from "./WarmthBar"

export interface DirectoryPersonTarget {
  person_id: string
  name: string
  title?: string | null
  location?: string | null
  linkedin_url?: string | null
  profile_picture_url?: string | null
  public_identifier?: string | null
}

export interface DirectoryPersonDrawerProps {
  /** "local" or a Powerset set id. */
  scope: string
  selected: DirectoryPersonTarget | null
  operators: readonly OperatorAttributionItem[]
  onClose: () => void
}

/**
 * Shared hydrated person drawer for Companies (Local & Cloud) and People (Cloud Set).
 * Shows the same avatar header, Connected via cards, Work experience, About, and Education everywhere.
 */
export function DirectoryPersonDrawer({ scope, selected, operators, onClose }: DirectoryPersonDrawerProps) {
  const open = selected !== null
  const next = useMemo(() => ({ selected, operators }), [selected, operators])
  const swap = useDrawerSwap(selected?.person_id ?? null, next, open)
  const shown = swap.content.selected
  const shownOps = swap.content.operators

  useEffect(() => {
    if (!open) return
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [open, onClose])

  return (
    <Drawer
      open={open}
      label={shown?.name ?? "Person details"}
      contentKey={swap.shownId}
      leaving={swap.leaving}
      onTransitionEnd={swap.onTransitionEnd}
    >
      {shown ? <DrawerContent scope={scope} person={shown} operators={shownOps} onClose={onClose} /> : null}
    </Drawer>
  )
}

function DrawerContent({
  scope,
  person,
  operators,
  onClose,
}: {
  scope: string
  person: DirectoryPersonTarget
  operators: readonly OperatorAttributionItem[]
  onClose: () => void
}) {
  const detail = useQuery({
    queryKey: ["directory-person-detail", scope, person.person_id, person.public_identifier ?? ""],
    queryFn: ({ signal }) =>
      fetchSetPersonDetail(person.person_id, signal, {
        scope,
        publicIdentifier: person.public_identifier,
      }),
    staleTime: 60_000,
    retry: false,
  })

  const data: SetPersonDetail | undefined = detail.data
  const hc = data?.hydrated_context ?? null
  const name = hc?.name ?? data?.full_name ?? person.name
  const headline = hc?.headline ?? data?.headline ?? person.title ?? ""
  const location = hc?.location ?? data?.location_raw ?? person.location ?? ""
  const summary = hc?.summary ?? data?.summary ?? ""
  const linkedin = hc?.linkedin_url ?? data?.public_profile_url ?? person.linkedin_url ?? ""
  const avatar =
    hc?.profile_picture_url ?? data?.profile_picture_url ?? person.profile_picture_url ?? undefined
  const positions = hc?.positions ?? []
  const education = hc?.education ?? []
  const hasProfileContent = positions.length > 0 || Boolean(summary.trim()) || education.length > 0

  return (
    <div className="flex min-w-0 max-w-full flex-col gap-5 overflow-hidden">
      <div className="drawer-top flex min-w-0 items-start justify-between gap-3">
        <div className="flex min-w-0 flex-1 items-start gap-3">
          {name ? <ProxiedLinkedinAvatar name={name} src={avatar} size={40} /> : null}
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <h2 className="m-0 break-words text-base font-semibold text-foreground">{name}</h2>
              {linkedin ? <LinkedInLink row={{ name, linkedin_url: linkedin }} /> : null}
            </div>
            {headline ? (
              <p className="m-0 mt-1 break-words text-[13px] text-muted-foreground">{headline}</p>
            ) : null}
            {location ? (
              <p className="m-0 mt-0.5 break-words text-xs text-muted-foreground">{location}</p>
            ) : null}
          </div>
        </div>
        <DrawerClose onClose={onClose} />
      </div>

      {operators.length > 0 ? (
        <section className="flex flex-col gap-2">
          <h3 className="m-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Connected via
          </h3>
          <div className="flex flex-col gap-2">
            {operators.map((op) => (
              <div
                key={op.operator_id}
                className="flex flex-col gap-2 rounded-md border border-line bg-surface-1 p-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-xs font-semibold text-foreground">{op.operator_name}</span>
                  {op.warmth !== null ? (
                    <span className="inline-flex shrink-0 items-center gap-1.5 font-mono text-xs tabular-nums text-foreground">
                      <WarmthBar value={op.warmth} />
                      <span>{op.warmth.toFixed(1)}</span>
                    </span>
                  ) : null}
                </div>
                <OperatorSourceList operator={op} />
              </div>
            ))}
          </div>
        </section>
      ) : null}

      {detail.isPending ? (
        <p className="m-0 text-[13px] text-muted-foreground">Loading full profile…</p>
      ) : detail.error ? (
        <p className="m-0 text-[13px] text-bad">{errorText(detail.error)}</p>
      ) : hasProfileContent ? (
        <HydratedProfileSections positions={positions} summary={summary} education={education} />
      ) : (
        <p className="m-0 text-[13px] text-muted-foreground">No hydrated work history available yet.</p>
      )}
    </div>
  )
}
