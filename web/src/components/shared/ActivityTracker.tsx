import { useEffect, useRef } from "react"
import { useLocation } from "react-router-dom"

import { recordActivity, startActivityFlush } from "@/lib/activity"
import { pageAt } from "@/lib/nav"

// Query keys that represent a distinct view (not drawer/section UI state synced to the URL).
const VIEW_PARAMS = ["run_id", "stage", "view", "entry"] as const

function viewKey(pathname: string, search: string): string {
  const params = new URLSearchParams(search)
  const kept = new URLSearchParams()
  for (const key of VIEW_PARAMS) {
    for (const value of params.getAll(key)) kept.append(key, value)
  }
  const query = kept.toString()
  return query ? `${pathname}?${query}` : pathname
}

/** Mounts once inside BrowserRouter: starts batched flushing to `POST /api/activity`, tracks
 *  outbound link clicks, and records semantic `page_view` transitions. */
export function ActivityTracker() {
  const { pathname, search } = useLocation()
  const last = useRef<string | null>(null)

  useEffect(startActivityFlush, [])

  useEffect(() => {
    const key = viewKey(pathname, search)
    if (last.current === key) return
    last.current = key
    const page = pageAt(pathname)
    recordActivity("page_view", page.label, { key: page.key }, key)
  }, [pathname, search])

  return null
}
