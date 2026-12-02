import { keepPreviousData, useQuery } from "@tanstack/react-query"
import { useEffect, useRef, useState } from "react"

import { Avatar, EmptyState, SearchField, SourcePills, Spinner } from "@/components/shared"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog"
import { fetchPeoplePage } from "@/lib/api/people"
import { toChannels } from "@/lib/channels"
import { LOGBOOK } from "@/lib/people/copy"

// The channels a logbook is built from (logbook_sources.py): someone with none of them has nothing to save.
const MESSAGE_CHANNELS = new Set(["gmail", "imessage", "whatsapp"])
const SHOWN = 20
// Open and Add (and the page's Add), one width so they line up and never resize.
const ROW_BUTTON = "w-16 shrink-0"
// Typing settles this long before the list asks again.
const TYPING_MS = 200

/** The Logbook page's Add: a person searched by name from People, then Add builds their logbook.
 *  Someone who already has one opens it instead. */
export function AddLogbook({
  saved,
  building,
  onAdd,
  onOpen,
}: {
  // People parent id -> their saved entry's slug.
  saved: ReadonlyMap<string, string>
  building: boolean
  onAdd: (parentId: string) => void
  onOpen: (slug: string) => void
}) {
  const [open, setOpen] = useState(false)
  const search = useRef<HTMLInputElement>(null)
  const [text, setText] = useState("")
  const [name, setName] = useState("")
  useEffect(() => {
    const timer = setTimeout(() => setName(text.trim()), TYPING_MS)
    return () => clearTimeout(timer)
  }, [text])

  const people = useQuery({
    queryKey: ["logbook-add", name],
    queryFn: ({ signal }) =>
      fetchPeoplePage(new URLSearchParams({ tab: "all", q: name }).toString(), 0, 100, signal),
    enabled: open && name.length > 0,
    placeholderData: keepPreviousData,
  })
  const rows = (people.data?.rows ?? [])
    .filter((person) => person.channels.some((channel) => MESSAGE_CHANNELS.has(channel)))
    .slice(0, SHOWN)
  const close = (next: boolean) => {
    setOpen(next)
    if (!next) setText("")
  }

  let body
  if (!name) body = null
  else if (people.error) body = <EmptyState className="my-4">{people.error.message}</EmptyState>
  else if (!people.data) body = null
  else if (!rows.length)
    body = <EmptyState className="my-4">{`No one with messages matched ${name}.`}</EmptyState>
  else {
    body = (
      <ul className="m-0 flex max-h-[320px] list-none flex-col overflow-y-auto p-0" aria-label="People">
        {rows.map((person) => {
          const slug = saved.get(person.parent_id)
          return (
            <li
              key={person.parent_id}
              data-add-person={person.parent_id}
              className="flex items-center gap-2.5 border-t border-line py-2 first:border-t-0"
            >
              <Avatar name={person.name} src={person.avatar_url || null} />
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="truncate text-[13px] font-semibold">{person.name}</span>
                <span className="truncate text-xs text-muted-foreground">
                  {[person.title, person.company].filter(Boolean).join(" · ")}
                </span>
              </span>
              <SourcePills
                channels={toChannels(person.channels.filter((channel) => MESSAGE_CHANNELS.has(channel)))}
              />
              {slug ? (
                <Button
                  className={ROW_BUTTON}
                  onClick={() => {
                    close(false)
                    onOpen(slug)
                  }}
                >
                  Open
                </Button>
              ) : (
                <Button
                  className={ROW_BUTTON}
                  variant="primary"
                  disabled={building}
                  onClick={() => {
                    close(false)
                    onAdd(person.parent_id)
                  }}
                >
                  Add
                </Button>
              )}
            </li>
          )
        })}
      </ul>
    )
  }

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogTrigger asChild>
        {/* While a build runs the button keeps its size: a spinner in place of the word. */}
        <Button
          className={ROW_BUTTON}
          disabled={building}
          aria-label={building ? LOGBOOK.building : undefined}
        >
          {building ? <Spinner /> : "Add"}
        </Button>
      </DialogTrigger>
      <DialogContent
        className="w-[min(520px,calc(100%-32px))] gap-4 p-6"
        onOpenAutoFocus={(event) => {
          event.preventDefault()
          search.current?.focus()
        }}
      >
        <DialogHeader>
          <DialogTitle className="text-base font-semibold">Add a logbook</DialogTitle>
          <DialogDescription className="text-[13px]">{LOGBOOK.explainer}</DialogDescription>
        </DialogHeader>
        <SearchField
          ref={search}
          placeholder="Search people by name"
          aria-label="Search people by name"
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        {body}
      </DialogContent>
    </Dialog>
  )
}
