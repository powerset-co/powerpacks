import { Brain, Square } from "lucide-react"

import { ProgressBar } from "@/components/shared"
import { Button } from "@/components/ui/button"
import type { MemoryProgress } from "@/types/memory"

import { formatCount } from "./format"

interface MemoryBuildingProps {
  progress: MemoryProgress | null
  stopping: boolean
  onStop: () => void
}

const STAGE_LABELS: Record<string, string> = {
  starting: "Preparing database",
  people: "Indexing people & dossiers",
  gmail: "Indexing Gmail conversations",
  whatsapp: "Indexing WhatsApp chats",
  imessage: "Indexing iMessage chats",
  finalizing: "Updating interaction stats",
}

export function MemoryBuilding({ progress, stopping, onStop }: MemoryBuildingProps) {
  const stage = progress?.stage ?? "starting"
  const stageTitle = STAGE_LABELS[stage] ?? "Building Memory"
  const percent = progress?.percent ?? 0
  const done = progress?.done ?? 0
  const total = progress?.total ?? 0
  const elapsed = progress?.elapsed_seconds ?? 0
  const message = progress?.message ?? "Starting Memory build…"

  return (
    <section aria-live="polite" className="flex flex-col gap-4 rounded-lg border border-border bg-card p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <Brain className="size-5 animate-pulse text-primary" />
          <div>
            <h2 className="m-0 text-base font-semibold text-foreground">{stageTitle}</h2>
            <p className="m-0 text-xs text-muted-foreground">{message}</p>
          </div>
        </div>
        <Button type="button" variant="bad" size="sm" disabled={stopping} onClick={onStop}>
          <Square className="size-3.5" />
          {stopping ? "Stopping…" : "Stop"}
        </Button>
      </div>

      <ProgressBar label="Memory build progress" done={percent} total={100} />

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
        <span>
          {percent}% complete
          {total > 1 ? ` · ${formatCount(done)} / ${formatCount(total)}` : ""}
        </span>
        <span>Elapsed: {elapsed.toFixed(1)}s · 100% local</span>
      </div>
    </section>
  )
}
