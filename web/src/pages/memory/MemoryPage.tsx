import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { RefreshCw, RotateCcw, Search, Sparkles } from "lucide-react"
import { useEffect, useState } from "react"

import { EmptyState, Page, Spinner, WarmthBar } from "@/components/shared"
import { Button } from "@/components/ui/button"
import {
  fetchMemoryStatus,
  MEMORY_STATUS_KEY,
  searchMemory,
  startMemoryBuild,
  stopMemoryBuild,
} from "@/lib/api/memory"
import { cn } from "@/lib/utils"
import type { MemoryChannel, MemoryPersonHit, MemoryScope, MemoryThreadHit } from "@/types/memory"

import { formatBytes, formatCount, formatLabel, formatRelativeDate } from "./format"
import { HighlightedSnippet } from "./HighlightedSnippet"
import { MemoryBuilding } from "./MemoryBuilding"
import { ChannelBadge, MemoryDrawers, type DrawerSelection } from "./MemoryDrawers"
import { MemoryFirstRun } from "./MemoryFirstRun"

const SUGGESTIONS = ["my investors", "my family", "my lps", "founders"] as const
const SCOPES: readonly { id: MemoryScope; label: string }[] = [
  { id: "all", label: "All" },
  { id: "people", label: "People" },
  { id: "threads", label: "Conversations" },
]
const CHANNELS: readonly { id: MemoryChannel; label: string }[] = [
  { id: "all", label: "All channels" },
  { id: "gmail", label: "Gmail" },
  { id: "whatsapp", label: "WhatsApp" },
  { id: "imessage", label: "iMessage" },
]

export function MemoryPage() {
  const queryClient = useQueryClient()
  const [inputValue, setInputValue] = useState("")
  const [debouncedQuery, setDebouncedQuery] = useState("")
  const [scope, setScope] = useState<MemoryScope>("all")
  const [channel, setChannel] = useState<MemoryChannel>("all")
  const [hideAutomated, setHideAutomated] = useState(true)
  const [selection, setSelection] = useState<DrawerSelection>(null)

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(inputValue.trim()), 120)
    return () => window.clearTimeout(timer)
  }, [inputValue])

  const statusQuery = useQuery({
    queryKey: MEMORY_STATUS_KEY,
    queryFn: ({ signal }) => fetchMemoryStatus(signal),
    refetchInterval: (query) => (query.state.data?.building ? 500 : false),
  })

  const buildMutation = useMutation({
    mutationFn: (mode: "incremental" | "rebuild") => startMemoryBuild(mode),
    onSuccess: (next) => {
      queryClient.setQueryData(MEMORY_STATUS_KEY, next)
    },
  })

  const stopMutation = useMutation({
    mutationFn: () => stopMemoryBuild(),
    onSuccess: (next) => {
      queryClient.setQueryData(MEMORY_STATUS_KEY, next)
    },
  })

  const status = statusQuery.data
  const built = status?.built ?? false
  const building = status?.building ?? false

  const searchQuery = useQuery({
    queryKey: [
      "memory",
      "search",
      debouncedQuery,
      scope,
      channel,
      hideAutomated,
      status?.stats?.built_at ?? "",
    ],
    queryFn: ({ signal }) =>
      searchMemory(
        {
          query: debouncedQuery,
          scope,
          channel,
          includeAutomated: !hideAutomated,
          limit: 25,
        },
        signal,
      ),
    enabled: built && !building,
    placeholderData: (prev) => prev,
  })

  const actions =
    built && !building ? (
      <div className="flex items-center gap-2">
        <Button
          type="button"
          variant="default"
          size="sm"
          disabled={buildMutation.isPending}
          onClick={() => buildMutation.mutate("incremental")}
        >
          <RefreshCw className="size-3.5" />
          Update Memory
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          disabled={buildMutation.isPending}
          onClick={() => buildMutation.mutate("rebuild")}
        >
          <RotateCcw className="size-3.5" />
          Rebuild
        </Button>
      </div>
    ) : null

  return (
    <>
      <Page title="Memory" actions={actions}>
        {statusQuery.isPending && !status ? (
          <div className="flex items-center justify-center py-16">
            <Spinner />
          </div>
        ) : statusQuery.error || !status ? (
          <EmptyState>
            <p className="m-0 text-sm text-bad">Could not load Memory status.</p>
          </EmptyState>
        ) : building ? (
          <MemoryBuilding
            progress={status.progress}
            stopping={stopMutation.isPending}
            onStop={() => stopMutation.mutate()}
          />
        ) : !built ? (
          <MemoryFirstRun
            sources={status.sources}
            error={status.error}
            starting={buildMutation.isPending}
            onBuild={() => buildMutation.mutate("incremental")}
          />
        ) : (
          <div className="flex flex-col gap-5">
            {status.stats && (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                <span>
                  <strong className="font-semibold text-foreground">
                    {formatCount(status.stats.entities)}
                  </strong>{" "}
                  people
                </span>
                <span>·</span>
                <span>
                  <strong className="font-semibold text-foreground">
                    {formatCount(status.stats.human_threads)}
                  </strong>{" "}
                  human conversations
                  {status.stats.automated_threads > 0
                    ? ` (${formatCount(status.stats.automated_threads)} automated filtered)`
                    : ""}
                </span>
                <span>·</span>
                <span>{formatBytes(status.stats.db_bytes)}</span>
                {status.stats.built_at && (
                  <>
                    <span>·</span>
                    <span>Updated {formatRelativeDate(status.stats.built_at)}</span>
                  </>
                )}
              </div>
            )}

            <div className="flex flex-col gap-3 rounded-lg border border-border bg-card p-4">
              <div className="relative flex items-center">
                <Search className="pointer-events-none absolute left-3 size-4 text-muted-foreground" />
                <input
                  type="search"
                  aria-label="Search Memory"
                  value={inputValue}
                  onChange={(event) => setInputValue(event.target.value)}
                  placeholder='Search people, topics, or conversations — e.g. "my investors", "series a biotech", "from:alice"'
                  className="h-10 w-full rounded-md border border-border bg-background pr-3 pl-9 text-sm text-foreground placeholder:text-muted-foreground focus:border-primary focus:outline-none"
                />
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-1.5">
                  {SCOPES.map((item) => (
                    <button
                      key={item.id}
                      type="button"
                      onClick={() => setScope(item.id)}
                      className={cn(
                        "cursor-pointer rounded-full border px-2.5 py-1 text-xs font-medium transition-colors",
                        scope === item.id
                          ? "border-primary bg-primary/10 text-primary"
                          : "border-border bg-transparent text-muted-foreground hover:bg-secondary hover:text-foreground",
                      )}
                    >
                      {item.label}
                    </button>
                  ))}

                  <select
                    aria-label="Filter by channel"
                    value={channel}
                    onChange={(event) => {
                      const val = event.target.value
                      if (val === "all" || val === "gmail" || val === "whatsapp" || val === "imessage") {
                        setChannel(val)
                      }
                    }}
                    className="h-7 rounded-full border border-border bg-background px-2.5 text-xs text-foreground"
                  >
                    {CHANNELS.map((ch) => (
                      <option key={ch.id} value={ch.id}>
                        {ch.label}
                      </option>
                    ))}
                  </select>

                  <label className="ml-1 inline-flex cursor-pointer items-center gap-1.5 text-xs text-muted-foreground">
                    <input
                      type="checkbox"
                      checked={hideAutomated}
                      onChange={(event) => setHideAutomated(event.target.checked)}
                    />
                    <span>Hide automated &amp; newsletters</span>
                  </label>
                </div>

                {searchQuery.data && (
                  <span className="font-mono text-[11px] text-muted-foreground">
                    {searchQuery.data.took_ms.toFixed(1)} ms
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                <span className="inline-flex items-center gap-1 text-[11px] text-muted-foreground">
                  <Sparkles className="size-3" />
                  Try:
                </span>
                {SUGGESTIONS.map((suggestion) => (
                  <button
                    key={suggestion}
                    type="button"
                    onClick={() => {
                      setInputValue(suggestion)
                      setDebouncedQuery(suggestion)
                    }}
                    className="cursor-pointer rounded-md border border-line bg-surface-1 px-2 py-0.5 text-[11px] text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
                  >
                    {suggestion}
                  </button>
                ))}
              </div>
            </div>

            {searchQuery.data && searchQuery.data.plan.layers.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                <span>Layer filter active:</span>
                {searchQuery.data.plan.layers.map((layer) => (
                  <span
                    key={layer}
                    className="rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-medium text-primary"
                  >
                    {formatLabel(layer)}
                  </span>
                ))}
              </div>
            )}

            {searchQuery.isPending ? (
              <div className="flex items-center justify-center py-10">
                <Spinner />
              </div>
            ) : searchQuery.error ? (
              <EmptyState>
                <p className="m-0 text-xs text-bad">Memory search failed.</p>
              </EmptyState>
            ) : searchQuery.data.people.length === 0 && searchQuery.data.threads.length === 0 ? (
              <EmptyState>
                <p className="m-0 text-sm font-medium text-foreground">No matches found</p>
                <p className="m-0 mt-1 text-xs text-muted-foreground">
                  Try broader keywords, switch channel, or uncheck &ldquo;Hide automated &amp;
                  newsletters&rdquo;.
                </p>
              </EmptyState>
            ) : (
              <div className="flex flex-col gap-6">
                {searchQuery.data.people.length > 0 && (
                  <section aria-labelledby="memory-people-heading" className="flex flex-col gap-2.5">
                    <h2 id="memory-people-heading" className="m-0 text-sm font-semibold text-foreground">
                      People ({searchQuery.data.people.length})
                    </h2>
                    <div className="flex flex-col gap-2">
                      {searchQuery.data.people.map((person) => (
                        <PersonResultCard
                          key={person.parent_id}
                          person={person}
                          onOpenPerson={(id) => setSelection({ kind: "person", id })}
                          onOpenThread={(id, backPersonId) =>
                            setSelection({ kind: "thread", id, backPersonId })
                          }
                        />
                      ))}
                    </div>
                  </section>
                )}

                {searchQuery.data.threads.length > 0 && (
                  <section aria-labelledby="memory-threads-heading" className="flex flex-col gap-2.5">
                    <h2 id="memory-threads-heading" className="m-0 text-sm font-semibold text-foreground">
                      Conversations ({searchQuery.data.threads.length})
                    </h2>
                    <div className="flex flex-col gap-2">
                      {searchQuery.data.threads.map((thread) => (
                        <ThreadResultCard
                          key={thread.thread_id}
                          thread={thread}
                          onOpenThread={(id) => setSelection({ kind: "thread", id })}
                        />
                      ))}
                    </div>
                  </section>
                )}
              </div>
            )}
          </div>
        )}
      </Page>

      <MemoryDrawers selection={selection} onSelect={setSelection} onClose={() => setSelection(null)} />
    </>
  )
}

function PersonResultCard({
  person,
  onOpenPerson,
  onOpenThread,
}: {
  person: MemoryPersonHit
  onOpenPerson: (parentId: string) => void
  onOpenThread: (threadId: string, backPersonId: string) => void
}) {
  const role = [person.title, person.company].filter(Boolean).join(" at ") || person.headline

  return (
    <div className="rounded-lg border border-border bg-card p-4 transition-colors hover:border-line-strong">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <button
          type="button"
          onClick={() => onOpenPerson(person.parent_id)}
          className="cursor-pointer border-0 bg-transparent p-0 text-left"
        >
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold text-foreground hover:underline">
              {person.display_name}
            </span>
            <WarmthBar value={person.warmth} />
          </div>
          {role && <div className="mt-0.5 text-xs text-muted-foreground">{role}</div>}
        </button>

        <div className="flex flex-wrap items-center gap-1.5">
          {person.relationship_kind && (
            <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-medium text-primary">
              {formatLabel(person.relationship_kind)}
            </span>
          )}
          {person.labels
            .filter((lbl) => lbl !== person.relationship_kind)
            .slice(0, 3)
            .map((lbl) => (
              <span
                key={lbl}
                className="rounded-full bg-secondary px-2 py-0.5 text-[11px] text-muted-foreground"
              >
                {formatLabel(lbl)}
              </span>
            ))}
        </div>
      </div>

      {person.snippet_html && (
        <p className="m-0 mt-2 text-xs leading-relaxed text-muted-foreground">
          <HighlightedSnippet html={person.snippet_html} />
        </p>
      )}

      {person.matching_threads.length > 0 && (
        <div className="mt-2.5 flex flex-col gap-1.5 border-t border-line pt-2.5">
          {person.matching_threads.slice(0, 2).map((ev) => (
            <button
              key={ev.thread_id}
              type="button"
              onClick={() => onOpenThread(ev.thread_id, person.parent_id)}
              className="flex cursor-pointer items-center justify-between gap-2 rounded border-0 bg-surface-1 px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-secondary"
            >
              <span className="flex min-w-0 items-center gap-1.5">
                <ChannelBadge channel={ev.channel} />
                <span className="truncate font-medium text-foreground">{ev.subject}</span>
              </span>
              <span className="shrink-0 text-[11px] text-muted-foreground">
                {formatRelativeDate(ev.last_at)}
              </span>
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

function ThreadResultCard({
  thread,
  onOpenThread,
}: {
  thread: MemoryThreadHit
  onOpenThread: (threadId: string) => void
}) {
  const names = thread.participants
    .slice(0, 3)
    .map((p) => p.name || p.address)
    .filter(Boolean)
    .join(", ")

  return (
    <button
      type="button"
      onClick={() => onOpenThread(thread.thread_id)}
      className="flex cursor-pointer flex-col gap-1.5 rounded-lg border border-border bg-card p-4 text-left transition-colors hover:border-line-strong hover:bg-secondary/30"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <ChannelBadge channel={thread.channel} />
          {thread.is_two_way && (
            <span className="rounded bg-ok-soft px-1.5 py-0.5 text-[10px] font-medium text-ok">Two-way</span>
          )}
          {thread.is_automated && (
            <span className="rounded bg-secondary px-1.5 py-0.5 text-[10px] text-muted-foreground">
              Automated
            </span>
          )}
          <span className="text-[11px] text-muted-foreground">
            {thread.message_count} {thread.message_count === 1 ? "msg" : "msgs"}
          </span>
        </div>
        <span className="text-[11px] text-muted-foreground">{formatRelativeDate(thread.last_at)}</span>
      </div>

      <div className="text-sm font-semibold text-foreground">{thread.subject}</div>
      {names && <div className="text-xs text-muted-foreground">{names}</div>}
      {thread.snippet_html && (
        <p className="m-0 line-clamp-2 text-xs leading-relaxed text-muted-foreground">
          <HighlightedSnippet html={thread.snippet_html} />
        </p>
      )}
    </button>
  )
}
