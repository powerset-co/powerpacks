import { useQuery } from "@tanstack/react-query"
import {
  ArrowLeft,
  Check,
  Copy,
  Download,
  FileCode2,
  FileSpreadsheet,
  FileText,
  Search,
  X,
} from "lucide-react"
import { Fragment, useEffect, useMemo, useState, type ReactNode } from "react"

import { DataTable, EmptyState, Spinner } from "@/components/shared"
import { Button } from "@/components/ui/button"
import { formatBytes } from "@/lib/agent/artifacts"
import {
  artifactKey,
  downloadArtifact,
  fetchArtifactPreview,
  type ArtifactPreview,
  type ArtifactSheet,
} from "@/lib/api/artifacts"
import { errorText } from "@/lib/api/http"
import { cn } from "@/lib/utils"

import { Markdown } from "./Markdown"

const URL_RE = /(https?:\/\/[^\s|<>)\]]+)/g

function renderCell(text: string): ReactNode {
  if (!text.includes("http://") && !text.includes("https://")) return text
  return (
    <>
      {text.split(URL_RE).map((part, index) =>
        part.startsWith("http://") || part.startsWith("https://") ? (
          <a
            key={`${index}:${part}`}
            href={part}
            target="_blank"
            rel="noreferrer"
            className="text-info no-underline hover:underline"
          >
            {part.length > 48 ? `${part.slice(0, 45)}…` : part}
          </a>
        ) : (
          <Fragment key={`${index}:${part}`}>{part}</Fragment>
        ),
      )}
    </>
  )
}

export function ArtifactTypeIcon({
  ext,
  className = "size-4 shrink-0",
}: {
  ext: string
  className?: string
}) {
  if (ext === "csv" || ext === "tsv" || ext === "xlsx") return <FileSpreadsheet className={className} />
  if (ext === "json" || ext === "jsonl" || ext === "yaml" || ext === "yml")
    return <FileCode2 className={className} />
  return <FileText className={className} />
}

function TablePreview({
  sheets,
  activeSheet,
  onSelectSheet,
  filter,
  onFilterChange,
  onDownload,
}: {
  sheets: ArtifactSheet[]
  activeSheet: number
  onSelectSheet: (index: number) => void
  filter: string
  onFilterChange: (value: string) => void
  onDownload: () => void
}) {
  const sheet = sheets[activeSheet] ?? sheets[0]
  const filteredRows = useMemo(() => {
    if (!sheet) return []
    const needle = filter.trim().toLowerCase()
    if (!needle) return sheet.rows
    return sheet.rows.filter((row) => row.some((cell) => cell.toLowerCase().includes(needle)))
  }, [sheet, filter])

  if (!sheet) return <EmptyState>This file has no rows.</EmptyState>

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
      {sheets.length > 1 ? (
        <div
          role="tablist"
          aria-label="Workbook sheets"
          className="flex shrink-0 items-center gap-1 overflow-x-auto border-b border-line bg-card px-3 py-1.5"
        >
          {sheets.map((item, idx) => (
            <button
              key={item.name}
              type="button"
              role="tab"
              aria-selected={idx === activeSheet}
              onClick={() => onSelectSheet(idx)}
              className={cn(
                "cursor-pointer whitespace-nowrap rounded-[var(--radius-s)] border px-2.5 py-1 text-xs transition-colors duration-fast",
                idx === activeSheet
                  ? "border-line bg-surface-2 font-medium text-foreground"
                  : "border-transparent bg-transparent text-muted-foreground hover:bg-surface-2/60 hover:text-foreground",
              )}
            >
              {item.name}
              <span className="ml-1.5 text-[11px] tabular-nums text-faint">
                {item.total_rows.toLocaleString()}
              </span>
            </button>
          ))}
        </div>
      ) : null}

      <div className="flex shrink-0 items-center gap-2 border-b border-line bg-background px-3 py-2">
        <div className="relative flex flex-1 items-center">
          <Search className="pointer-events-none absolute left-2.5 size-3.5 text-faint" />
          <input
            type="search"
            value={filter}
            onChange={(event) => onFilterChange(event.target.value)}
            placeholder="Filter rows…"
            aria-label="Filter table rows"
            className="h-7 w-full rounded-[var(--radius-s)] border border-line bg-card pl-8 pr-2.5 text-xs text-foreground placeholder:text-faint focus:border-foreground/40 focus:outline-none"
          />
        </div>
        <span className="shrink-0 text-[11px] tabular-nums text-muted-foreground">
          {filter.trim()
            ? sheet.truncated
              ? `${filteredRows.length.toLocaleString()} of first ${sheet.rows.length.toLocaleString()} rows`
              : `${filteredRows.length.toLocaleString()} of ${sheet.total_rows.toLocaleString()} rows`
            : `${sheet.total_rows.toLocaleString()} ${sheet.total_rows === 1 ? "row" : "rows"}`}
        </span>
      </div>

      {sheet.truncated ? (
        <div className="flex shrink-0 items-center justify-between gap-2 border-b border-line bg-surface-2 px-3 py-1.5 text-[11px] text-muted-foreground">
          <span>
            Showing first {sheet.rows.length.toLocaleString()} of {sheet.total_rows.toLocaleString()} rows.
          </span>
          <button
            type="button"
            onClick={onDownload}
            className="cursor-pointer border-0 bg-transparent p-0 font-medium text-foreground underline"
          >
            Download full file
          </button>
        </div>
      ) : null}

      <div className="min-h-0 min-w-0 flex-1 overflow-auto p-3">
        {sheet.head.length === 0 ? (
          <EmptyState>Empty sheet.</EmptyState>
        ) : (
          <DataTable
            head={sheet.head}
            rows={filteredRows}
            cell={renderCell}
            maxHeight="calc(100vh - 14rem)"
          />
        )}
      </div>
    </div>
  )
}

function copyTextFor(data: ArtifactPreview, activeSheet: number): string {
  if (data.kind === "table") {
    const sheet = data.sheets?.[activeSheet] ?? data.sheets?.[0]
    if (!sheet) return ""
    return [sheet.head, ...sheet.rows]
      .map((row) => row.map((cell) => cell.replace(/\t|\n/g, " ")).join("\t"))
      .join("\n")
  }
  return data.text ?? ""
}

export function ArtifactPane({
  path,
  onClose,
  onOpenArtifact,
  onBackToSearch,
}: {
  path: string
  onClose: () => void
  onOpenArtifact: (nextPath: string) => void
  onBackToSearch?: () => void
}) {
  const query = useQuery({
    queryKey: artifactKey(path),
    queryFn: ({ signal }) => fetchArtifactPreview(path, signal),
    staleTime: 0,
    refetchOnMount: "always",
  })
  const [activeSheet, setActiveSheet] = useState(0)
  const [filter, setFilter] = useState("")
  const [mdMode, setMdMode] = useState<"preview" | "raw">("preview")
  const [copied, setCopied] = useState(false)
  const [downloading, setDownloading] = useState(false)
  const [saved, setSaved] = useState(false)
  const [downloadError, setDownloadError] = useState<string | null>(null)

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return
      const target = event.target
      if (
        target instanceof HTMLElement &&
        (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable)
      ) {
        return
      }
      onClose()
    }
    window.addEventListener("keydown", onKeyDown)
    return () => window.removeEventListener("keydown", onKeyDown)
  }, [onClose])

  const data = query.data
  const name = data?.name ?? path.split("/").at(-1) ?? path
  const ext = (data?.ext ?? name.split(".").at(-1) ?? "").toLowerCase()

  const handleCopy = () => {
    if (!data) return
    const text = copyTextFor(data, activeSheet)
    void navigator.clipboard.writeText(text).then(() => {
      setCopied(true)
      setTimeout(() => setCopied(false), 1500)
    })
  }

  const handleDownload = () => {
    setDownloading(true)
    setDownloadError(null)
    void downloadArtifact(data?.path ?? path, name)
      .then((result) => {
        if (result.saved) {
          setSaved(true)
          setTimeout(() => setSaved(false), 1800)
        }
      })
      .catch((error: unknown) => setDownloadError(errorText(error)))
      .finally(() => setDownloading(false))
  }

  return (
    <section
      aria-label={`Artifact preview: ${name}`}
      className="flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-background"
    >
      <header className="flex shrink-0 items-center gap-2 border-b border-line bg-card px-3 py-2.5">
        {onBackToSearch ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={onBackToSearch}
            className="h-7 gap-1 px-2 text-xs text-muted-foreground"
            title="Back to search results"
          >
            <ArrowLeft className="size-3.5" />
            Search
          </Button>
        ) : null}

        <ArtifactTypeIcon ext={ext} className="size-4 shrink-0 text-muted-foreground" />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h3 className="m-0 truncate text-[13px] font-semibold text-foreground" title={path}>
              {name}
            </h3>
            {ext ? (
              <span className="shrink-0 rounded bg-surface-2 px-1.5 py-0.5 font-mono text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
                {ext}
              </span>
            ) : null}
          </div>
          <p className="m-0 truncate font-mono text-[11px] text-faint">
            {data ? `${formatBytes(data.size_bytes)} · ${data.path}` : path}
          </p>
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {data?.kind === "markdown" ? (
            <div className="mr-1 flex rounded-[var(--radius-s)] border border-line bg-background p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => setMdMode("preview")}
                className={cn(
                  "cursor-pointer rounded-[3px] border-0 px-2 py-0.5",
                  mdMode === "preview"
                    ? "bg-surface-2 font-medium text-foreground"
                    : "bg-transparent text-muted-foreground hover:text-foreground",
                )}
              >
                Preview
              </button>
              <button
                type="button"
                onClick={() => setMdMode("raw")}
                className={cn(
                  "cursor-pointer rounded-[3px] border-0 px-2 py-0.5",
                  mdMode === "raw"
                    ? "bg-surface-2 font-medium text-foreground"
                    : "bg-transparent text-muted-foreground hover:text-foreground",
                )}
              >
                Raw
              </button>
            </div>
          ) : null}

          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={handleCopy}
            disabled={!data}
            className="h-7 gap-1 px-2 text-xs text-muted-foreground"
            title={data?.kind === "table" ? "Copy sheet as tab-separated" : "Copy file contents"}
          >
            {copied ? <Check className="size-3.5 text-ok" /> : <Copy className="size-3.5" />}
            {copied ? "Copied" : "Copy"}
          </Button>

          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={handleDownload}
            disabled={downloading}
            className="h-7 gap-1.5 px-2.5 text-xs"
          >
            {saved ? <Check className="size-3.5 text-ok" /> : <Download className="size-3.5" />}
            {downloading ? "Saving…" : saved ? "Saved" : "Download"}
          </Button>

          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={onClose}
            aria-label="Close preview"
            className="size-7 text-muted-foreground"
          >
            <X className="size-4" />
          </Button>
        </div>
      </header>

      {downloadError ? (
        <p role="alert" className="m-0 border-b border-line bg-bad-soft px-3 py-1.5 text-xs text-bad">
          Download failed: {downloadError}
        </p>
      ) : null}

      {query.isPending ? (
        <div className="flex flex-1 items-center justify-center gap-2 text-xs text-muted-foreground">
          <Spinner />
          Loading preview…
        </div>
      ) : query.isError ? (
        <div className="p-4">
          <p
            role="alert"
            className="m-0 rounded-[var(--radius-m)] bg-bad-soft px-3.5 py-2.5 text-xs text-bad"
          >
            {errorText(query.error)}
          </p>
        </div>
      ) : data === undefined ? (
        <EmptyState>Couldn&apos;t load file preview.</EmptyState>
      ) : data.kind === "table" ? (
        <TablePreview
          sheets={data.sheets ?? []}
          activeSheet={activeSheet}
          onSelectSheet={setActiveSheet}
          filter={filter}
          onFilterChange={setFilter}
          onDownload={handleDownload}
        />
      ) : data.kind === "markdown" && mdMode === "preview" ? (
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4 text-[14px]">
          {data.truncated ? (
            <p className="mb-3 rounded-[var(--radius-s)] bg-surface-2 px-3 py-1.5 text-xs text-muted-foreground">
              Preview truncated at 512 KB. Use Download for the complete document.
            </p>
          ) : null}
          <Markdown text={data.text ?? ""} onOpenArtifact={onOpenArtifact} />
        </div>
      ) : (
        <div className="min-h-0 min-w-0 flex-1 overflow-auto p-3">
          {data.truncated ? (
            <p className="mb-2 rounded-[var(--radius-s)] bg-surface-2 px-3 py-1.5 text-xs text-muted-foreground">
              Preview truncated at 512 KB. Use Download for the full file.
            </p>
          ) : null}
          <pre className="m-0 whitespace-pre-wrap break-words rounded-[var(--radius-s)] border border-line bg-card p-3.5 font-mono text-[12px] leading-[1.6] text-foreground">
            {data.text ?? ""}
          </pre>
        </div>
      )}
    </section>
  )
}
