import {
  BookOpen,
  Brain,
  CheckCircle2,
  Mail,
  MessageCircle,
  MessageSquare,
  Search,
  ShieldCheck,
  Users,
} from "lucide-react"

import { Button } from "@/components/ui/button"
import type { MemorySources } from "@/types/memory"

import { formatCount, formatDuration } from "./format"

interface MemoryFirstRunProps {
  sources: MemorySources
  error: string | null
  starting: boolean
  onBuild: () => void
}

const CAPABILITIES = [
  {
    icon: Users,
    title: "Unified People & Dossiers",
    description:
      "Merges aliases, relationship layers (family, investors, LPs, founders), warmth, and dossier facts into one entity graph.",
  },
  {
    icon: MessageSquare,
    title: "Real Conversations, Low Noise",
    description:
      "Indexes Gmail, WhatsApp, and iMessage threads locally while automatically filtering out newsletters, receipts, and bulk blasts.",
  },
  {
    icon: Search,
    title: "Instant Local Hybrid Search",
    description:
      "Sub-50ms ranked search with highlighted matches and on-demand verbatim drill-down straight from your local stores.",
  },
] as const

export function MemoryFirstRun({ sources, error, starting, onBuild }: MemoryFirstRunProps) {
  const anySource =
    sources.deep_context.available ||
    sources.gmail.available ||
    sources.whatsapp.available ||
    sources.imessage.available

  return (
    <div className="flex flex-col gap-6">
      <section className="rounded-lg border border-border bg-card p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex max-w-[640px] flex-col gap-2">
            <div className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
              <Brain className="size-4 text-primary" />
              <span>Local Personal Memory</span>
              <span className="inline-flex items-center gap-1 rounded-full bg-secondary px-2 py-0.5 text-[11px] font-medium text-foreground">
                <ShieldCheck className="size-3" />
                100% local · $0 LLM cost
              </span>
            </div>
            <h2 className="m-0 text-xl font-semibold tracking-tight text-foreground">
              Build Memory for the first time
            </h2>
            <p className="m-0 text-sm leading-relaxed text-muted-foreground">
              Powerpacks Memory builds a fast, searchable local index over your people, dossiers, and real
              conversations across Gmail, WhatsApp, and iMessage. Nothing is indexed until you click Build
              Memory, and everything stays on this Mac.
            </p>
          </div>
          <div className="flex flex-col items-end gap-1.5">
            <Button
              type="button"
              variant="primary"
              size="lg"
              disabled={starting || !anySource}
              onClick={onBuild}
            >
              <Brain className="size-4" />
              {starting ? "Starting…" : "Build Memory"}
            </Button>
            <span className="text-[11px] text-muted-foreground">
              Estimated build time: {formatDuration(sources.estimated_seconds)}
            </span>
          </div>
        </div>

        {error && (
          <div
            role="alert"
            className="mt-4 rounded-md border border-bad/40 bg-bad-soft px-3.5 py-2.5 text-xs text-bad"
          >
            {error}
          </div>
        )}

        <div className="mt-6 grid grid-cols-1 gap-3 md:grid-cols-3">
          {CAPABILITIES.map(({ icon: Icon, title, description }) => (
            <div key={title} className="rounded-md border border-line bg-surface-1 p-4">
              <div className="mb-2 flex items-center gap-2 text-xs font-semibold text-foreground">
                <Icon className="size-4 text-primary" />
                <span>{title}</span>
              </div>
              <p className="m-0 text-xs leading-relaxed text-muted-foreground">{description}</p>
            </div>
          ))}
        </div>
      </section>

      <section aria-labelledby="detected-sources-heading" className="flex flex-col gap-3">
        <div className="flex items-center justify-between">
          <h3 id="detected-sources-heading" className="m-0 text-sm font-semibold text-foreground">
            Detected on your Mac
          </h3>
          <span className="text-xs text-muted-foreground">Read-only probe · no files created yet</span>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <SourceCard
            icon={Users}
            name="People & Dossiers"
            available={sources.deep_context.available}
            primary={
              sources.deep_context.available
                ? `${formatCount(sources.deep_context.people)} people`
                : "Not imported yet"
            }
            detail={
              sources.deep_context.available
                ? `${formatCount(sources.deep_context.facts)} dossiers · ${formatCount(sources.deep_context.labels)} labeled`
                : "Run Deep Context to populate people"
            }
          />
          <SourceCard
            icon={Mail}
            name="Gmail"
            available={sources.gmail.available}
            primary={
              sources.gmail.available ? `${formatCount(sources.gmail.messages)} messages` : "Not synced"
            }
            detail={
              sources.gmail.available
                ? `${formatCount(sources.gmail.conversations)} conversations in msgvault`
                : "Connect Gmail in Accounts to include email"
            }
          />
          <SourceCard
            icon={MessageCircle}
            name="WhatsApp"
            available={sources.whatsapp.available}
            primary={
              sources.whatsapp.available ? `${formatCount(sources.whatsapp.messages)} messages` : "Not synced"
            }
            detail={
              sources.whatsapp.available
                ? `${formatCount(sources.whatsapp.chats)} chats in wacli`
                : "Connect WhatsApp in Accounts to include chats"
            }
          />
          <SourceCard
            icon={MessageSquare}
            name="iMessage"
            available={sources.imessage.available}
            primary={
              sources.imessage.available
                ? `${formatCount(sources.imessage.messages)} messages`
                : sources.imessage.permission_needed
                  ? "Full Disk Access needed"
                  : "Not found"
            }
            detail={
              sources.imessage.available
                ? `${formatCount(sources.imessage.chats)} chats on this Mac`
                : sources.imessage.permission_needed
                  ? "Skipped automatically unless Full Disk Access is granted"
                  : "No local Messages archive detected"
            }
          />
          <SourceCard
            icon={BookOpen}
            name="Logbooks"
            available={sources.logbook.available}
            primary={
              sources.logbook.available
                ? `${formatCount(sources.logbook.entries)} saved logbooks`
                : "None saved"
            }
            detail={
              sources.logbook.available ? "Linked directly to matching people" : "Optional verbatim archives"
            }
          />
        </div>
      </section>
    </div>
  )
}

function SourceCard({
  icon: Icon,
  name,
  available,
  primary,
  detail,
}: {
  icon: typeof Users
  name: string
  available: boolean
  primary: string
  detail: string
}) {
  return (
    <div className="flex flex-col gap-1.5 rounded-md border border-border bg-card p-4">
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-xs font-semibold text-foreground">
          <Icon className="size-4 text-muted-foreground" />
          <span>{name}</span>
        </div>
        {available ? (
          <span className="inline-flex items-center gap-1 text-[11px] font-medium text-ok">
            <CheckCircle2 className="size-3.5" />
            Ready
          </span>
        ) : (
          <span className="text-[11px] text-muted-foreground">Optional</span>
        )}
      </div>
      <div className="text-sm font-semibold text-foreground">{primary}</div>
      <div className="text-xs text-muted-foreground">{detail}</div>
    </div>
  )
}
