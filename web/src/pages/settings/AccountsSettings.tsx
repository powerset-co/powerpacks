import { useQuery, useQueryClient } from "@tanstack/react-query"
import { type ReactNode, useState } from "react"
import { Link } from "react-router-dom"
import { TriangleAlert } from "lucide-react"

import { EmptyState, CHANNEL_ICON, Spinner } from "@/components/shared"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { fetchAccounts, reconnectGmail, removeGmail } from "@/lib/api/accounts"
import { errorText } from "@/lib/api/http"
import { CHANNELS } from "@/lib/channels"
import { ago, stamp } from "@/lib/copy"
import { isDesktop } from "@/lib/desktop"
import { cn } from "@/lib/utils"
import type { Account, AccountSource, Job, JobsPayload } from "@/types/accounts"

import { AccountsPanel } from "./AccountsPanel"
import { Connect } from "@/pages/install/Connect"
import { ConnectionRow } from "@/components/shared/ConnectionRow"

// While a sync or sign-in runs, re-read the accounts (and their jobs) this often.
const JOB_POLL_MS = 2_000

function busy(job: Job | undefined): boolean {
  return job?.state === "running"
}

/** A card's job: a Gmail account's by its address, iMessage's or WhatsApp's by source. */
function jobFor(account: Account, jobs: JobsPayload): Job | undefined {
  return jobs[account.source === "gmail" ? account.name : account.source]
}

/** The connected message accounts, read live from each source's store on every load. */
export function AccountsSettings({ panel = false }: { panel?: boolean }) {
  const accounts = useQuery({
    queryKey: ["accounts"],
    queryFn: ({ signal }) => fetchAccounts(signal),
    refetchInterval: (query) =>
      Object.values(query.state.data?.jobs ?? {}).some(busy) ? JOB_POLL_MS : false,
    // A sync finishes whether or not this tab is showing; keep asking so it lands.
    refetchIntervalInBackground: true,
  })

  const detail = (source: AccountSource): ReactNode => {
    if (accounts.isPending) return <Skeleton aria-label="Loading account details" className="h-16 w-full" />
    const data = accounts.data
    if (!data) return null
    const matching = data.accounts.filter((account) => account.source === source)
    const gmailBusy = Object.entries(data.jobs).some(([key, job]) => key.includes("@") && busy(job))
    return matching.length ? (
      <div className="flex flex-col divide-y divide-line [&>*+*]:pt-4 [&>*]:pb-4 [&>:last-child]:pb-0">
        {matching.map((account) => (
          <AccountDetails
            key={account.name}
            account={account}
            job={jobFor(account, data.jobs)}
            reconnectBlocked={source === "gmail" && gmailBusy && !busy(jobFor(account, data.jobs))}
          />
        ))}
      </div>
    ) : (
      <p className="m-0 text-xs text-muted-foreground">No imported data yet.</p>
    )
  }
  const details = {
    gmail: detail("gmail"),
    imessage: detail("imessage"),
    whatsapp: detail("whatsapp"),
    linkedin: detail("linkedin"),
  }
  if (panel)
    return (
      <AccountsPanel
        details={details}
        accounts={accounts.data}
        error={accounts.error ? errorText(accounts.error) : null}
      />
    )
  return (
    <section className="flex flex-col gap-3" aria-label="Accounts">
      {accounts.error && <EmptyState>{errorText(accounts.error)}</EmptyState>}
      {isDesktop() ? (
        <Connect details={details} />
      ) : (
        <ul
          className="m-0 flex list-none flex-col divide-y divide-line overflow-hidden rounded-[var(--radius-m)] border border-line-strong bg-card p-0"
          aria-label="Accounts"
        >
          {accounts.isPending ? (
            <li className="p-4">
              <Skeleton aria-label="Loading accounts" className="h-16 w-full" />
            </li>
          ) : null}
          {Array.from(new Set(accounts.data?.accounts.map((account) => account.source))).map((source) => {
            const sourceAccounts =
              accounts.data?.accounts.filter((account) => account.source === source) ?? []
            const Icon = CHANNEL_ICON[source]
            return (
              <ConnectionRow
                key={source}
                title={CHANNELS[source].title}
                icon={<Icon className="size-[18px]" />}
                why="Sync status and imported data"
                state={
                  sourceAccounts.some((account) => account.health === "error")
                    ? "attention"
                    : sourceAccounts.some((account) => account.health !== "off")
                      ? "ready"
                      : "needed"
                }
                details={details[source]}
              />
            )
          })}
        </ul>
      )}
      {accounts.isPending ? <Skeleton aria-label="Loading sync schedule" className="h-4 w-48" /> : null}
      {accounts.data && <ScheduleLine scheduled={accounts.data.scheduled} />}
    </section>
  )
}

function ScheduleLine({ scheduled }: { scheduled: string | null }) {
  return (
    <p className="m-0 text-xs text-muted-foreground">
      {scheduled ? (
        `Syncs ${scheduled}.`
      ) : (
        <>
          Automatic sync is off.{" "}
          <Link to="/tasks" className="font-semibold text-info no-underline hover:underline">
            Set it up
          </Link>
        </>
      )}
    </p>
  )
}

interface AccountDetailsProps {
  account: Account
  job: Job | undefined
  reconnectBlocked?: boolean
}

function AccountDetails({ account, job, reconnectBlocked = false }: AccountDetailsProps) {
  const running = busy(job)
  const note = job && (running || job.state === "failed") ? job.step : account.note
  const tone = job?.state === "failed" ? "error" : running ? "ok" : account.health
  return (
    <div data-account={account.source}>
      {/* Gmail can keep several mailboxes, so each names its own, as a badge the eye can land on
          between one mailbox's numbers and the next's; the other sources have one. */}
      {account.source === "gmail" ? (
        <Badge variant="outline" className="mb-2 max-w-full truncate">
          {account.name}
        </Badge>
      ) : null}
      {/* The note, then what to do about it, on one left-aligned line. */}
      <p
        data-tone={tone}
        aria-live="polite"
        className="m-0 mt-1 flex min-h-7 flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground"
      >
        {running && <Spinner />}
        {!running && (tone === "error" || tone === "warning") && (
          <TriangleAlert
            aria-hidden
            className={cn("size-3 shrink-0", tone === "error" ? "text-bad" : "text-warn")}
          />
        )}
        <span>{note}</span>
        {!running && <CardAction account={account} reconnectBlocked={reconnectBlocked} />}
      </p>
      <dl className="m-0 mt-3 grid grid-cols-2 gap-4">
        {account.source === "linkedin" ? (
          <>
            <Stat label="Connections" value={account.contacts.toLocaleString()} />
            <Stat label="Export saved" value={stamp(account.last_sync_at)} />
          </>
        ) : (
          <>
            <Stat label="Messages" value={account.messages.toLocaleString()} />
            <Stat label="Contacts" value={account.contacts.toLocaleString()} />
            <Stat label="Newest message" value={ago(account.latest_message_at)} />
            <Stat label="Last sync" value={stamp(account.last_sync_at)} />
          </>
        )}
      </dl>
    </div>
  )
}

/** What a card asks of the person: a Gmail mailbox reconnects (when its sign-in expired) or is
 *  removed right here. Syncing is Scheduled tasks' (Refresh now and the weekly run). */
function CardAction({ account, reconnectBlocked }: { account: Account; reconnectBlocked: boolean }) {
  if (account.source === "gmail")
    return (
      <MailboxActions
        email={account.name}
        expired={account.health === "error"}
        reconnectBlocked={reconnectBlocked}
      />
    )
  return null
}

/** Reconnect opens Google's sign-in and syncs once it lands; Remove stops listing and syncing the
 *  mailbox (one that can never sign in again, like an old job's). Its mail stays on this Mac. */
function MailboxActions({
  email,
  expired,
  reconnectBlocked,
}: {
  email: string
  expired: boolean
  reconnectBlocked: boolean
}) {
  const client = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState<"reconnect" | "remove" | null>(null)
  const act = (kind: "reconnect" | "remove", action: (email: string) => Promise<void>) => {
    setError(null)
    setPending(kind)
    action(email)
      .then(() => client.invalidateQueries({ queryKey: ["accounts"] }))
      .catch((caught: unknown) => setError(errorText(caught)))
      .finally(() => setPending(null))
  }
  return (
    <>
      {expired && (
        <Button
          size="sm"
          variant="ok"
          disabled={pending === "reconnect" || reconnectBlocked}
          title={reconnectBlocked ? "Finish signing in to the other mailbox first" : undefined}
          onClick={() => act("reconnect", reconnectGmail)}
        >
          {pending === "reconnect" ? "Starting…" : "Reconnect"}
        </Button>
      )}
      <Button
        size="sm"
        variant="ghost"
        disabled={pending === "remove"}
        onClick={() => act("remove", removeGmail)}
      >
        {pending === "remove" ? "Removing…" : "Remove"}
      </Button>
      {error && (
        <span role="alert" className="text-bad">
          {error}
        </span>
      )}
    </>
  )
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-[11px] font-semibold uppercase tracking-[.08em] text-faint">{label}</dt>
      <dd className="m-0 text-sm tabular-nums">{value}</dd>
    </div>
  )
}
