// The local UI's pages, in side-nav order. The review server serves each at its href.

import { isDesktop } from "@/lib/desktop"

export type PageKey =
  | "agent"
  | "searches"
  | "people"
  | "logbook"
  | "companies"
  | "accounts"
  | "sets"
  | "leaderboard"
  | "team"
  | "tasks"
  | "settings"
  | "hillclimb"

export interface Page {
  key: PageKey
  label: string
  href: string
}

/** Where an unknown path lands. */
export const HOME: Page = { key: "people", label: "People", href: "/people" }

const BROWSER_PAGES: readonly Page[] = [
  { key: "searches", label: "Searches", href: "/searches" },
  HOME,
  { key: "companies", label: "Companies", href: "/companies" },
  { key: "sets", label: "Workspaces", href: "/workspaces" },
  { key: "tasks", label: "Scheduled tasks", href: "/tasks" },
  { key: "logbook", label: "Logbook", href: "/logbook" },
  { key: "accounts", label: "Accounts", href: "/accounts" },
  // The Powerset team only (Sidebar hides these otherwise).
  { key: "leaderboard", label: "Leaderboard", href: "/leaderboard" },
  { key: "team", label: "Team", href: "/team" },
]

/** The desktop app's one search page: chat with the Codex agent beside the saved searches and
 *  the run it opened. It replaces the browser's Searches page there, and is not a nav item: the
 *  side nav's chats section is headed Searches, and New chat and the chats open it. */
export const AGENT: Page = { key: "agent", label: "Searches", href: "/agent" }

export const PAGES: readonly Page[] = isDesktop()
  ? BROWSER_PAGES.filter(({ key }) => key !== "searches")
  : BROWSER_PAGES

/** The page a routed path belongs to: its href or a path under it; any other path is HOME,
 *  which the router's catch-all redirects to. */
export function pageAt(pathname: string): Page {
  // Out of the side nav for now; the debug menu / profile menu opens these.
  if (pathname === "/settings") return { key: "settings", label: "Settings", href: "/settings" }
  if (pathname === "/hillclimb") return { key: "hillclimb", label: "Hill climb", href: "/hillclimb" }
  if (pathname === "/sets" || pathname.startsWith("/sets/")) {
    return PAGES.find(({ key }) => key === "sets") ?? HOME
  }
  if (pathname === AGENT.href || pathname.startsWith(`${AGENT.href}/`)) return AGENT
  return PAGES.find(({ href }) => pathname === href || pathname.startsWith(`${href}/`)) ?? HOME
}
