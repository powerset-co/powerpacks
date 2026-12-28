import { Button } from "@/components/ui/button"
import { DialogClose, DialogFooter } from "@/components/ui/dialog"

interface FeedbackFooterProps {
  action: string
  disabled: boolean
}

export function FeedbackFooter({ action, disabled }: FeedbackFooterProps) {
  return (
    <DialogFooter className="flex-wrap items-center justify-between gap-y-2">
      <span className="text-[11px] text-muted-foreground">⌘ / Ctrl + Enter to {action.toLowerCase()}</span>
      <span className="inline-flex gap-2">
        <DialogClose asChild>
          <Button type="button">Cancel</Button>
        </DialogClose>
        <Button type="submit" variant="primary" disabled={disabled}>
          {action}
        </Button>
      </span>
    </DialogFooter>
  )
}
