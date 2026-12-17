// The search a chat is about: its run folder appears in the commands Codex ran
// (`--ledger .powerpacks/search/<slug>/pipeline.ledger.json` for a quick search,
// `.powerpacks/deep-search/<run>` for a deep one) or in the first message of a chat opened from a
// saved search. Quick searches are saved under the same name as one-pond runs.

import { preparedSearch } from "@/lib/agent/preparedSearch"
import type { Entry } from "@/types/agent"

const RUN_DIR = /\.powerpacks\/(?:deep-)?search\/([A-Za-z0-9._-]+)/g
const PREPARE_OR_DECISION = /\bsearch_network_pipeline\.py['"]?\s+prepare\b|\/decision\.json\b/

function entryRuns(entry: Entry): string[] {
  if (entry.kind === "user") {
    return [...entry.text.matchAll(RUN_DIR)].map((match) => match[1] ?? "")
  }
  if (entry.kind !== "command") return []
  // A prepare command prints the actual folder it allocated (which differs from --output-dir when
  // that folder already ran). Never let a prepare or decision.json command pull up an older run
  // from a colliding --output-dir argument.
  const prepared = preparedSearch(entry)
  if (prepared !== null) return prepared.run ? [prepared.run] : []
  if (PREPARE_OR_DECISION.test(entry.command)) return []
  return [...entry.command.matchAll(RUN_DIR)].map((match) => match[1] ?? "")
}

/** The chat's newest run that the catalog lists, or null. */
export function chatRun(entries: readonly Entry[], listed: ReadonlySet<string>): string | null {
  const named = entries.flatMap(entryRuns)
  return named.filter((runId) => listed.has(runId)).at(-1) ?? null
}
