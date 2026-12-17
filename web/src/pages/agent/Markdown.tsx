import { Fragment, type ReactNode } from "react"

import { DataTable } from "@/components/shared/DataTable"
import { parseArtifactPath } from "@/lib/agent/artifacts"
import { blocks, type Block } from "@/lib/agent/markdown"

// Codex's replies are Markdown. This renders lib/agent/markdown's blocks, with inline code, bold
// and links, as elements, never as HTML.

const INLINE = /(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\([^)\s]+\))/g
const LINK = /^\[([^\]]+)\]\(([^)\s]+)\)$/

function Inline({ text, onOpenArtifact }: { text: string; onOpenArtifact?: (path: string) => void }) {
  return (
    <>
      {text.split(INLINE).map((part, index) => {
        const key = `${index}:${part}`
        if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
          const inner = part.slice(1, -1)
          const artifactPath = onOpenArtifact ? parseArtifactPath(inner) : null
          if (artifactPath && onOpenArtifact) {
            return (
              <button
                key={key}
                type="button"
                onClick={() => onOpenArtifact(artifactPath)}
                title={`Preview ${artifactPath}`}
                className="inline cursor-pointer break-all rounded border border-line bg-secondary px-1.5 py-px text-left font-mono text-[12px] text-info transition-colors duration-fast hover:border-info/50 hover:bg-surface-2 hover:underline"
              >
                {inner}
              </button>
            )
          }
          return (
            <code
              key={key}
              className="rounded bg-secondary px-1.5 py-px font-mono text-[12px] text-foreground"
            >
              {inner}
            </code>
          )
        }
        if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
          return (
            <strong key={key} className="font-semibold">
              {part.slice(2, -2)}
            </strong>
          )
        }
        const link = LINK.exec(part)
        if (link) {
          const href = link[2] ?? ""
          const label = link[1] ?? href
          const artifactPath = onOpenArtifact ? parseArtifactPath(href) : null
          if (artifactPath && onOpenArtifact) {
            return (
              <button
                key={key}
                type="button"
                onClick={() => onOpenArtifact(artifactPath)}
                title={`Preview ${artifactPath}`}
                className="inline cursor-pointer border-0 bg-transparent p-0 text-left text-info no-underline hover:underline"
              >
                {label}
              </button>
            )
          }
          const safeExternal =
            href.startsWith("https://") || href.startsWith("http://") || href.startsWith("mailto:")
          if (!safeExternal) {
            return <Fragment key={key}>{label}</Fragment>
          }
          return (
            <a
              key={key}
              href={href}
              target="_blank"
              rel="noreferrer"
              className="text-info no-underline hover:underline"
            >
              {label}
            </a>
          )
        }
        return <Fragment key={key}>{part}</Fragment>
      })}
    </>
  )
}

function render(block: Block, key: number, onOpenArtifact?: (path: string) => void): ReactNode {
  switch (block.kind) {
    case "heading":
      return (
        <h3 key={key} className="m-0 mt-1 text-base font-semibold">
          <Inline text={block.text} onOpenArtifact={onOpenArtifact} />
        </h3>
      )
    case "code":
      return (
        <pre
          key={key}
          className="m-0 overflow-x-auto rounded-[var(--radius-s)] border border-line bg-background px-3 py-2.5 font-mono text-[12px] leading-[1.55] text-foreground"
        >
          {block.text}
        </pre>
      )
    case "list": {
      const List = block.ordered ? "ol" : "ul"
      return (
        <List
          key={key}
          className={`m-0 flex flex-col gap-1 pl-5 ${block.ordered ? "list-decimal" : "list-disc"} marker:text-faint`}
        >
          {block.items.map((item, index) => (
            <li key={`${index}:${item}`} className="pl-1">
              <Inline text={item} onOpenArtifact={onOpenArtifact} />
            </li>
          ))}
        </List>
      )
    }
    case "table":
      return (
        <DataTable
          key={key}
          head={block.head}
          rows={block.rows}
          cell={(text) => <Inline text={text} onOpenArtifact={onOpenArtifact} />}
        />
      )
    case "paragraph":
      return (
        <p key={key} className="m-0 whitespace-pre-wrap">
          <Inline text={block.text} onOpenArtifact={onOpenArtifact} />
        </p>
      )
  }
}

export function Markdown({
  text,
  onOpenArtifact,
}: {
  text: string
  onOpenArtifact?: (path: string) => void
}) {
  return (
    <div className="flex flex-col gap-3 leading-[1.65]">
      {blocks(text).map((block, index) => render(block, index, onOpenArtifact))}
    </div>
  )
}
