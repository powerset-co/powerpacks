import { useQuery } from "@tanstack/react-query"
import { ExternalLink, Shield, TrendingUp } from "lucide-react"
import { useCallback, useEffect, useMemo, useRef, useState } from "react"

import { Spinner } from "@/components/shared/Spinner"
import { ACCOUNT_KEY, fetchAccount } from "@/lib/api/account"
import { fetchHillclimbToken, isHillclimbAuthorized, resolveHillclimbUrls } from "@/lib/api/hillclimb"
import { errorText } from "@/lib/api/http"
import { isRecord } from "@/lib/utils"

/**
 * Embedded Hillclimb Dashboard (`/hillclimb`) for `arthur@powerset.co`.
 *
 * Loads `https://search.powerset.dev/admin/hillclimb?embed=1` in an iframe and
 * completes an origin-pinned `postMessage` token handoff from the local server.
 * Non-authorized users see a clean restricted state and never load the iframe.
 */
export function HillclimbPage() {
  const account = useQuery({
    queryKey: ACCOUNT_KEY,
    queryFn: ({ signal }) => fetchAccount(signal),
    retry: false,
  })

  const authorized = isHillclimbAuthorized(account.data)
  const urls = useMemo(() => resolveHillclimbUrls(), [])

  const tokenQuery = useQuery({
    queryKey: ["hillclimb-embed-token"],
    queryFn: ({ signal }) => fetchHillclimbToken(signal),
    enabled: authorized,
    staleTime: 60_000,
    gcTime: 0,
    retry: false,
  })

  const iframeRef = useRef<HTMLIFrameElement>(null)
  const [iframeReady, setIframeReady] = useState(false)
  const [handshakeDone, setHandshakeDone] = useState(false)

  const postTokenToIframe = useCallback(
    (token: string) => {
      const targetWindow = iframeRef.current?.contentWindow
      if (!targetWindow) return
      targetWindow.postMessage({ type: "POWERPACKS_AUTH_TOKEN", accessToken: token }, urls.targetOrigin)
      setHandshakeDone(true)
    },
    [urls.targetOrigin],
  )

  useEffect(() => {
    if (!authorized) return

    const onMessage = (event: MessageEvent) => {
      if (event.origin !== urls.targetOrigin) return
      if (event.source !== iframeRef.current?.contentWindow) return
      const data: unknown = event.data
      if (!isRecord(data)) return

      if (data.type === "HILLCLIMB_EMBED_READY") {
        setIframeReady(true)
        if (tokenQuery.data?.access_token) {
          postTokenToIframe(tokenQuery.data.access_token)
        }
      } else if (data.type === "HILLCLIMB_REQUEST_TOKEN") {
        void tokenQuery.refetch().then((res) => {
          if (res.data?.access_token) {
            postTokenToIframe(res.data.access_token)
          }
        })
      }
    }

    window.addEventListener("message", onMessage)
    return () => window.removeEventListener("message", onMessage)
  }, [authorized, postTokenToIframe, tokenQuery, urls.targetOrigin])

  useEffect(() => {
    if (authorized && iframeReady && tokenQuery.data?.access_token) {
      postTokenToIframe(tokenQuery.data.access_token)
    }
  }, [authorized, iframeReady, postTokenToIframe, tokenQuery.data?.access_token])

  if (account.isPending) {
    return (
      <div className="flex h-full items-center justify-center gap-2 text-[13px] text-muted-foreground">
        <Spinner className="size-4 text-primary" />
        <span>Checking access…</span>
      </div>
    )
  }

  if (!authorized) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 px-6 text-center text-muted-foreground">
        <Shield className="size-10 text-faint" />
        <h1 className="m-0 text-[16px] font-semibold text-foreground">Restricted</h1>
        <p className="m-0 max-w-sm text-[13px]">Hill climb is restricted to the Powerset owner account.</p>
      </div>
    )
  }

  const tokenError = tokenQuery.error ? errorText(tokenQuery.error) : null

  return (
    <div className="flex h-full min-h-0 flex-col bg-background">
      <header className="flex h-11 shrink-0 items-center justify-between border-b border-line px-4">
        <div className="flex items-center gap-2">
          <TrendingUp className="size-4 text-primary" />
          <h1 className="m-0 text-[13px] font-semibold text-foreground">Hill climb</h1>
          {handshakeDone ? (
            <span className="rounded-full bg-secondary px-2 py-0.5 text-[11px] text-muted-foreground">
              Connected
            </span>
          ) : tokenError ? (
            <span role="alert" className="text-[11px] text-bad">
              {tokenError}
            </span>
          ) : null}
        </div>
        <a
          href={urls.externalUrl}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-1 text-[12px] text-muted-foreground no-underline transition-colors duration-fast ease-out hover:text-foreground"
        >
          <span>Open in browser</span>
          <ExternalLink className="size-3.5" />
        </a>
      </header>
      <iframe
        ref={iframeRef}
        src={urls.embedUrl}
        title="Hill climb"
        referrerPolicy="origin"
        className="min-h-0 w-full flex-1 border-0 bg-background"
      />
    </div>
  )
}
