import { useQuery } from "@tanstack/react-query"
import { ArrowUpRight } from "lucide-react"
import { useEffect, useMemo, useState } from "react"
import { Link, useInRouterContext } from "react-router-dom"

import { Button } from "@/components/ui/button"
import { useDrawerSwap } from "@/hooks/useDrawerSwap"
import { errorText } from "@/lib/api/http"
import { fetchSetPersonDetail, hasLocalRelationshipContent, type SetPersonDetail } from "@/lib/api/setPeople"
import type { OperatorAttributionItem } from "@/lib/operatorAttribution"
import { cn } from "@/lib/utils"
import { LinkedInLink } from "@/pages/searches/run/LinkedInLink"

import { Drawer, DrawerClose } from "./Drawer"
import { HydratedProfileSections } from "./HydratedProfileSections"
import { LocalRelationshipSections } from "./LocalRelationshipSections"
import { OperatorSourceList } from "./OperatorAttribution"
import { ProxiedLinkedinAvatar } from "./ProxiedLinkedinAvatar"
import { WarmthBar } from "./WarmthBar"

type DrawerTab = "profile" | "relationship"

export interface DirectoryPersonTarget {
  person_id: string
  name: string
  title?: string | null
  location?: string | null
  linkedin_url?: string | null
  profile_picture_url?: string | null
  public_identifier?: string | null
}

export interface OwnNetworkActions {
  onSkip: () => void
  onDelete: () => void
  busy?: boolean
  busyLabel?: string | null
}

export interface DirectoryPersonDrawerProps {
  /** "local" or a Powerset set id. */
  scope: string
  selected: DirectoryPersonTarget | null
  operators: readonly OperatorAttributionItem[]
  onClose: () => void
  /** Passed only from Set People for contacts belonging to the signed-in user's own network. */
  ownNetworkActions?: OwnNetworkActions
}

/**
 * Shared hydrated person drawer for Companies (Local & Cloud) and People (Cloud Set).
 * Shows the same avatar header, Connected via cards, Work experience, About, and Education everywhere.
 */
export function DirectoryPersonDrawer({
  scope,
  selected,
  operators,
  onClose,
  ownNetworkActions,
}: DirectoryPersonDrawerProps) {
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
      {shown ? (
        <DrawerContent
          key={`${scope}:${shown.person_id}:${shown.public_identifier ?? ""}`}
          scope={scope}
          person={shown}
          operators={shownOps}
          onClose={onClose}
          ownNetworkActions={ownNetworkActions}
        />
      ) : null}
    </Drawer>
  )
}

function DrawerContent({
  scope,
  person,
  operators,
  onClose,
  ownNetworkActions,
}: {
  scope: string
  person: DirectoryPersonTarget
  operators: readonly OperatorAttributionItem[]
  onClose: () => void
  ownNetworkActions?: OwnNetworkActions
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
  const inRouter = useInRouterContext()
  const [tab, setTab] = useState<DrawerTab>("profile")
  const [confirmingDelete, setConfirmingDelete] = useState(false)
  const hc = data?.hydrated_context ?? null
  const localContext = scope === "local" ? (data?.local_context ?? null) : null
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
  const hasLocalContent = hasLocalRelationshipContent(localContext)
  const timelineCount = localContext?.events?.length ?? 0
  const activeTab: DrawerTab = hasLocalContent ? tab : "profile"
  const localPeopleHref = localContext?.parent_id
    ? `/people?person=${encodeURIComponent(localContext.parent_id)}`
    : ""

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
            {localPeopleHref ? (
              <div className="mt-1.5">
                {inRouter ? (
                  <Link
                    to={localPeopleHref}
                    onClick={onClose}
                    className="inline-flex items-center gap-1 text-xs font-medium text-primary no-underline hover:underline"
                  >
                    <span>Open full People dossier</span>
                    <ArrowUpRight className="size-3.5" aria-hidden="true" />
                  </Link>
                ) : (
                  <a
                    href={localPeopleHref}
                    className="inline-flex items-center gap-1 text-xs font-medium text-primary no-underline hover:underline"
                  >
                    <span>Open full People dossier</span>
                    <ArrowUpRight className="size-3.5" aria-hidden="true" />
                  </a>
                )}
              </div>
            ) : null}
          </div>
        </div>
        <DrawerClose onClose={onClose} />
      </div>

      {ownNetworkActions ? (
        <div
          className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-line bg-surface-1 px-3 py-2"
          aria-busy={ownNetworkActions.busy ? true : undefined}
        >
          {ownNetworkActions.busy ? (
            <span className="text-xs text-muted-foreground" aria-live="polite">
              {ownNetworkActions.busyLabel ?? "Scrubbing from local search and Powerset cloud…"}
            </span>
          ) : confirmingDelete ? (
            <>
              <span className="text-xs text-foreground">
                Delete {name} from your network and Powerset cloud?
              </span>
              <div className="flex items-center gap-1.5">
                <Button
                  variant="bad"
                  shape="pill"
                  size="sm"
                  onClick={() => {
                    setConfirmingDelete(false)
                    ownNetworkActions.onDelete()
                  }}
                >
                  Confirm delete
                </Button>
                <Button variant="ghost" shape="pill" size="sm" onClick={() => setConfirmingDelete(false)}>
                  Cancel
                </Button>
              </div>
            </>
          ) : (
            <>
              <span className="text-xs text-muted-foreground">In your network</span>
              <div className="flex items-center gap-1.5">
                <Button shape="pill" size="sm" onClick={ownNetworkActions.onSkip}>
                  Skip
                </Button>
                <Button variant="bad" shape="pill" size="sm" onClick={() => setConfirmingDelete(true)}>
                  Delete
                </Button>
              </div>
            </>
          )}
        </div>
      ) : null}

      {hasLocalContent ? (
        <div
          role="tablist"
          aria-label="Person drawer views"
          className="grid grid-cols-2 gap-1 rounded-md border border-line bg-surface-1 p-1"
        >
          <button
            type="button"
            role="tab"
            id="drawer-tab-profile"
            aria-selected={activeTab === "profile"}
            aria-controls="drawer-panel-profile"
            onClick={() => setTab("profile")}
            className={cn(
              "cursor-pointer whitespace-nowrap rounded-[var(--radius-s)] border px-3 py-1.5 text-center text-xs transition-colors duration-fast",
              activeTab === "profile"
                ? "border-line bg-surface-2 font-medium text-foreground"
                : "border-transparent bg-transparent text-muted-foreground hover:bg-surface-2/60 hover:text-foreground",
            )}
          >
            Profile
          </button>
          <button
            type="button"
            role="tab"
            id="drawer-tab-relationship"
            aria-selected={activeTab === "relationship"}
            aria-controls="drawer-panel-relationship"
            onClick={() => setTab("relationship")}
            className={cn(
              "inline-flex cursor-pointer items-center justify-center gap-1.5 whitespace-nowrap rounded-[var(--radius-s)] border px-3 py-1.5 text-xs transition-colors duration-fast",
              activeTab === "relationship"
                ? "border-line bg-surface-2 font-medium text-foreground"
                : "border-transparent bg-transparent text-muted-foreground hover:bg-surface-2/60 hover:text-foreground",
            )}
          >
            <span>Relationship &amp; timeline</span>
            {timelineCount > 0 ? (
              <span className="rounded-full bg-background/80 px-1.5 py-0.5 font-mono text-[10px] leading-none tabular-nums text-muted-foreground">
                {timelineCount}
              </span>
            ) : null}
          </button>
        </div>
      ) : null}

      {detail.isPending ? (
        <p className="m-0 text-[13px] text-muted-foreground">Loading full profile…</p>
      ) : detail.error ? (
        <p className="m-0 text-[13px] text-bad">{errorText(detail.error)}</p>
      ) : activeTab === "relationship" && localContext ? (
        <div role="tabpanel" id="drawer-panel-relationship" aria-labelledby="drawer-tab-relationship">
          <LocalRelationshipSections key={localContext.parent_id} context={localContext} />
        </div>
      ) : (
        <div
          role={hasLocalContent ? "tabpanel" : undefined}
          id={hasLocalContent ? "drawer-panel-profile" : undefined}
          aria-labelledby={hasLocalContent ? "drawer-tab-profile" : undefined}
          className="flex min-w-0 flex-col gap-5"
        >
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
                      <span className="truncate text-xs font-semibold text-foreground">
                        {op.operator_name}
                      </span>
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
          {hasProfileContent ? (
            <HydratedProfileSections positions={positions} summary={summary} education={education} />
          ) : (
            <p className="m-0 text-[13px] text-muted-foreground">No hydrated work history available yet.</p>
          )}
        </div>
      )}
    </div>
  )
}
