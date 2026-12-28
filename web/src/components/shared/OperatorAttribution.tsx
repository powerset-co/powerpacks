import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type MouseEvent,
  type PointerEvent,
  type ReactNode,
} from "react"
import { createPortal } from "react-dom"

import { useFloatPanel } from "@/hooks/useFloatPanel"
import { usePresence } from "@/hooks/usePresence"
import { CHANNELS, type Channel } from "@/lib/channels"
import { formatSourceAccount, type OperatorAttributionItem } from "@/lib/operatorAttribution"
import { cn } from "@/lib/utils"

import { CHANNEL_ICON } from "./icons/channels"
import { initials } from "./initials"
import { WarmthBar } from "./WarmthBar"

const POPOVER_WIDTH = 284
const HOVER_CLOSE_MS = 150
const MAX_VISIBLE_BADGES = 3
const UNKNOWN_WARMTH_BARS = [1, 2, 3, 4] as const
const UNKNOWN_WARMTH_EXPLANATION =
  "No warmth score yet (for example, LinkedIn-only connections or contacts without scored message history)."

function OperatorBadgeDisc({
  name,
  lead = false,
  className,
}: {
  name: string
  lead?: boolean
  className?: string
}) {
  return (
    <span
      aria-hidden="true"
      className={cn(
        "inline-grid size-6 shrink-0 place-items-center rounded-full border font-mono text-[10px] font-bold tracking-tight transition-colors",
        lead
          ? "border-foreground/40 bg-surface-3 text-foreground ring-1 ring-foreground/15"
          : "border-border bg-secondary text-muted-foreground hover:border-foreground/30 hover:text-foreground",
        className,
      )}
    >
      {initials(name)}
    </span>
  )
}

interface HoverPopoverProps {
  label: string
  panel: ReactNode
  children: ReactNode
  width?: number
}

/** Hover-to-preview, click-to-pin floating popover used consistently across attribution & leaderboard. */
export function HoverPopover({ label, panel, children, width = POPOVER_WIDTH }: HoverPopoverProps) {
  const [pinned, setPinned] = useState(false)
  const unpin = useCallback(() => setPinned(false), [])
  const { anchor, panel: box, place, open, show, hide } = useFloatPanel(width, unpin)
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
  const click = (event: MouseEvent<HTMLButtonElement>) => {
    event.stopPropagation()
    setPinned(!pinned)
    if (pinned) hide()
    else show()
  }

  return (
    <span className="relative z-10 inline-flex" onPointerEnter={enter} onPointerLeave={leave}>
      <button
        ref={anchor}
        type="button"
        aria-expanded={open}
        aria-label={label}
        onClick={click}
        className="inline-flex cursor-pointer items-center border-0 bg-transparent p-0 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
      >
        {children}
      </button>
      {presence.mounted && presence.shown
        ? createPortal(
            <div
              ref={box}
              role="region"
              aria-label={label}
              className="float-panel rise fixed flex w-[min(284px,calc(100vw-32px))] flex-col gap-2.5 p-3 text-left"
              data-open={presence.open}
              style={presence.shown}
              onTransitionEnd={presence.onTransitionEnd}
              onPointerEnter={stay}
              onPointerLeave={leave}
            >
              {panel}
            </div>,
            document.body,
          )
        : null}
    </span>
  )
}

export interface UnknownWarmthIndicatorProps {
  size?: "sm" | "md"
  withPopover?: boolean
  popoverLabel?: string
  className?: string
}

/**
 * Compact indicator for connected operators without a computed warmth score (warmth === null).
 * Visually distinct from scored 0.0 (hollow dashed bars + "?") and from unconnected "—".
 */
export function UnknownWarmthIndicator({
  size = "md",
  withPopover = false,
  popoverLabel = "Warmth unknown",
  className,
}: UnknownWarmthIndicatorProps) {
  const pill = (
    <span
      data-warmth-unknown
      aria-label={withPopover ? undefined : "Warmth unknown"}
      className={cn(
        "inline-flex shrink-0 items-center gap-1.5 font-mono font-medium tabular-nums text-muted-foreground",
        size === "sm" ? "text-[11px]" : "text-xs",
        className,
      )}
    >
      <span className="inline-flex gap-[2px]" aria-hidden="true">
        {UNKNOWN_WARMTH_BARS.map((level) => (
          <i
            key={level}
            className="block h-[10px] w-[5px] border border-dashed border-foreground/30 bg-transparent"
          />
        ))}
      </span>
      <span aria-hidden="true">?</span>
    </span>
  )
  if (!withPopover) return pill
  return (
    <HoverPopover
      label={popoverLabel}
      panel={
        <>
          <div className="flex items-center justify-between gap-2 text-xs">
            <span className="font-semibold text-foreground">Warmth</span>
            <span className="font-mono text-muted-foreground">Unknown</span>
          </div>
          <p className="m-0 border-t border-line pt-2 text-xs text-muted-foreground">
            {UNKNOWN_WARMTH_EXPLANATION}
          </p>
        </>
      }
    >
      {pill}
    </HoverPopover>
  )
}

function accountsForChannel(operator: OperatorAttributionItem, channel: Channel): readonly string[] {
  if (channel === "gmail") return operator.emails
  if (channel === "whatsapp") return operator.whatsapp_accounts
  if (channel === "imessage") return operator.imessage_accounts
  return []
}

/**
 * Clean source list for one operator (channels + emails + formatted phone numbers; no message counts).
 * Shared by People, Companies, AI Search, and Leaderboard popovers.
 */
export function OperatorSourceList({ operator }: { operator: OperatorAttributionItem }) {
  const channels = operator.channels
  if (channels.length === 0) {
    return <p className="m-0 text-xs text-muted-foreground">Connected in workspace</p>
  }
  return (
    <ul className="m-0 flex list-none flex-col gap-2 p-0">
      {channels.map((channel) => {
        const Icon = CHANNEL_ICON[channel]
        const accounts = accountsForChannel(operator, channel)
        const title = CHANNELS[channel].title
        const isPhoneChannel = channel === "whatsapp" || channel === "imessage"
        const singleAccount = accounts.length === 1 && isPhoneChannel ? accounts[0] : undefined
        return (
          <li key={channel} className="flex flex-col gap-0.5 text-xs">
            <div className="flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
                <Icon aria-hidden="true" className="size-3.5 shrink-0 text-muted-foreground" />
                <span>{title}</span>
              </span>
              {singleAccount !== undefined ? (
                <span
                  className="truncate font-mono text-[11px] tabular-nums text-muted-foreground"
                  title={formatSourceAccount(channel, singleAccount)}
                >
                  {formatSourceAccount(channel, singleAccount)}
                </span>
              ) : accounts.length === 0 ? (
                <span className="text-[11px] text-muted-foreground">Connected</span>
              ) : null}
            </div>
            {singleAccount === undefined && accounts.length > 0 ? (
              <ul className="m-0 flex list-none flex-col gap-0.5 pl-5 p-0">
                {accounts.map((item) => {
                  const formatted = formatSourceAccount(channel, item)
                  return (
                    <li
                      key={item}
                      className={cn(
                        "truncate text-[11px] text-muted-foreground",
                        isPhoneChannel && "font-mono tabular-nums",
                      )}
                      title={formatted}
                    >
                      {formatted}
                    </li>
                  )
                })}
              </ul>
            ) : null}
          </li>
        )
      })}
    </ul>
  )
}

function OperatorPopoverCard({ operator }: { operator: OperatorAttributionItem }) {
  return (
    <>
      <div className="flex items-center justify-between gap-3">
        <span className="inline-flex min-w-0 items-center gap-2">
          <OperatorBadgeDisc name={operator.operator_name} lead />
          <span className="truncate text-xs font-semibold text-foreground">{operator.operator_name}</span>
        </span>
        {operator.warmth !== null ? (
          <span className="inline-flex shrink-0 items-center gap-1.5 font-mono text-xs font-medium tabular-nums text-foreground">
            <WarmthBar value={operator.warmth} />
            <span>{operator.warmth.toFixed(1)}</span>
          </span>
        ) : (
          <UnknownWarmthIndicator />
        )}
      </div>
      <div className="border-t border-line pt-2">
        <OperatorSourceList operator={operator} />
      </div>
    </>
  )
}

function OverflowOperatorsCard({ operators }: { operators: readonly OperatorAttributionItem[] }) {
  return (
    <div className="flex flex-col gap-3">
      {operators.map((op, index) => (
        <div key={op.operator_id} className={cn(index > 0 && "border-t border-line pt-2.5")}>
          <OperatorPopoverCard operator={op} />
        </div>
      ))}
    </div>
  )
}

/**
 * Option C `CONNECTED` cell: non-overlapping operator badges ordered warmest -> coolest.
 * Lead badge is subtly emphasized; hover or click any badge for that operator's channels/emails/numbers.
 */
export function OperatorBadges({
  operators,
  personName,
  maxVisible = MAX_VISIBLE_BADGES,
}: {
  operators: readonly OperatorAttributionItem[]
  personName: string
  maxVisible?: number
}) {
  if (!operators.length) {
    return <span className="text-muted-foreground">—</span>
  }
  const visible = operators.slice(0, maxVisible)
  const overflow = operators.slice(maxVisible)
  return (
    <span className="inline-flex flex-nowrap items-center gap-1.5" data-operator-badges>
      {visible.map((operator, index) => (
        <HoverPopover
          key={operator.operator_id}
          label={`${operator.operator_name} connection sources for ${personName}`}
          panel={<OperatorPopoverCard operator={operator} />}
        >
          <OperatorBadgeDisc name={operator.operator_name} lead={index === 0} />
        </HoverPopover>
      ))}
      {overflow.length > 0 ? (
        <HoverPopover
          label={`${overflow.length} more operators connected to ${personName}`}
          panel={<OverflowOperatorsCard operators={overflow} />}
        >
          <span
            aria-hidden="true"
            className="inline-grid size-6 shrink-0 place-items-center rounded-full border border-border bg-secondary font-mono text-[10px] font-semibold text-muted-foreground hover:border-foreground/30 hover:text-foreground"
          >
            +{overflow.length}
          </span>
        </HoverPopover>
      ) : null}
    </span>
  )
}

function OperatorWarmthList({ operators }: { operators: readonly OperatorAttributionItem[] }) {
  return (
    <ul className="m-0 flex list-none flex-col gap-2 border-t border-line pt-2 p-0">
      {operators.map((op, index) => (
        <li key={op.operator_id} className="flex items-center justify-between gap-2 text-xs">
          <span className="inline-flex min-w-0 items-center gap-2">
            <OperatorBadgeDisc name={op.operator_name} lead={index === 0} />
            <span className="truncate text-foreground">{op.operator_name}</span>
          </span>
          {op.warmth !== null ? (
            <span className="inline-flex shrink-0 items-center gap-1.5 font-mono text-[11px] tabular-nums text-muted-foreground">
              <WarmthBar value={op.warmth} />
              <span>{op.warmth.toFixed(1)}</span>
            </span>
          ) : (
            <UnknownWarmthIndicator size="sm" />
          )}
        </li>
      ))}
    </ul>
  )
}

/**
 * Option C `WARMTH` cell: dedicated, tabular-aligned WarmthBar + numeric score, or an unknown-warmth
 * indicator when connected operators exist without a computed warmth score.
 * Hover or click to inspect every operator's warmth breakdown (warmest -> coolest).
 */
export function WarmthCell({
  warmth,
  operators = [],
  personName,
  align = "right",
}: {
  warmth: number | null
  operators?: readonly OperatorAttributionItem[]
  personName: string
  align?: "left" | "right"
}) {
  if (warmth === null) {
    if (operators.length === 0) {
      return (
        <span
          className={cn(
            "block tabular-nums text-muted-foreground",
            align === "right" ? "text-right" : "text-left",
          )}
        >
          —
        </span>
      )
    }
    return (
      <span className={cn("inline-flex", align === "right" && "w-full justify-end")}>
        <HoverPopover
          label={`Warmth breakdown for ${personName}`}
          panel={
            <>
              <div className="flex items-center justify-between gap-2 text-xs">
                <span className="font-semibold text-foreground">Warmth</span>
                <span className="font-mono text-muted-foreground">Unknown</span>
              </div>
              <p className="m-0 text-xs text-muted-foreground">{UNKNOWN_WARMTH_EXPLANATION}</p>
              <OperatorWarmthList operators={operators} />
            </>
          }
        >
          <UnknownWarmthIndicator className={cn(align === "right" && "justify-end")} />
        </HoverPopover>
      </span>
    )
  }
  const pill = (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 font-mono text-xs font-medium tabular-nums text-foreground",
        align === "right" && "justify-end",
      )}
    >
      <WarmthBar value={warmth} />
      <span>{warmth.toFixed(1)}</span>
    </span>
  )
  if (operators.length === 0) {
    return <span className={cn("inline-flex", align === "right" && "w-full justify-end")}>{pill}</span>
  }
  const hasUnscored = operators.some((op) => op.warmth === null)
  return (
    <span className={cn("inline-flex", align === "right" && "w-full justify-end")}>
      <HoverPopover
        label={`Warmth breakdown for ${personName}`}
        panel={
          <>
            <div className="flex items-center justify-between gap-2 text-xs">
              <span className="font-semibold text-foreground">Warmth</span>
              <span className="inline-flex items-center gap-1.5 font-mono tabular-nums text-foreground">
                <WarmthBar value={warmth} />
                <span>{warmth.toFixed(1)}</span>
              </span>
            </div>
            <OperatorWarmthList operators={operators} />
            {hasUnscored ? (
              <p className="m-0 border-t border-line pt-2 text-[11px] text-muted-foreground">
                ? — {UNKNOWN_WARMTH_EXPLANATION}
              </p>
            ) : null}
          </>
        }
      >
        {pill}
      </HoverPopover>
    </span>
  )
}
