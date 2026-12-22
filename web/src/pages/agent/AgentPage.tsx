import { useQueryClient } from "@tanstack/react-query"
import { useEffect, useMemo, useRef, useState } from "react"

import { EmptyState, PowersetMark, ResizeHandle, Spinner } from "@/components/shared"
import { useStoredSize } from "@/hooks/useStoredSize"
import { recordActivity } from "@/lib/activity"
import { useFullAccessTip } from "@/lib/agent/fullAccessTip"
import { answer, send, setFullAccess, stop, useAgent } from "@/lib/agent/store"
import { chatRun } from "@/lib/agent/searchRun"
import { useCodexAccount } from "@/lib/agent/useCodexAccount"
import { useSearchScope } from "@/lib/agent/useSearchScope"
import { useThreads } from "@/lib/agent/useThreads"
import { isDesktop } from "@/lib/desktop"
import { useFeedbackScope, type FeedbackFocus } from "@/lib/feedbackContext"
import { readStored, writeStored } from "@/lib/storage"
import { useCatalog } from "@/pages/searches/hooks/useCatalog"
import { searchRunKey } from "@/pages/searches/hooks/useSearchRun"
import { RunColumn } from "@/pages/searches/RunColumn"

import { ApprovalCard } from "./ApprovalCard"
import { ArtifactPane } from "./ArtifactPane"
import { CodexGate } from "./CodexGate"
import { Composer } from "./Composer"
import { FullAccessTip } from "./FullAccessTip"
import { ModelPicker } from "./ModelPicker"
import { SearchScope } from "./SearchScope"
import { Transcript } from "./Transcript"

// Within this distance of the bottom, new output keeps the transcript pinned to the end.
const STICK_PX = 120
// The results' share of the room beside the chat, as last dragged: 3/5 until then. The results keep
// 380px and the chat 320px however far the divider goes.
const SPLIT_KEY = "agent.results-share"
const DEFAULT_SHARE = 0.6
const MIN_RESULTS_PX = 380
const MIN_CHAT_PX = 320
// The unsent message, kept for the tab so leaving the chat page (Accounts, People) doesn't lose it.
const DRAFT_KEY = "agent-draft"

function Welcome() {
  return (
    <div className="rise-in flex flex-col items-center gap-7 pt-[14vh] text-center max-[680px]:pt-[6vh]">
      <PowersetMark className="size-12" />
      <div className="flex flex-col gap-1.5">
        <h1 className="m-0 text-[20px] font-semibold tracking-[-.01em]">Who are you looking for?</h1>
        <p className="m-0 text-muted-foreground">
          Ask about people, companies and intros across your network.
        </p>
      </div>
    </div>
  )
}

function ChatHeader({ runTitle }: { runTitle: string | null }) {
  const agent = useAgent()
  const threads = useThreads()
  const title = runTitle ?? threads.data?.find(({ id }) => id === agent.threadId)?.title ?? "New chat"
  return (
    <header className="flex h-12 items-center px-4">
      <h2 className="m-0 min-w-0 flex-1 truncate text-[13px] font-semibold text-muted-foreground">{title}</h2>
    </header>
  )
}

function Conversation({
  runTitle,
  onOpenArtifact,
  activeArtifactPath,
}: {
  runTitle: string | null
  onOpenArtifact: (path: string) => void
  activeArtifactPath: string | null
}) {
  const agent = useAgent()
  const scroller = useRef<HTMLDivElement>(null)
  const pinned = useRef(true)
  const waiting = agent.running && agent.approvals.length === 0 && agent.entries.at(-1)?.kind !== "agent"
  const tip = useFullAccessTip()
  const [draft, updateDraft] = useState(
    () => readStored("session", DRAFT_KEY, (value) => (typeof value === "string" ? value : null)) ?? "",
  )
  const setDraft = (text: string) => {
    updateDraft(text)
    writeStored("session", DRAFT_KEY, text)
  }
  // Full access on retires the tip for good; the switch and the tip's button both go through here.
  const fullAccess = (on: boolean) => {
    if (on) tip.dismiss()
    void setFullAccess(on)
  }

  useEffect(() => {
    const element = scroller.current
    if (element && pinned.current) element.scrollTop = element.scrollHeight
  }, [agent.entries, agent.approvals, waiting])

  return (
    <section className="grid min-h-0 min-w-0 grid-cols-[minmax(0,1fr)] grid-rows-[auto_minmax(0,1fr)_auto]">
      <ChatHeader runTitle={runTitle} />
      <div
        ref={scroller}
        className="overflow-y-auto"
        onScroll={(event) => {
          const element = event.currentTarget
          pinned.current = element.scrollHeight - element.scrollTop - element.clientHeight < STICK_PX
        }}
      >
        <div
          className="mx-auto flex max-w-[680px] flex-col gap-7 px-5 pb-10 pt-2 max-[680px]:px-3"
          aria-live="polite"
        >
          {agent.loading ? (
            <EmptyState>Loading chat…</EmptyState>
          ) : agent.entries.length === 0 ? (
            <Welcome />
          ) : (
            <Transcript
              entries={agent.entries}
              running={agent.running}
              onOpenArtifact={onOpenArtifact}
              activeArtifactPath={activeArtifactPath}
            />
          )}
          {tip.shown && agent.approvals.length > 0 && !agent.fullAccess && (
            <FullAccessTip onEnable={() => fullAccess(true)} onDismiss={tip.dismiss} />
          )}
          {agent.approvals.map((approval) => (
            <ApprovalCard
              key={String(approval.requestId)}
              approval={approval}
              onAnswer={(choice) => void answer(approval, choice)}
            />
          ))}
          {waiting && (
            <p className="m-0 flex items-center gap-2 text-xs text-muted-foreground">
              <Spinner />
              Working
            </p>
          )}
        </div>
      </div>
      <Composer
        running={agent.running}
        fullAccess={agent.fullAccess}
        onSend={(text) => {
          recordActivity("search", text.slice(0, 160), {
            surface: "chat",
            thread_id: agent.threadId ?? undefined,
            scope: agent.scope ? ("set_id" in agent.scope ? agent.scope.set_id : "local") : undefined,
          })
          void send(text)
        }}
        onStop={() => void stop()}
        onFullAccess={fullAccess}
        draft={draft}
        onDraftChange={setDraft}
        footer={
          <>
            <SearchScope />
            <ModelPicker />
          </>
        }
      />
    </section>
  )
}

/** Chats with Codex, signed in with ChatGPT, searching with Powerpacks. Desktop app only. */
export function AgentPage() {
  if (!isDesktop()) {
    return <EmptyState>Chat runs in the Powerpacks desktop app.</EmptyState>
  }
  return <SignedInAgent />
}

function SignedInAgent() {
  const codex = useCodexAccount()
  useSearchScope()
  if (!codex.status?.installed || !codex.status.account) {
    return (
      <main className="overflow-y-auto px-5">
        <CodexGate codex={codex} />
      </main>
    )
  }
  return <Workspace />
}

function lastEntryText(
  entries: ReturnType<typeof useAgent>["entries"],
  kind: "user" | "error",
): string | null {
  for (let index = entries.length - 1; index >= 0; index -= 1) {
    const entry = entries[index]
    if (entry?.kind === kind) return entry.text.trim().slice(0, 300)
  }
  return null
}

/** The open chat, and the search it ran beside it (a quick search is one pond); the side nav lists
 *  the chats. */
function Workspace() {
  const agent = useAgent()
  const threads = useThreads()
  const catalog = useCatalog(agent.running)
  const client = useQueryClient()
  const listed = useMemo(() => new Set(catalog.data?.map(({ run_id }) => run_id)), [catalog.data])
  const runId = chatRun(agent.entries, listed) ?? agent.searchRun
  const card = catalog.data?.find((item) => item.run_id === runId)
  const runTitle = card?.title ?? null
  const threadTitle = runTitle ?? threads.data?.find(({ id }) => id === agent.threadId)?.title ?? "New chat"
  const runRunning = card?.status === "running"
  // The run last seen running; only that same run leaving "running" is re-read.
  const lastRunning = useRef(runRunning ? runId : null)

  // A search saves when its turn ends; look for it then.
  useEffect(() => {
    if (!agent.running) void client.invalidateQueries({ queryKey: ["searches", "catalog"] })
  }, [agent.running, client])

  // A running search shows its screened people; when it stops running, read its ranked ones.
  useEffect(() => {
    if (runId && lastRunning.current === runId && !runRunning)
      void client.invalidateQueries({ queryKey: searchRunKey(runId) })
    lastRunning.current = runRunning ? runId : null
  }, [client, runId, runRunning])

  // A search run in this chat is this chat's: the side nav lists the two as one.
  useEffect(() => {
    if (runId && agent.threadId && listed.has(runId))
      writeStored("local", `search-thread:${runId}`, agent.threadId)
  }, [runId, agent.threadId, listed])

  // Results or an opened artifact share the pane beside the chat, splitting the room 2:3 until the
  // divider is dragged; the right pane keeps 380px at the narrowest window (960px).
  const [artifactState, setArtifactState] = useState<{
    threadId: string | null
    runId: string | null
    path: string
  } | null>(null)
  const openArtifact =
    artifactState?.threadId === agent.threadId && artifactState.runId === runId ? artifactState.path : null
  const setOpenArtifact = (path: string | null) => {
    if (path)
      recordActivity("link_open", path, { surface: "chat_artifact", thread_id: agent.threadId ?? undefined })
    setArtifactState(path ? { threadId: agent.threadId, runId, path } : null)
  }

  const chatScope = agent.scope ? ("set_id" in agent.scope ? agent.scope.set_id : "local") : null
  const lastUserPrompt = lastEntryText(agent.entries, "user")
  const lastChatError = lastEntryText(agent.entries, "error")
  const chatFocus = useMemo<FeedbackFocus>(
    () => ({
      kind: "chat",
      label: threadTitle,
      detail: openArtifact ? `Artifact: ${openArtifact}` : undefined,
      chat: {
        thread_id: agent.threadId,
        title: threadTitle,
        run_id: runId,
        artifact_path: openArtifact,
        scope: chatScope,
        model: agent.model,
        effort: agent.effort,
        full_access: agent.fullAccess,
        running: agent.running,
        last_user_prompt: lastUserPrompt,
        last_error: lastChatError,
      },
    }),
    [
      threadTitle,
      openArtifact,
      agent.threadId,
      runId,
      chatScope,
      agent.model,
      agent.effort,
      agent.fullAccess,
      agent.running,
      lastUserPrompt,
      lastChatError,
    ],
  )
  useFeedbackScope("chat", chatFocus)

  const hasSearch = runId !== null && listed.has(runId)
  const showing = openArtifact !== null || hasSearch
  const [share, setShare] = useStoredSize(SPLIT_KEY, DEFAULT_SHARE)
  const room = useRef<HTMLElement>(null)
  const bounded = (next: number) => {
    const width = room.current?.clientWidth ?? 0
    if (width <= MIN_RESULTS_PX + MIN_CHAT_PX) return DEFAULT_SHARE
    return Math.min(1 - MIN_CHAT_PX / width, Math.max(MIN_RESULTS_PX / width, next))
  }
  return (
    <main
      ref={room}
      className="grid min-h-0"
      style={{
        gridTemplateColumns: showing
          ? `minmax(${MIN_CHAT_PX}px, ${1 - share}fr) minmax(${MIN_RESULTS_PX}px, ${share}fr)`
          : "minmax(0, 1fr)",
      }}
    >
      <Conversation runTitle={runTitle} onOpenArtifact={setOpenArtifact} activeArtifactPath={openArtifact} />
      {showing && (
        <div
          className="searches-main relative min-h-0 min-w-0 overflow-hidden border-l border-line"
          aria-label={openArtifact ? "Artifact preview" : "Search results"}
        >
          <ResizeHandle
            label={openArtifact ? "Resize artifact preview" : "Resize search results"}
            edge="left"
            onDrag={(clientX) => {
              const box = room.current?.getBoundingClientRect()
              if (box) setShare(bounded((box.right - clientX) / box.width))
            }}
            onStep={(direction) => setShare(bounded(share + direction * 0.03))}
            onReset={() => setShare(DEFAULT_SHARE)}
          />
          {openArtifact ? (
            <ArtifactPane
              key={openArtifact}
              path={openArtifact}
              onClose={() => setOpenArtifact(null)}
              onOpenArtifact={setOpenArtifact}
              onBackToSearch={hasSearch ? () => setOpenArtifact(null) : undefined}
            />
          ) : runId ? (
            <RunColumn runId={runId} />
          ) : null}
        </div>
      )}
    </main>
  )
}
