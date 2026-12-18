import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog"
import { ArtifactPane } from "@/pages/agent/ArtifactPane"

interface ArtifactPreviewModalProps {
  path: string | null
  onClose: () => void
  onSelectPath: (nextPath: string) => void
}

/** Inline modal wrapping ArtifactPane for `.xlsx`, `.csv`, and `.md` task outputs. */
export function ArtifactPreviewModal({ path, onClose, onSelectPath }: ArtifactPreviewModalProps) {
  return (
    <Dialog open={path !== null} onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="h-[min(86vh,820px)] w-[min(1080px,96vw)] gap-0 overflow-hidden p-0 [&>button[aria-label='Close']]:hidden">
        <DialogTitle className="sr-only">Artifact preview</DialogTitle>
        <DialogDescription className="sr-only">
          Preview generated spreadsheet, CSV, or Markdown report from a scheduled task run.
        </DialogDescription>
        {path !== null && <ArtifactPane path={path} onClose={onClose} onOpenArtifact={onSelectPath} />}
      </DialogContent>
    </Dialog>
  )
}
