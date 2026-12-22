// POST /searches/feedback on the Python review server (results_web/server.py _save_feedback) for
// ranked 1-5 candidate scoring, POST /api/feedback for the unified persistent Feedback button
// (packs/shared/web/feedback.py), and POST /searches/auth/login, which runs `$powerset login` on
// this machine when Powerset answers that it needs a sign-in. In the desktop app the app opens
// the login's page in the default browser instead: /auth/login/start hands over its URL,
// /auth/login/finish its outcome.

import { drainPendingActivity } from "@/lib/activity"
import { body, failure } from "@/lib/api/http"
import { focusApp, openExternal } from "@/lib/api/install"
import { isDesktop } from "@/lib/desktop"
import type { FeedbackContextPayload } from "@/lib/feedbackContext"
import { formValues } from "@/lib/searches/feedback"
import type { FeedbackRecord, FeedbackReply } from "@/types/searches"

const LOGIN = "/searches/auth/login"
const NOT_SIGNED_IN = "Sign-in did not complete. Try again."

export async function postFeedback(record: FeedbackRecord): Promise<FeedbackReply> {
  const response = await fetch("/searches/feedback", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams(formValues(record)),
  })
  if (!response.ok) throw await failure(response, "Couldn't send feedback.")
  return body<FeedbackReply>(response)
}

/** Sends one feedback note with the active focus context, client environment, and any buffered
 *  semantic activity events not yet flushed to `/api/activity`; throws why it did not go out. */
export async function sendFeedback(comment: string, context: FeedbackContextPayload): Promise<void> {
  const activity = drainPendingActivity()
  const client = {
    surface: isDesktop() ? "desktop" : "browser",
    ...(typeof window !== "undefined" ? { viewport: `${window.innerWidth}x${window.innerHeight}` } : {}),
  }
  const response = await fetch("/api/feedback", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      comment,
      page: context.url,
      context,
      client,
      ...(activity.length > 0 ? { activity } : {}),
    }),
  })
  if (!response.ok) throw await failure(response, "Couldn't send feedback. Try again.")
}

/** Runs the Powerset sign-in on the server; throws the server's message when it did not complete.
 *  In the desktop app the page opens in the default browser, then the app comes back forward. */
export async function signIn(): Promise<void> {
  if (isDesktop()) return signInFromApp()
  const response = await fetch(LOGIN, { method: "POST" })
  if (response.status === 409) location.assign("/install")
  if (!response.ok) throw await failure(response, NOT_SIGNED_IN)
}

// macOS keeps a Mac's passkeys to the browsers: a view inside the app gets none, so Google there
// asks for a phone over Bluetooth. The browser has them; the app comes forward once it is done.
async function signInFromApp(): Promise<void> {
  const started = await fetch(`${LOGIN}/start`, { method: "POST" })
  if (started.status === 409) location.assign("/install")
  if (!started.ok) throw await failure(started, NOT_SIGNED_IN)
  const { url } = await body<{ url: string }>(started)
  await openExternal(url)
  const finished = await fetch(`${LOGIN}/finish`, { method: "POST" })
  await focusApp()
  if (!finished.ok) throw await failure(finished, NOT_SIGNED_IN)
}
