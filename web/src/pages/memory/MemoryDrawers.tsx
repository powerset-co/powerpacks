import { useEffect } from "react"
import { useQuery } from "@tanstack/react-query"
import { ArrowLeft, ExternalLink, Mail, MessageCircle, MessageSquare, Phone, User } from "lucide-react"

import { Drawer, DrawerClose, Spinner, WarmthBar } from "@/components/shared"
import { Button } from "@/components/ui/button"
import { fetchMemoryPerson, fetchMemoryThread } from "@/lib/api/memory"

import { channelLabel, formatDateTime, formatLabel, formatRelativeDate } from "./format"

export type DrawerSelection =
  { kind: "person"; id: string } | { kind: "thread"; id: string; backPersonId?: string } | null

interface MemoryDrawersProps {
  selection: DrawerSelection
  onSelect: (next: DrawerSelection) => void
  onClose: () => void
}

export function MemoryDrawers({ selection, onSelect, onClose }: MemoryDrawersProps) {
  const open = selection !== null
  const contentKey = selection ? `${selection.kind}:${selection.id}` : null

  useEffect(() => {
    if (!open) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose()
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [open, onClose])

  return (
    <Drawer
      open={open}
      label={selection?.kind === "thread" ? "Conversation details" : "Person memory details"}
      contentKey={contentKey}
      leaving={false}
      onTransitionEnd={() => undefined}
    >
      {selection?.kind === "person" ? (
        <PersonDrawerBody
          parentId={selection.id}
          onClose={onClose}
          onOpenThread={(threadId) => onSelect({ kind: "thread", id: threadId, backPersonId: selection.id })}
        />
      ) : selection?.kind === "thread" ? (
        <ThreadDrawerBody
          threadId={selection.id}
          backPersonId={selection.backPersonId}
          onClose={onClose}
          onOpenPerson={(parentId) => onSelect({ kind: "person", id: parentId })}
        />
      ) : null}
    </Drawer>
  )
}

function PersonDrawerBody({
  parentId,
  onClose,
  onOpenThread,
}: {
  parentId: string
  onClose: () => void
  onOpenThread: (threadId: string) => void
}) {
  const query = useQuery({
    queryKey: ["memory", "person", parentId],
    queryFn: ({ signal }) => fetchMemoryPerson(parentId, signal),
  })

  if (query.isPending) {
    return (
      <div className="flex items-center justify-center p-8">
        <Spinner />
      </div>
    )
  }

  if (query.error) {
    return (
      <div className="flex flex-col gap-3 p-5">
        <div className="flex items-center justify-between">
          <h2 className="m-0 text-base font-semibold">Person Memory</h2>
          <DrawerClose onClose={onClose} />
        </div>
        <p className="text-xs text-bad">Could not load this person from Memory.</p>
      </div>
    )
  }

  const person = query.data
  const subtitle = [person.title, person.company].filter(Boolean).join(" at ") || person.headline

  return (
    <div className="flex min-w-0 max-w-full flex-col gap-5 overflow-hidden">
      <div className="drawer-top flex min-w-0 items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex min-w-0 items-center gap-2">
            <h2 className="m-0 truncate text-lg font-semibold text-foreground">{person.display_name}</h2>
            <WarmthBar value={person.warmth} />
          </div>
          {subtitle && <p className="m-0 mt-0.5 break-words text-xs text-muted-foreground">{subtitle}</p>}
          {person.location && (
            <p className="m-0 mt-0.5 break-words text-[11px] text-muted-foreground">{person.location}</p>
          )}
        </div>
        <DrawerClose onClose={onClose} />
      </div>

      {(person.labels.length > 0 || person.tags.length > 0 || person.relationship_kind) && (
        <div className="flex flex-wrap gap-1.5">
          {person.relationship_kind && (
            <span className="rounded-full bg-primary/10 px-2.5 py-0.5 text-[11px] font-medium text-primary">
              {formatLabel(person.relationship_kind)}
            </span>
          )}
          {person.labels
            .filter((lbl) => lbl !== person.relationship_kind)
            .slice(0, 8)
            .map((lbl) => (
              <span
                key={lbl}
                className="rounded-full bg-secondary px-2 py-0.5 text-[11px] font-medium text-foreground"
              >
                {formatLabel(lbl)}
              </span>
            ))}
          {person.tags.map((tag) => (
            <span
              key={tag}
              className="rounded-full border border-border px-2 py-0.5 text-[11px] text-muted-foreground"
            >
              #{tag}
            </span>
          ))}
        </div>
      )}

      {person.summary && (
        <section className="min-w-0 rounded-md border border-line bg-surface-1 p-3.5">
          <h3 className="m-0 mb-1 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
            Summary
          </h3>
          <p className="m-0 break-words text-xs leading-relaxed text-foreground">{person.summary}</p>
        </section>
      )}

      {(person.aliases.length > 0 ||
        person.emails.length > 0 ||
        person.phones.length > 0 ||
        person.linkedin_url) && (
        <section className="flex flex-col gap-1.5 text-xs">
          <h3 className="m-0 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
            Identifiers
          </h3>
          {person.aliases.length > 0 && (
            <div className="flex items-start gap-2 text-muted-foreground">
              <User className="mt-0.5 size-3.5 shrink-0" />
              <span>Also known as: {person.aliases.join(", ")}</span>
            </div>
          )}
          {person.emails.length > 0 && (
            <div className="flex items-start gap-2 text-muted-foreground">
              <Mail className="mt-0.5 size-3.5 shrink-0" />
              <span className="break-all">{person.emails.join(", ")}</span>
            </div>
          )}
          {person.phones.length > 0 && (
            <div className="flex items-start gap-2 text-muted-foreground">
              <Phone className="mt-0.5 size-3.5 shrink-0" />
              <span>{person.phones.join(", ")}</span>
            </div>
          )}
          {person.linkedin_url && !person.linkedin_url.startsWith("synthetic:") && (
            <a
              href={person.linkedin_url}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1 text-xs font-medium text-info hover:underline"
            >
              LinkedIn profile
              <ExternalLink className="size-3" />
            </a>
          )}
        </section>
      )}

      {person.facts.length > 0 && (
        <section className="flex flex-col gap-2">
          <h3 className="m-0 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
            Dossier Facts ({person.facts.length})
          </h3>
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {person.facts.slice(0, 25).map((fact, idx) => (
              <li
                key={`${fact.kind}-${idx}`}
                className="rounded-md border border-line bg-card px-3 py-2 text-xs text-foreground"
              >
                <span className="mr-2 rounded bg-secondary px-1.5 py-0.5 text-[10px] font-medium uppercase text-muted-foreground">
                  {fact.kind}
                </span>
                {fact.event_date && (
                  <span className="mr-1.5 font-mono text-[11px] text-muted-foreground">
                    {fact.event_date}
                  </span>
                )}
                <span className="break-words">{fact.text}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="flex flex-col gap-2">
        <h3 className="m-0 text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
          Conversations ({person.threads.length})
        </h3>
        {person.threads.length === 0 ? (
          <p className="m-0 text-xs text-muted-foreground">No human conversations linked yet.</p>
        ) : (
          <div className="flex flex-col gap-2">
            {person.threads.map((thread) => (
              <button
                key={thread.thread_id}
                type="button"
                onClick={() => onOpenThread(thread.thread_id)}
                className="flex cursor-pointer flex-col gap-1 rounded-md border border-border bg-card p-3 text-left transition-colors hover:bg-secondary/60"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-1.5">
                    <ChannelBadge channel={thread.channel} />
                    {thread.is_two_way && (
                      <span className="rounded bg-ok-soft px-1.5 py-0.5 text-[10px] font-medium text-ok">
                        Two-way
                      </span>
                    )}
                  </div>
                  <span className="text-[11px] text-muted-foreground">
                    {formatRelativeDate(thread.last_at)}
                  </span>
                </div>
                <div className="truncate text-xs font-semibold text-foreground">{thread.subject}</div>
                {thread.snippet && (
                  <p className="m-0 line-clamp-2 text-[11px] leading-relaxed text-muted-foreground">
                    {thread.snippet}
                  </p>
                )}
              </button>
            ))}
          </div>
        )}
      </section>
    </div>
  )
}

function ThreadDrawerBody({
  threadId,
  backPersonId,
  onClose,
  onOpenPerson,
}: {
  threadId: string
  backPersonId?: string
  onClose: () => void
  onOpenPerson: (parentId: string) => void
}) {
  const query = useQuery({
    queryKey: ["memory", "thread", threadId],
    queryFn: ({ signal }) => fetchMemoryThread(threadId, signal),
  })

  if (query.isPending) {
    return (
      <div className="flex items-center justify-center p-8">
        <Spinner />
      </div>
    )
  }

  if (query.error) {
    return (
      <div className="flex flex-col gap-3 p-5">
        <div className="flex items-center justify-between">
          <h2 className="m-0 text-base font-semibold">Conversation</h2>
          <DrawerClose onClose={onClose} />
        </div>
        <p className="text-xs text-bad">Could not load this conversation.</p>
      </div>
    )
  }

  const thread = query.data

  return (
    <div className="flex min-w-0 max-w-full flex-col gap-4 overflow-hidden">
      <div className="drawer-top flex min-w-0 items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          {backPersonId && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="mb-1.5 -ml-2"
              onClick={() => onOpenPerson(backPersonId)}
            >
              <ArrowLeft className="size-3.5" />
              Back to person
            </Button>
          )}
          <div className="mb-1 flex flex-wrap items-center gap-1.5">
            <ChannelBadge channel={thread.channel} />
            {thread.is_two_way && (
              <span className="rounded bg-ok-soft px-1.5 py-0.5 text-[10px] font-medium text-ok">
                Two-way
              </span>
            )}
            <span className="text-[11px] text-muted-foreground">
              {thread.message_count} {thread.message_count === 1 ? "message" : "messages"}
            </span>
          </div>
          <h2 className="m-0 break-words text-base font-semibold leading-snug text-foreground">
            {thread.subject}
          </h2>
        </div>
        <DrawerClose onClose={onClose} />
      </div>

      {thread.gmail_url && (
        <div>
          <a
            href={thread.gmail_url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 rounded-md border border-border bg-surface-2 px-2.5 py-1 text-xs font-medium text-foreground no-underline hover:bg-secondary"
          >
            Open in Gmail
            <ExternalLink className="size-3.5" />
          </a>
        </div>
      )}

      {thread.linked_people.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {thread.linked_people.map((p) => (
            <button
              key={p.parent_id}
              type="button"
              onClick={() => onOpenPerson(p.parent_id)}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-border bg-card px-2.5 py-1 text-xs font-medium text-foreground transition-colors hover:bg-secondary"
            >
              <span>{p.display_name}</span>
              <WarmthBar value={p.warmth} />
            </button>
          ))}
        </div>
      )}

      {thread.verbatim_unavailable && (
        <div className="rounded-md border border-line bg-surface-1 px-3 py-2 text-xs text-muted-foreground">
          {thread.verbatim_unavailable}
        </div>
      )}

      {thread.messages.length > 0 ? (
        <div className="flex flex-col gap-3">
          {thread.truncated && (
            <div className="text-[11px] text-muted-foreground">
              Showing the latest {thread.messages.length} of {thread.message_count} messages.
            </div>
          )}
          {thread.messages.map((msg) => (
            <article
              key={msg.id}
              className={
                msg.is_from_me
                  ? "rounded-md border border-primary/25 bg-primary/5 p-3.5"
                  : "rounded-md border border-border bg-card p-3.5"
              }
            >
              <div className="mb-1.5 flex items-center justify-between gap-2 text-xs">
                <span className="font-semibold text-foreground">{msg.sender}</span>
                <span className="text-[11px] text-muted-foreground">{formatDateTime(msg.sent_at)}</span>
              </div>
              <div className="whitespace-pre-wrap break-words text-xs leading-relaxed text-foreground">
                {msg.body || "(empty message)"}
              </div>
            </article>
          ))}
        </div>
      ) : (
        <article className="rounded-md border border-border bg-card p-4">
          <div className="whitespace-pre-wrap break-words text-xs leading-relaxed text-foreground">
            {thread.body_excerpt || thread.snippet || "No preview text available."}
          </div>
        </article>
      )}
    </div>
  )
}

export function ChannelBadge({ channel }: { channel: string }) {
  const Icon = channel === "gmail" ? Mail : channel === "whatsapp" ? MessageCircle : MessageSquare
  return (
    <span className="inline-flex items-center gap-1 rounded bg-secondary px-1.5 py-0.5 text-[10px] font-medium text-foreground">
      <Icon className="size-3" />
      {channelLabel(channel)}
    </span>
  )
}
