import { useEffect, useState, type ComponentType, type SVGProps } from "react"
import { NavLink } from "react-router-dom"

import { isDesktop } from "@/lib/desktop"
import { useFeatures } from "@/lib/features"
import { useQuery } from "@tanstack/react-query"

import { ACCOUNT_KEY, fetchAccount } from "@/lib/api/account"
import { fetchAccounts } from "@/lib/api/accounts"
import { DEBUG_KEY, fetchDebugState, isRcRuntime } from "@/lib/api/debug"
import { AGENT, PAGES, type Page, type PageKey } from "@/lib/nav"
import { COLLAPSED_KEY, DEFAULT_WIDTH, MAX_WIDTH, MIN_WIDTH, WIDTH_KEY } from "@/lib/sidebar"
import { readStored, writeStored } from "@/lib/storage"
import { cn } from "@/lib/utils"
import { Chats } from "@/pages/agent/Chats"

import {
  ChatIcon,
  CollapseIcon,
  PeopleIcon,
  SearchesIcon,
  SettingsIcon,
  TasksIcon,
  TeamIcon,
} from "./icons/nav"
import { BookIcon, HiveIcon } from "./icons/actions"
import { Building2, CircleUserRound, TrendingUp, Trophy } from "lucide-react"
import { PowersetMark } from "./PowersetMark"
import { useStoredSize } from "@/hooks/useStoredSize"

import { ResizeHandle } from "./ResizeHandle"
import { SidebarFooter } from "./SidebarFooter"

// Below this width the nav is always the icon rail; the pages' own panels need the room.
const RAIL_ONLY_QUERY = "(max-width: 900px)"
const RAIL_WIDTH = 56

const ICONS: Record<PageKey, ComponentType<SVGProps<SVGSVGElement>>> = {
  agent: ChatIcon,
  searches: SearchesIcon,
  people: PeopleIcon,
  logbook: BookIcon,
  companies: Building2,
  sets: HiveIcon,
  leaderboard: Trophy,
  team: TeamIcon,
  tasks: TasksIcon,
  settings: SettingsIcon,
  hillclimb: TrendingUp,
  accounts: CircleUserRound,
}

function useMedia(query: string): boolean {
  const [matches, setMatches] = useState(() => window.matchMedia(query).matches)
  useEffect(() => {
    const media = window.matchMedia(query)
    const update = () => setMatches(media.matches)
    media.addEventListener("change", update)
    return () => media.removeEventListener("change", update)
  }, [query])
  return matches
}

/** The app's side nav: the brand with the collapse toggle, one item per page, the desktop app's
 *  chats, and at the bottom the import pane while an import runs (Settings offers Repair setup), the
 *  update pane and who is signed in. Collapsed it is an icon rail with the labels as tooltips;
 *  the choice is remembered on this machine. */
export function Sidebar() {
  const features = useFeatures()
  // The Team page is the Powerset team's: shown to a signed-in @powerset.co account.
  const account = useQuery({ queryKey: ACCOUNT_KEY, queryFn: ({ signal }) => fetchAccount(signal) })
  const debug = useQuery({ queryKey: DEBUG_KEY, queryFn: fetchDebugState, enabled: isDesktop() })
  const rc = isRcRuntime(debug.data)
  const accounts = useQuery({
    queryKey: ["accounts", "sidebar"],
    queryFn: ({ signal }) => fetchAccounts(signal),
    retry: false,
  })
  const accountsNeedAttention =
    accounts.data?.accounts.some(
      (entry) =>
        entry.health === "error" &&
        (entry.source === "gmail" || entry.last_sync_at !== null || entry.messages > 0 || entry.contacts > 0),
    ) ?? false
  const onTeam = account.data?.email?.toLowerCase().endsWith("@powerset.co") ?? false
  const [collapsed, setCollapsed] = useState(
    () => readStored("local", COLLAPSED_KEY, (raw) => (typeof raw === "boolean" ? raw : null)) ?? false,
  )
  const railOnly = useMedia(RAIL_ONLY_QUERY)
  const rail = collapsed || railOnly
  // Open, the nav is as wide as it was last dragged.
  const [width, setWidth] = useStoredSize(WIDTH_KEY, DEFAULT_WIDTH)
  const bounded = (next: number) => Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, Math.round(next)))
  const sidebarWidth = rail ? RAIL_WIDTH : bounded(width)
  useEffect(() => {
    document.documentElement.style.setProperty("--sidebar-w", `${sidebarWidth}px`)
    return () => {
      document.documentElement.style.removeProperty("--sidebar-w")
    }
  }, [sidebarWidth])
  const [nav, setNav] = useState<HTMLElement | null>(null)
  const toggle = () => {
    setCollapsed(!collapsed)
    writeStored("local", COLLAPSED_KEY, !collapsed)
  }
  return (
    <nav
      ref={setNav}
      aria-label="Pages"
      data-collapsed={rail}
      style={rail ? undefined : { width: bounded(width) }}
      className={cn(
        // min-h-0: the window's height bounds the nav, so a long chat list scrolls inside it.
        "relative z-10 flex h-full min-h-0 flex-col border-r border-line bg-[var(--sidebar-bg)] transition-[width] duration-med ease-out",
        rail && "w-14",
      )}
    >
      {!rail && (
        <ResizeHandle
          label="Resize sidebar"
          edge="right"
          onDrag={(clientX) => setWidth(bounded(clientX - (nav?.getBoundingClientRect().left ?? 0)))}
          onStep={(direction) => setWidth(bounded(width + direction * 16))}
          onReset={() => setWidth(DEFAULT_WIDTH)}
        />
      )}
      <div
        data-tauri-drag-region
        data-sidebar-brand
        className={cn(
          "flex shrink-0 items-center",
          rail ? "flex-col justify-center gap-1 px-0 pt-3 pb-1" : "h-topbar gap-2.5 pr-2 pl-4",
        )}
      >
        <NavLink
          to={AGENT.href}
          aria-label={rc ? "Release Candidate home" : "Powerset home"}
          className="flex min-w-0 flex-1 items-center gap-2.5 rounded-[var(--radius-s)]"
        >
          <PowersetMark className="size-7" />
          {!rail ? (
            rc ? (
              <span className="min-w-0 flex-1 truncate font-mono text-[11px] font-bold tracking-[.12em] text-amber-400">
                RELEASE CANDIDATE
              </span>
            ) : (
              <span className="min-w-0 flex-1 truncate font-mono text-[11px] font-bold tracking-[.14em] text-foreground">
                POWERSET
              </span>
            )
          ) : rc ? (
            <span className="rounded bg-amber-400 px-1 py-0.5 font-mono text-[9px] font-black tracking-[.1em] text-zinc-950">
              RC
            </span>
          ) : null}
        </NavLink>
        <button
          type="button"
          aria-label={collapsed ? "Expand sidebar" : "Collapse sidebar"}
          aria-expanded={!rail}
          title={collapsed ? "Expand" : "Collapse"}
          onClick={toggle}
          disabled={railOnly}
          className="grid size-7 shrink-0 cursor-pointer place-items-center rounded-[var(--radius-s)] border-0 bg-transparent p-0 text-faint transition-colors duration-fast ease-out hover:bg-secondary hover:text-foreground disabled:cursor-default disabled:opacity-40"
        >
          <CollapseIcon className={cn("size-4", collapsed && "-scale-x-100")} />
        </button>
      </div>
      <ul className="m-0 flex shrink-0 list-none flex-col gap-0.5 p-2">
        {PAGES.filter((page) => {
          if (page.key === "team") return onTeam && features.team
          if (page.key === "leaderboard") return onTeam
          return true
        }).map((page) => (
          <li key={page.key}>
            <Item page={page} rail={rail} alert={page.key === "accounts" && accountsNeedAttention} />
          </li>
        ))}
      </ul>
      {isDesktop() ? <Chats rail={rail} /> : null}
      <SidebarFooter rail={rail} />
    </nav>
  )
}

function Item({ page, rail, alert = false }: { page: Page; rail: boolean; alert?: boolean }) {
  const Icon = ICONS[page.key]
  return (
    <NavLink
      to={page.href}
      data-nav={page.key}
      data-needs-attention={alert ? "true" : undefined}
      title={rail ? (alert ? `${page.label} — needs sign-in` : page.label) : undefined}
      className={cn(
        "relative flex h-9 items-center gap-2.5 rounded-[var(--radius-s)] px-2.5 text-[13px] font-medium text-muted-foreground no-underline transition-colors duration-fast ease-out hover:bg-secondary hover:text-foreground",
        "aria-[current=page]:bg-surface-2 aria-[current=page]:font-semibold aria-[current=page]:text-foreground",
        rail && "justify-center px-0",
      )}
    >
      <Icon className="size-[18px] shrink-0" />
      {!rail && <span className="truncate">{page.label}</span>}
      {alert && (
        <span
          aria-label="Needs sign-in"
          className={cn("size-2 shrink-0 rounded-full bg-warn", rail ? "absolute top-2 right-2" : "ml-auto")}
        />
      )}
    </NavLink>
  )
}
