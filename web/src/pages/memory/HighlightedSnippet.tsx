import type { ReactNode } from "react"

function unescapeEntities(text: string): string {
  return text
    .replace(/&quot;/g, '"')
    .replace(/&#x27;/g, "'")
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&")
}

/**
 * Render an escaped snippet containing `<mark>...</mark>` into React elements without
 * using dangerouslySetInnerHTML.
 */
export function HighlightedSnippet({ html }: { html: string }) {
  if (!html) return null
  const nodes: ReactNode[] = []
  const pattern = /<mark>(.*?)<\/mark>/g
  let lastIndex = 0
  let key = 0
  for (const match of html.matchAll(pattern)) {
    const start = match.index
    if (start > lastIndex) {
      nodes.push(<span key={key}>{unescapeEntities(html.slice(lastIndex, start))}</span>)
      key += 1
    }
    nodes.push(
      <mark key={key} className="rounded-[2px] bg-amber-200/70 px-0.5 text-foreground dark:bg-amber-400/25">
        {unescapeEntities(match[1] ?? "")}
      </mark>,
    )
    key += 1
    lastIndex = start + match[0].length
  }
  if (lastIndex < html.length) {
    nodes.push(<span key={key}>{unescapeEntities(html.slice(lastIndex))}</span>)
  }
  return <>{nodes}</>
}
