// The desktop app's debug menu (desktop/src-tauri/src/lib.rs): on in test builds only.

import { invoke } from "@/lib/desktop"
import { isRecord } from "@/lib/utils"

export const DEBUG_KEY = ["desktop-debug"] as const

export interface DebugState {
  enabled: boolean
  setupSkipped: boolean
  rc?: boolean
}

export function isRcRuntime(state?: DebugState): boolean {
  return state?.rc === true || (typeof window !== "undefined" && window.location.port === "8766")
}

export async function fetchDebugState(): Promise<DebugState> {
  const state = await invoke("debug_state")
  return {
    enabled: isRecord(state) && state.enabled === true,
    setupSkipped: isRecord(state) && state.setupSkipped === true,
    rc: isRecord(state) && state.rc === true,
  }
}

/** Skip setup on later launches; turning the skip off resumes setup now. */
export async function skipSetup(skip: boolean): Promise<void> {
  await invoke("debug_skip_setup", { skip })
}

/** Forget the app's data and start setup over: the page server restarts on the empty folder. */
export async function resetData(): Promise<void> {
  await invoke("debug_reset_data")
}
