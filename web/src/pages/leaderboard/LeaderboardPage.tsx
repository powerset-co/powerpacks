import { useQuery } from "@tanstack/react-query"
import { Award, Check, Crown, Lock, Medal, Minus, RefreshCw, Trophy, Users } from "lucide-react"
import { useCallback, useEffect, useRef, useState, type PointerEvent, type ReactNode } from "react"
import { createPortal } from "react-dom"

import { initials, Page } from "@/components/shared"
import { CHANNEL_ICON } from "@/components/shared/icons/channels"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { useFloatPanel } from "@/hooks/useFloatPanel"
import { usePresence } from "@/hooks/usePresence"
import { ACCOUNT_KEY, fetchAccount } from "@/lib/api/account"
import { errorText } from "@/lib/api/http"
import { fetchLeaderboard, type LeaderboardSourceKey, type LeaderboardSourceStatus } from "@/lib/api/team"
import { cn } from "@/lib/utils"

const LEADERBOARD_KEY = ["team", "leaderboard"] as const
const SOURCE_ORDER: readonly LeaderboardSourceKey[] = ["linkedin", "gmail", "whatsapp", "imessage"]
const POPOVER_WIDTH = 264
const HOVER_CLOSE_MS = 150

const SOURCE_META: Record<
  LeaderboardSourceKey,
  {
    label: string
    icon: (className?: string) => ReactNode
    linkedClass: string
  }
> = {
  linkedin: {
    label: "LinkedIn",
    icon: (cls) => {
      const Icon = CHANNEL_ICON.linkedin
      return <Icon aria-hidden="true" className={cn("size-3.5", cls)} />
    },
    linkedClass: "border-[#0A66C2]/25 bg-[#0A66C2]/10 text-[#0A66C2]",
  },
  gmail: {
    label: "Gmail",
    icon: (cls) => {
      const Icon = CHANNEL_ICON.gmail
      return <Icon aria-hidden="true" className={cn("size-3.5", cls)} />
    },
    linkedClass: "border-[#DD3D17]/25 bg-[#DD3D17]/10 text-[#DD3D17]",
  },
  whatsapp: {
    label: "WhatsApp",
    icon: (cls) => {
      const Icon = CHANNEL_ICON.whatsapp
      return <Icon aria-hidden="true" className={cn("size-3.5", cls)} />
    },
    linkedClass: "border-[#16A34A]/25 bg-[#16A34A]/10 text-[#15803D]",
  },
  imessage: {
    label: "iMessage",
    icon: (cls) => {
      const Icon = CHANNEL_ICON.imessage
      return <Icon aria-hidden="true" className={cn("size-3.5", cls)} />
    },
    linkedClass: "border-[#2563EB]/25 bg-[#2563EB]/10 text-[#1D4ED8]",
  },
}

function formatCompactCount(count: number): string {
  if (count >= 10_000) return `${(count / 1000).toFixed(1).replace(/\.0$/, "")}k`
  if (count >= 1_000) return `${(count / 1000).toFixed(1)}k`
  return count.toLocaleString()
}

function formatRelativeTime(iso: string | null): string {
  if (!iso) return "Not synced"
  const timestamp = Date.parse(iso)
  if (Number.isNaN(timestamp)) return "Not synced"
  const deltaSeconds = Math.max(0, Math.round((Date.now() - timestamp) / 1000))
  if (deltaSeconds < 60) return "just now"
  const minutes = Math.round(deltaSeconds / 60)
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours}h ago`
  const days = Math.round(hours / 24)
  if (days < 30) return `${days}d ago`
  const months = Math.round(days / 30)
  return `${months}mo ago`
}

function RankBadge({ rank }: { rank: number }) {
  if (rank === 1) {
    return (
      <span
        className="inline-flex size-7 items-center justify-center rounded-full bg-amber-500/15 text-amber-600 ring-1 ring-amber-500/30"
        title="Rank #1"
      >
        <Crown className="size-3.5" strokeWidth={2.2} />
      </span>
    )
  }
  if (rank === 2) {
    return (
      <span
        className="inline-flex size-7 items-center justify-center rounded-full bg-slate-400/15 text-slate-600 ring-1 ring-slate-400/35"
        title="Rank #2"
      >
        <Medal className="size-3.5" strokeWidth={2.2} />
      </span>
    )
  }
  if (rank === 3) {
    return (
      <span
        className="inline-flex size-7 items-center justify-center rounded-full bg-orange-500/15 text-orange-700 ring-1 ring-orange-500/30"
        title="Rank #3"
      >
        <Award className="size-3.5" strokeWidth={2.2} />
      </span>
    )
  }
  return (
    <span className="inline-flex size-7 items-center justify-center font-mono text-xs font-medium text-muted-foreground">
      #{rank}
    </span>
  )
}

function LinkedProgressCell({ count, total }: { count: number; total: number }) {
  const full = count >= total
  const pct = total > 0 ? Math.min(100, Math.round((count / total) * 100)) : 0
  return (
    <div className="flex items-center gap-2.5">
      <div className="h-1.5 w-14 overflow-hidden rounded-full bg-secondary">
        <div
          className={cn("h-full rounded-full transition-all", full ? "bg-emerald-500" : "bg-primary")}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span
        className={cn(
          "font-mono text-xs font-semibold tabular-nums",
          full ? "text-emerald-700" : "text-foreground",
        )}
      >
        {count}/{total}
      </span>
    </div>
  )
}

function formatAccountLabel(source: LeaderboardSourceKey, value: string): string {
  if (source !== "whatsapp" && source !== "imessage") return value
  const digits = value.replace(/\D/g, "")
  if (digits.length === 11 && digits.startsWith("1")) {
    return `+1 (${digits.slice(1, 4)}) ${digits.slice(4, 7)}-${digits.slice(7)}`
  }
  if (digits.length === 10) {
    return `+1 (${digits.slice(0, 3)}) ${digits.slice(3, 6)}-${digits.slice(6)}`
  }
  return value
}

/** Hover/click-to-pin popover matching operator attribution (NetworkSources) for linked accounts. */
function SourceAccountsPopover({
  label,
  source,
  contacts,
  accounts,
  children,
}: {
  label: string
  source: LeaderboardSourceKey
  contacts: number
  accounts: readonly string[]
  children: ReactNode
}) {
  const meta = SOURCE_META[source]
  const [pinned, setPinned] = useState(false)
  const unpin = useCallback(() => setPinned(false), [])
  const { anchor, panel: box, place, open, show, hide } = useFloatPanel(POPOVER_WIDTH, unpin)
  const presence = usePresence(place)
  const timer = useRef<number | undefined>(undefined)
  const stay = useCallback(() => window.clearTimeout(timer.current), [])
  useEffect(() => stay, [stay])

  const leave = () => {
    stay()
    if (!pinned) timer.current = window.setTimeout(hide, HOVER_CLOSE_MS)
  }
  const enter = (event: PointerEvent<HTMLElement>) => {
    stay()
    if (event.pointerType === "mouse") show()
  }
  const click = () => {
    setPinned(!pinned)
    if (pinned) hide()
    else show()
  }

  return (
    <span className="inline-flex" onPointerEnter={enter} onPointerLeave={leave}>
      <button
        ref={anchor}
        type="button"
        aria-expanded={open}
        aria-label={label}
        onClick={click}
        className="inline-flex cursor-pointer border-0 bg-transparent p-0 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
      >
        {children}
      </button>
      {presence.mounted && presence.shown
        ? createPortal(
            <div
              ref={box}
              role="region"
              aria-label={label}
              className="float-panel rise fixed flex w-[min(264px,calc(100vw-32px))] flex-col gap-2.5 p-3"
              data-open={presence.open}
              style={presence.shown}
              onTransitionEnd={presence.onTransitionEnd}
              onPointerEnter={stay}
              onPointerLeave={leave}
            >
              <div className="flex items-center justify-between gap-3 text-xs">
                <span className="inline-flex items-center gap-1.5 font-semibold text-foreground">
                  {meta.icon("size-3.5")}
                  <span>{meta.label}</span>
                </span>
                <span className="text-[11px] text-muted-foreground tabular-nums">
                  {contacts > 0 ? `${contacts.toLocaleString()} contacts` : "Linked"}
                </span>
              </div>
              <ul className="m-0 flex list-none flex-col gap-1.5 border-t border-line pt-2 p-0">
                {accounts.map((item) => (
                  <li
                    key={item}
                    className={cn(
                      "truncate text-xs text-foreground",
                      (source === "whatsapp" || source === "imessage") && "font-mono tabular-nums",
                    )}
                    title={formatAccountLabel(source, item)}
                  >
                    {formatAccountLabel(source, item)}
                  </li>
                ))}
              </ul>
            </div>,
            document.body,
          )
        : null}
    </span>
  )
}

function SourceStatusCell({
  source,
  status,
  memberName,
}: {
  source: LeaderboardSourceKey
  status: LeaderboardSourceStatus
  memberName: string
}) {
  const meta = SOURCE_META[source]
  if (!status.linked) {
    return (
      <span
        className="inline-flex items-center justify-center rounded-full border border-dashed border-line px-2 py-0.5 text-[11px] text-faint"
        title={`${meta.label}: not linked yet`}
      >
        <Minus className="size-3" />
      </span>
    )
  }
  const accounts = (status.accounts ?? []).filter((item) => item.trim().length > 0)
  const pill = (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium tabular-nums transition-opacity",
        meta.linkedClass,
        accounts.length > 0 && "hover:opacity-85",
      )}
      title={accounts.length > 0 ? undefined : `${meta.label}: ${status.contacts.toLocaleString()} contacts`}
    >
      <Check className="size-3 shrink-0" strokeWidth={2.5} />
      {status.contacts > 0 ? <span>{formatCompactCount(status.contacts)}</span> : <span>Linked</span>}
    </span>
  )
  if (accounts.length === 0) return pill
  return (
    <SourceAccountsPopover
      label={`${meta.label} accounts for ${memberName}`}
      source={source}
      contacts={status.contacts}
      accounts={accounts}
    >
      {pill}
    </SourceAccountsPopover>
  )
}

function SummaryCard({
  label,
  value,
  subtext,
  icon,
}: {
  label: string
  value: string
  subtext?: string
  icon: ReactNode
}) {
  return (
    <div className="rounded-[var(--radius-m)] border border-line bg-card p-4">
      <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
        <span>{label}</span>
        {icon}
      </div>
      <div className="mt-2 font-mono text-2xl font-semibold tracking-tight text-foreground tabular-nums">
        {value}
      </div>
      {subtext ? <p className="m-0 mt-1 text-[11px] text-muted-foreground">{subtext}</p> : null}
    </div>
  )
}

/** @powerset.co-only Powerpacks source-linking leaderboard. */
export function LeaderboardPage() {
  const account = useQuery({ queryKey: ACCOUNT_KEY, queryFn: ({ signal }) => fetchAccount(signal) })
  const onTeam = account.data?.email?.toLowerCase().endsWith("@powerset.co") ?? false

  const leaderboard = useQuery({
    queryKey: LEADERBOARD_KEY,
    queryFn: ({ signal }) => fetchLeaderboard(signal),
    enabled: onTeam,
    staleTime: 60_000,
  })

  if (account.isLoading) {
    return (
      <Page title="Leaderboard">
        <div className="grid grid-cols-4 gap-3 max-[760px]:grid-cols-2">
          {Array.from({ length: 4 }).map((_, idx) => (
            <Skeleton key={idx} className="h-24 w-full rounded-[var(--radius-m)]" />
          ))}
        </div>
      </Page>
    )
  }

  if (!onTeam) {
    return (
      <Page title="Leaderboard">
        <div className="flex flex-col items-center gap-3 rounded-[var(--radius-m)] border border-line bg-card px-6 py-10 text-center">
          <span className="inline-flex size-10 items-center justify-center rounded-full bg-secondary text-muted-foreground">
            <Lock className="size-4" />
          </span>
          <h2 className="m-0 text-sm font-semibold text-foreground">Powerset Team Only</h2>
          <p className="m-0 max-w-md text-[13px] text-muted-foreground">
            The Powerpacks source-linking leaderboard is only available to signed-in @powerset.co accounts.
          </p>
        </div>
      </Page>
    )
  }

  const summary = leaderboard.data?.summary
  const entries = leaderboard.data?.entries ?? []
  const totalMembers = summary?.total_members ?? 0

  return (
    <Page
      title="Leaderboard"
      actions={
        <Button
          variant="outline"
          size="sm"
          onClick={() => void leaderboard.refetch()}
          disabled={leaderboard.isFetching}
        >
          <RefreshCw className={cn("size-3.5", leaderboard.isFetching && "animate-spin")} />
          Refresh
        </Button>
      }
    >
      <p className="m-0 -mt-2 max-w-[720px] text-[13px] text-muted-foreground">
        Live Powerpacks source-linking status across @powerset.co members — ranked by linked sources (4 → 0),
        then deduplicated network contacts.
      </p>

      {leaderboard.error ? (
        <div className="flex items-center justify-between gap-3 rounded-[var(--radius-m)] border border-bad/30 bg-bad-soft px-4 py-3 text-[13px] text-bad">
          <span>{errorText(leaderboard.error)}</span>
          <Button variant="outline" size="sm" onClick={() => void leaderboard.refetch()}>
            Retry
          </Button>
        </div>
      ) : null}

      <div className="grid grid-cols-4 gap-3 max-[760px]:grid-cols-2">
        {leaderboard.isLoading ? (
          Array.from({ length: 4 }).map((_, idx) => (
            <Skeleton key={idx} className="h-24 w-full rounded-[var(--radius-m)]" />
          ))
        ) : (
          <>
            <SummaryCard
              label="Powerset Members"
              value={String(totalMembers)}
              subtext="Active @powerset.co accounts"
              icon={<Users className="size-4 text-muted-foreground" />}
            />
            <SummaryCard
              label="Fully Linked (4/4)"
              value={String(summary?.fully_linked_members ?? 0)}
              subtext={
                totalMembers > 0
                  ? `${Math.round(((summary?.fully_linked_members ?? 0) / totalMembers) * 100)}% of team`
                  : undefined
              }
              icon={<Trophy className="size-4 text-amber-500" />}
            />
            <SummaryCard
              label="Avg Sources Linked"
              value={`${(summary?.avg_sources_linked ?? 0).toFixed(1)} / 4`}
              subtext="LinkedIn · Gmail · WhatsApp · iMessage"
              icon={<Check className="size-4 text-emerald-600" />}
            />
            <SummaryCard
              label="Team Network Size"
              value={(summary?.team_unique_contacts ?? 0).toLocaleString()}
              subtext="Deduplicated contacts across team"
              icon={<Award className="size-4 text-primary" />}
            />
          </>
        )}
      </div>

      {summary ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-medium text-muted-foreground">Source adoption:</span>
          {SOURCE_ORDER.map((source) => {
            const meta = SOURCE_META[source]
            const linkedCount = summary.source_adoption[source]
            return (
              <span
                key={source}
                className="inline-flex items-center gap-1.5 rounded-full border border-line bg-card px-2.5 py-1 text-xs text-foreground"
              >
                {meta.icon("size-3.5")}
                <span className="font-medium">{meta.label}</span>
                <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
                  {linkedCount}/{totalMembers}
                </span>
              </span>
            )
          })}
        </div>
      ) : null}

      <div className="min-w-0 overflow-hidden rounded-[var(--radius-m)] border border-line bg-card">
        <div className="border-b border-line px-4 py-3">
          <h2 className="m-0 text-sm font-semibold text-foreground">All Powerset Members</h2>
          <p className="m-0 mt-0.5 text-xs text-muted-foreground">
            Sorted by linked sources (4 → 0), then deduplicated network contacts (highest first).
          </p>
        </div>
        <div className="w-full overflow-x-auto">
          <table className="w-full border-collapse text-left text-[13px]">
            <thead>
              <tr className="border-b border-line bg-secondary/40 text-xs font-medium text-muted-foreground">
                <th className="w-12 px-3 py-2.5 font-medium">Rank</th>
                <th className="min-w-[172px] px-3 py-2.5 font-medium">Member</th>
                <th className="w-28 px-3 py-2.5 font-medium">Linked</th>
                {SOURCE_ORDER.map((source) => (
                  <th key={source} className="px-2.5 py-2.5 text-center font-medium">
                    <span className="inline-flex items-center gap-1.5">
                      {SOURCE_META[source].icon("size-3.5")}
                      <span>{SOURCE_META[source].label}</span>
                    </span>
                  </th>
                ))}
                <th className="whitespace-nowrap px-3 py-2.5 text-right font-medium">Network</th>
                <th className="whitespace-nowrap px-3 py-2.5 text-right font-medium">Last Sync</th>
              </tr>
            </thead>
            <tbody>
              {leaderboard.isLoading ? (
                Array.from({ length: 5 }).map((_, idx) => (
                  <tr key={idx} className="border-b border-line last:border-b-0">
                    <td colSpan={9} className="px-4 py-3">
                      <Skeleton className="h-7 w-full" />
                    </td>
                  </tr>
                ))
              ) : entries.length === 0 ? (
                <tr>
                  <td colSpan={9} className="px-4 py-10 text-center text-[13px] text-muted-foreground">
                    No @powerset.co members found yet.
                  </td>
                </tr>
              ) : (
                entries.map((entry) => (
                  <tr
                    key={entry.operator_id}
                    className={cn(
                      "border-b border-line transition-colors last:border-b-0 hover:bg-secondary/40",
                      entry.is_current_user && "bg-primary/5 hover:bg-primary/10",
                    )}
                  >
                    <td className="px-3 py-3">
                      <RankBadge rank={entry.rank} />
                    </td>
                    <td className="px-3 py-3">
                      <div className="flex min-w-0 items-center gap-2.5">
                        <span className="grid size-8 shrink-0 place-items-center rounded-full bg-secondary font-mono text-[11px] font-semibold text-foreground">
                          {initials(entry.name || entry.email)}
                        </span>
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <span className="truncate font-semibold text-foreground">{entry.name}</span>
                            {entry.is_current_user ? (
                              <Badge variant="outline" className="px-1.5 py-0 text-[10px]">
                                You
                              </Badge>
                            ) : null}
                          </div>
                          <div className="truncate text-xs text-muted-foreground">{entry.email}</div>
                        </div>
                      </div>
                    </td>
                    <td className="px-3 py-3">
                      <LinkedProgressCell count={entry.sources_linked_count} total={entry.total_sources} />
                    </td>
                    {SOURCE_ORDER.map((source) => (
                      <td key={source} className="px-2.5 py-3 text-center">
                        <SourceStatusCell
                          source={source}
                          status={entry.sources[source]}
                          memberName={entry.name || entry.email}
                        />
                      </td>
                    ))}
                    <td className="whitespace-nowrap px-3 py-3 text-right font-mono text-[13px] font-semibold text-foreground tabular-nums">
                      {entry.total_contacts.toLocaleString()}
                    </td>
                    <td className="whitespace-nowrap px-3 py-3 text-right text-xs text-muted-foreground">
                      {formatRelativeTime(entry.last_synced_at)}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>
    </Page>
  )
}
