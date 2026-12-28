import { act, cleanup, renderHook, waitFor } from "@testing-library/react"
import { afterEach, describe, expect, it, vi } from "vitest"

import type { AgentEvent, Approval, Entry } from "@/types/agent"
import { EMPTY_AGENT, newChat, openChat, reduce, runCommand, send, setFullAccess, useAgent } from "./store"
import { useRunningThreads, type AgentState } from "./store"

const codex = vi.hoisted(() => {
  let onEvent: ((e: AgentEvent) => void) | null = null
  let onReq: ((a: Approval) => void) | null = null
  let onExit: (() => void) | null = null
  const ok = vi.fn<() => Promise<void>>().mockResolvedValue(undefined)
  const api = {
    answerApproval: ok,
    fetchDefaults: vi.fn().mockResolvedValue({ model: null, effort: null }),
    fetchModels: vi.fn().mockResolvedValue([]),
    interruptTurn: ok,
    onAgentEvent: vi.fn((h: (e: AgentEvent) => void) => ((onEvent = h), () => (onEvent = null))),
    onApproval: vi.fn((h: (a: Approval) => void) => ((onReq = h), () => (onReq = null))),
    onCodexExit: vi.fn((h: () => void) => ((onExit = h), () => (onExit = null))),
    openThread: vi.fn().mockResolvedValue({ entries: [], scope: null }),
    runShellCommand: ok,
    startThread: vi.fn<() => Promise<string>>().mockResolvedValue("t1"),
    startTurn: vi.fn<(id: string, text: string) => Promise<void>>().mockResolvedValue(undefined),
  }
  const emitEvent = (e: AgentEvent) => onEvent?.(e)
  const emitApproval = (a: Approval) => onReq?.(a)
  const emitExit = () => onExit?.()
  return { api, emitEvent, emitApproval, emitExit }
})
vi.mock("@/lib/api/codex", () => codex.api)

function deferred<T>() {
  let resolve: (v: T) => void = () => undefined
  let reject: (e: unknown) => void = () => undefined
  return { promise: new Promise<T>((res, rej) => ((resolve = res), (reject = rej))), resolve, reject }
}
const settle = async (fn: () => void, p: Promise<void>) => {
  fn()
  await p
}

const RUNNING: AgentState = { ...EMPTY_AGENT, threadId: "t1", running: true, turnId: "u1" }

describe("reduce", () => {
  it("shows a failed turn's error once, though Codex reports it twice", () => {
    const message = "The 'gpt-6.2-astra' model is not supported"
    const errored = reduce(RUNNING, { type: "error", threadId: "t1", message, willRetry: false })
    const ended = reduce(errored, { type: "turnCompleted", threadId: "t1", error: message })
    expect(ended.entries.map((entry) => entry.kind)).toEqual(["error"])
    expect(ended.running).toBe(false)
  })

  it("streams a message into its entry", () => {
    const started = reduce(RUNNING, {
      type: "item",
      threadId: "t1",
      entry: { kind: "agent", id: "i1", text: "" },
    })
    const streamed = reduce(started, {
      type: "delta",
      threadId: "t1",
      itemId: "i1",
      field: "text",
      delta: "Found 3",
    })
    expect(streamed.entries).toEqual([{ kind: "agent", id: "i1", text: "Found 3" }])
  })

  it("replaces an item when it completes", () => {
    const command = {
      kind: "command",
      id: "c1",
      command: "ls",
      exitCode: null,
      output: "",
      durationMs: null,
    } as const
    const started = reduce(RUNNING, {
      type: "item",
      threadId: "t1",
      entry: { ...command, status: "running" },
    })
    const done = reduce(started, {
      type: "item",
      threadId: "t1",
      entry: { ...command, status: "done", output: "a\n" },
    })
    expect(done.entries).toEqual([{ ...command, status: "done", output: "a\n" }])
  })

  it("ignores another thread's events", () => {
    const other = reduce(RUNNING, {
      type: "item",
      threadId: "t2",
      entry: { kind: "agent", id: "x", text: "no" },
    })
    expect(other).toBe(RUNNING)
  })

  it("ends the turn and shows its error", () => {
    const ended = reduce(RUNNING, { type: "turnCompleted", threadId: "t1", error: "Usage limit reached" })
    expect(ended.running).toBe(false)
    expect(ended.entries.at(-1)).toMatchObject({ kind: "error", text: "Usage limit reached" })
  })

  it("waits out a retried error", () => {
    expect(reduce(RUNNING, { type: "error", threadId: "t1", message: "reconnecting", willRetry: true })).toBe(
      RUNNING,
    )
  })

  it("ignores thread events on a blank draft", () => {
    const item: AgentEvent = { type: "item", threadId: "t1", entry: { kind: "agent", id: "a", text: "x" } }
    expect(reduce(EMPTY_AGENT, item)).toBe(EMPTY_AGENT)
    expect(reduce(EMPTY_AGENT, { type: "turnStarted", threadId: "t1", turnId: "u1" })).toBe(EMPTY_AGENT)
  })
})

const BLANK = { threadId: null, running: false, entries: [], approvals: [] }
const CMD_OUT = '\n{"primitive":"search_network_pipeline","summary":{"rows":3}}\n'
const SEARCH_CMD: Entry = {
  kind: "command",
  id: "c1",
  command: "python search_network_pipeline.py execute",
  status: "done",
  exitCode: 0,
  output: CMD_OUT,
  durationMs: 120,
}
const mount = () => renderHook(() => ({ agent: useAgent(), running: useRunningThreads() }))

describe("store", () => {
  afterEach(async () => {
    cleanup()
    codex.emitExit()
    newChat()
    await setFullAccess(false)
    localStorage.clear()
    vi.clearAllMocks()
  })

  it("isolates New chat from streaming events, approvals, and direct follow-ups, and restores on openChat", async () => {
    const { result } = mount()
    await act(() => send("Prepare"))
    await act(async () => {
      await runCommand(SEARCH_CMD.command)
    })
    codex.api.startTurn.mockClear()
    act(() => {
      codex.emitEvent({ type: "turnStarted", threadId: "t1", turnId: "u1" })
      newChat()
      codex.emitEvent({ type: "item", threadId: "t1", entry: { kind: "agent", id: "a1", text: "Hi" } })
      codex.emitEvent({ type: "delta", threadId: "t1", itemId: "a1", field: "text", delta: "!" })
      codex.emitApproval({ kind: "command", requestId: 7, threadId: "t1", command: "ls", reason: null })
    })
    expect(result.current.agent).toMatchObject(BLANK)
    expect(result.current.running.has("t1")).toBe(true)

    await act(() => openChat("t1"))
    expect(codex.api.openThread).not.toHaveBeenCalled()
    expect(result.current.agent).toMatchObject({ threadId: "t1", running: true, turnId: "u1" })
    expect(result.current.agent.entries.at(-1)).toEqual({ kind: "agent", id: "a1", text: "Hi!" })
    expect(result.current.agent.approvals).toHaveLength(1)

    act(() => {
      newChat()
      codex.emitEvent({ type: "item", threadId: "t1", entry: SEARCH_CMD })
      codex.emitEvent({ type: "turnCompleted", threadId: "t1", error: null })
    })
    await waitFor(() => expect(codex.api.startTurn).toHaveBeenCalledTimes(1))
    expect(codex.api.startTurn.mock.calls[0]?.[0]).toBe("t1")
    expect(codex.api.startTurn.mock.calls[0]?.[1]).toMatch(/^Run Search finished:/)
    expect(result.current.agent).toMatchObject(BLANK)
    act(() => codex.emitEvent({ type: "turnCompleted", threadId: "t1", error: null }))
    expect(result.current.running.size).toBe(0)
  })

  it("keeps New chat clean when an in-flight send() resolves or rejects after switching away", async () => {
    const { result } = mount()
    const sendNow = (msg: string) => {
      let p: Promise<void> = Promise.resolve()
      act(() => {
        p = send(msg)
      })
      return p
    }
    const late = deferred<string>()
    codex.api.startThread.mockReturnValueOnce(late.promise)
    const p1 = sendNow("First")
    act(() => newChat())
    await act(() => settle(() => late.resolve("t-late"), p1))
    expect(result.current.agent).toMatchObject(BLANK)
    expect(result.current.running.has("t-late")).toBe(true)

    const failStart = deferred<string>()
    codex.api.startThread.mockReturnValueOnce(failStart.promise)
    const p2 = sendNow("Fail start")
    act(() => newChat())
    await act(() => settle(() => failStart.reject(new Error("offline")), p2))
    expect(result.current.agent).toMatchObject(BLANK)

    const failTurn = deferred<undefined>()
    codex.api.startTurn.mockReturnValueOnce(failTurn.promise)
    const p3 = sendNow("Fail turn")
    await waitFor(() => expect(codex.api.startTurn).toHaveBeenCalledTimes(2))
    act(() => newChat())
    await act(() => settle(() => failTurn.reject(new Error("turn failed")), p3))
    expect(result.current.agent).toMatchObject(BLANK)
    await act(() => openChat("t1"))
    expect(result.current.agent.entries.at(-1)).toMatchObject({ kind: "error", text: "turn failed" })
  })

  it("preserves approval ownership across two running threads, declines unowned untagged requests, and keeps setFullAccess behavior", async () => {
    const { result } = mount()
    await act(() => send("One"))
    act(() => newChat())

    const soloUntagged: Approval = {
      kind: "command",
      requestId: 9,
      threadId: null,
      command: "pwd",
      reason: null,
    }
    act(() => codex.emitApproval(soloUntagged))
    expect(result.current.agent.approvals).toEqual([])
    expect(codex.api.answerApproval).not.toHaveBeenCalled()

    codex.api.startThread.mockResolvedValueOnce("t2")
    await act(() => send("Two"))
    expect([...result.current.running]).toEqual(["t1", "t2"])

    const t1Tagged: Approval = {
      kind: "tool",
      requestId: 10,
      threadId: "t1",
      reason: "Draft?",
      details: [],
      confirm: {},
    }
    const ambigActive: Approval = {
      kind: "command",
      requestId: 11,
      threadId: null,
      command: "ls",
      reason: null,
    }
    const ambigDraft: Approval = {
      kind: "command",
      requestId: 12,
      threadId: null,
      command: "id",
      reason: null,
    }
    act(() => {
      codex.emitApproval(t1Tagged)
      codex.emitApproval(ambigActive)
    })
    expect(result.current.agent.threadId).toBe("t2")
    expect(result.current.agent.approvals).toEqual([])
    expect(codex.api.answerApproval).toHaveBeenCalledWith(ambigActive, "decline")

    act(() => {
      newChat()
      codex.emitApproval(ambigDraft)
    })
    expect(result.current.agent).toMatchObject(BLANK)
    expect(codex.api.answerApproval).toHaveBeenCalledWith(ambigDraft, "decline")

    await act(() => openChat("t1"))
    expect(result.current.agent.approvals).toEqual([soloUntagged, t1Tagged])
    await act(() => setFullAccess(true))
    expect(codex.api.answerApproval).toHaveBeenCalledWith(soloUntagged, "session")
    expect(codex.api.answerApproval).toHaveBeenCalledWith(t1Tagged, "session")
    expect(result.current.agent.approvals).toEqual([])
  })
})
