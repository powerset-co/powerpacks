import { useQuery } from "@tanstack/react-query"
import { RefreshCw } from "lucide-react"

import { EmptyState, Spinner } from "@/components/shared"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { errorText } from "@/lib/api/http"
import { fetchRunLog } from "@/lib/api/tasks"

interface RunLogModalProps {
  runId: number | null
  title: string
  onClose: () => void
}

export function RunLogModal({ runId, title, onClose }: RunLogModalProps) {
  const query = useQuery({
    queryKey: ["task-run-log", runId],
    queryFn: ({ signal }) => fetchRunLog(runId ?? 0, signal),
    enabled: runId !== null,
    staleTime: 0,
    retry: false,
  })

  return (
    <Dialog open={runId !== null} onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-h-[85vh] w-[min(780px,94vw)] gap-4 p-5">
        <DialogHeader>
          <DialogTitle>{title || "Run log"}</DialogTitle>
          <DialogDescription>
            {query.data?.path ? `Log file: ${query.data.path}` : "Recent stdout and stderr output."}
          </DialogDescription>
        </DialogHeader>
        <DialogBody className="rounded-[var(--radius-m)] border border-line bg-background p-3">
          {query.isPending && (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Spinner className="size-3.5" />
              Loading log…
            </div>
          )}
          {query.error && <EmptyState>{errorText(query.error)}</EmptyState>}
          {query.data?.lines.length === 0 && (
            <p className="m-0 text-xs text-muted-foreground">No log output recorded yet.</p>
          )}
          {query.data && query.data.lines.length > 0 && (
            <>
              {query.data.truncated && (
                <p className="m-0 mb-2 text-[11px] text-faint">
                  Showing last {query.data.lines.length} lines.
                </p>
              )}
              <pre className="m-0 max-h-[52vh] overflow-auto whitespace-pre-wrap break-words font-mono text-[11px] leading-relaxed text-foreground">
                {query.data.lines.join("\n")}
              </pre>
            </>
          )}
        </DialogBody>
        <DialogFooter>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={query.isFetching}
            onClick={() => void query.refetch()}
          >
            <RefreshCw className="size-3.5" />
            Refresh
          </Button>
          <Button type="button" variant="default" size="sm" onClick={onClose}>
            Done
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
