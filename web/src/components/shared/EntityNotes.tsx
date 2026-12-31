import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { CloudOff, Lock, Maximize2, Pencil, RefreshCw, Search, Trash2, Users } from "lucide-react"
import { type FormEvent, type KeyboardEvent, useMemo, useState } from "react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { body, errorText, failure } from "@/lib/api/http"
import { cn } from "@/lib/utils"

import { WarmthBar } from "./WarmthBar"

export const INITIAL_VISIBLE_NOTES = 3
export const LOAD_MORE_NOTES_STEP = 10
export const MAX_NOTE_BODY_LENGTH = 10_000
export const CHAR_COUNTER_THRESHOLD = 8_000
const CLAMP_CHAR_THRESHOLD = 240
const CLAMP_LINE_THRESHOLD = 4

export type EntityNoteType = "person" | "company"
export type EntityNoteVisibility = "local" | "set"
export type EntityNoteSyncState = "local" | "pending_upsert" | "pending_delete" | "synced"
export type EntityNotesSyncStatus = "local" | "synced" | "pending" | "offline"
type ModalVisibilityFilter = "all" | "workspace" | "local"
type NoteSortMode = "warmest" | "newest"

export interface AuthorWarmthEntry {
  operator_id?: string | null
  operator_name?: string | null
  emails?: readonly string[]
  warmth: number | null
}

export interface EntityNote {
  id: string
  entity_type: EntityNoteType
  entity_id: string
  body: string
  visibility: EntityNoteVisibility
  local_only: boolean
  scope: string
  set_id: string | null
  author_id: string | null
  author_name: string | null
  author_email: string | null
  can_edit: boolean
  created_at: string
  updated_at: string
  sync_state?: EntityNoteSyncState
  sync_error?: string | null
}

export interface EntityNotesProps {
  entityType: EntityNoteType
  entityId: string
  /** Optional display name for the person/company, shown in the "View all" modal title. */
  entityName?: string
  /** "local" or a Powerset workspace id. */
  scope: string
  /** Operator warmth scores for this person/company, used to rank notes warmest-first. */
  authorWarmth?: readonly AuthorWarmthEntry[]
  /** Number of notes shown before collapsing the rest behind a "Show X more" button. */
  initialVisibleCount?: number
  className?: string
}

interface NotesListResponse {
  notes: EntityNote[]
  sync_status?: EntityNotesSyncStatus
  sync_error?: string | null
  pending_sync_count?: number
}

interface NoteResponse {
  note: EntityNote
}

interface DeleteNoteResponse {
  ok: boolean
  id: string
}

async function fetchEntityNotes(
  entityType: EntityNoteType,
  entityId: string,
  scope: string,
  signal?: AbortSignal,
): Promise<NotesListResponse> {
  const params = new URLSearchParams({
    entity_type: entityType,
    entity_id: entityId,
    scope,
  })
  const response = await fetch(`/api/notes?${params.toString()}`, { signal })
  if (!response.ok) throw await failure(response, "Couldn't load notes.")
  const payload = await body<NotesListResponse>(response)
  return {
    notes: payload.notes,
    sync_status: payload.sync_status,
    sync_error: payload.sync_error ?? null,
    pending_sync_count: payload.pending_sync_count,
  }
}

async function createEntityNote(request: {
  entity_type: EntityNoteType
  entity_id: string
  body: string
  scope: string
  local_only: boolean
}): Promise<EntityNote> {
  const response = await fetch("/api/notes", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  })
  if (!response.ok) throw await failure(response, "Couldn't save note.")
  const payload = await body<NoteResponse>(response)
  return payload.note
}

async function updateEntityNote(request: {
  id: string
  body: string
  scope: string
  local_only: boolean
}): Promise<EntityNote> {
  const response = await fetch("/api/notes/update", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  })
  if (!response.ok) throw await failure(response, "Couldn't update note.")
  const payload = await body<NoteResponse>(response)
  return payload.note
}

async function deleteEntityNote(request: {
  id: string
  scope: string
  local_only: boolean
}): Promise<DeleteNoteResponse> {
  const response = await fetch("/api/notes/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(request),
  })
  if (!response.ok) throw await failure(response, "Couldn't delete note.")
  return body<DeleteNoteResponse>(response)
}

function nonEmpty(value: string | null | undefined): string | null {
  const trimmed = value?.trim()
  return trimmed && trimmed.length > 0 ? trimmed : null
}

function formatNoteTime(iso: string): string {
  const trimmed = iso.trim()
  if (!trimmed) return ""
  const parsed = new Date(trimmed)
  if (Number.isNaN(parsed.getTime())) return trimmed
  return parsed.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  })
}

function isSubmitShortcut(event: KeyboardEvent<HTMLTextAreaElement>): boolean {
  return event.key === "Enter" && (event.metaKey || event.ctrlKey)
}

function isLongNoteBody(text: string): boolean {
  return text.length > CLAMP_CHAR_THRESHOLD || text.split("\n").length > CLAMP_LINE_THRESHOLD
}

function normalizeKey(value: string | null | undefined): string | null {
  const trimmed = value?.trim().toLowerCase()
  return trimmed && trimmed.length > 0 ? trimmed : null
}

interface RankedNote {
  note: EntityNote
  warmth: number | null
}

function resolveAuthorWarmth(
  note: EntityNote,
  authorWarmth: readonly AuthorWarmthEntry[] | undefined,
): number | null {
  if (!authorWarmth || authorWarmth.length === 0) return null
  const noteAuthorId = nonEmpty(note.author_id)
  const noteAuthorEmail = normalizeKey(note.author_email)
  const noteAuthorName = normalizeKey(note.author_name)
  if (!noteAuthorId && !noteAuthorEmail && !noteAuthorName) return null

  let best: number | null = null
  for (const entry of authorWarmth) {
    if (typeof entry.warmth !== "number" || Number.isNaN(entry.warmth)) continue
    const matchesId = Boolean(noteAuthorId && entry.operator_id && entry.operator_id === noteAuthorId)
    const matchesName = Boolean(noteAuthorName && normalizeKey(entry.operator_name) === noteAuthorName)
    const matchesEmail = Boolean(
      noteAuthorEmail && entry.emails?.some((candidate) => normalizeKey(candidate) === noteAuthorEmail),
    )
    if (!matchesId && !matchesName && !matchesEmail) continue
    best = best === null ? entry.warmth : Math.max(best, entry.warmth)
  }
  return best
}

function compareRecency(a: EntityNote, b: EntityNote): number {
  const createdCmp = b.created_at.localeCompare(a.created_at)
  if (createdCmp !== 0) return createdCmp
  const updatedCmp = b.updated_at.localeCompare(a.updated_at)
  if (updatedCmp !== 0) return updatedCmp
  return b.id.localeCompare(a.id)
}

function sortNotes(
  notes: readonly EntityNote[],
  authorWarmth: readonly AuthorWarmthEntry[] | undefined,
  mode: NoteSortMode = "warmest",
): RankedNote[] {
  const ranked = notes.map((note) => ({
    note,
    warmth: resolveAuthorWarmth(note, authorWarmth),
  }))
  return ranked.sort((a, b) => {
    if (mode === "warmest") {
      const aw = a.warmth ?? -1
      const bw = b.warmth ?? -1
      if (bw !== aw) return bw - aw
    }
    return compareRecency(a.note, b.note)
  })
}

function CharCounter({ length }: { length: number }) {
  if (length < CHAR_COUNTER_THRESHOLD) return null
  const nearLimit = length >= MAX_NOTE_BODY_LENGTH - 200
  return (
    <span
      className={cn("text-[11px] tabular-nums", nearLimit ? "font-medium text-bad" : "text-muted-foreground")}
    >
      {length.toLocaleString()} / {MAX_NOTE_BODY_LENGTH.toLocaleString()}
    </span>
  )
}

interface VisibilityToggleProps {
  localOnly: boolean
  lockedLocal: boolean
  disabled?: boolean
  label: string
  onChange: (localOnly: boolean) => void
}

function VisibilityToggle({ localOnly, lockedLocal, disabled, label, onChange }: VisibilityToggleProps) {
  if (lockedLocal) {
    return (
      <span
        className="inline-flex items-center gap-1.5 rounded-md border border-line bg-background px-2 py-1 text-xs text-muted-foreground select-none"
        title="Only visible on this Mac"
      >
        <Lock className="size-3" aria-hidden="true" />
        <span>Local only</span>
      </span>
    )
  }

  return (
    <div
      role="radiogroup"
      aria-label={label}
      className="inline-flex items-center rounded-md border border-line bg-background p-0.5 text-xs"
    >
      <button
        type="button"
        role="radio"
        aria-checked={!localOnly}
        disabled={disabled}
        onClick={() => onChange(false)}
        className={cn(
          "inline-flex cursor-pointer items-center gap-1.5 rounded-[5px] border-0 px-2 py-1 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-60",
          !localOnly
            ? "bg-info-soft text-info"
            : "bg-transparent text-muted-foreground hover:text-foreground",
        )}
      >
        <Users className="size-3" aria-hidden="true" />
        <span>Workspace</span>
      </button>
      <button
        type="button"
        role="radio"
        aria-checked={localOnly}
        disabled={disabled}
        onClick={() => onChange(true)}
        className={cn(
          "inline-flex cursor-pointer items-center gap-1.5 rounded-[5px] border-0 px-2 py-1 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-60",
          localOnly
            ? "bg-surface-2 text-foreground"
            : "bg-transparent text-muted-foreground hover:text-foreground",
        )}
      >
        <Lock className="size-3" aria-hidden="true" />
        <span>Local only</span>
      </button>
    </div>
  )
}

interface NoteCardProps {
  entry: RankedNote
  isLocalScope: boolean
  clampBody: boolean
  bodyExpanded: boolean
  isEditing: boolean
  editingBody: string
  editingLocalOnly: boolean
  updating: boolean
  deletingAny: boolean
  deletingThis: boolean
  onToggleBodyExpand: (noteId: string) => void
  onStartEdit: (note: EntityNote, isLocal: boolean) => void
  onCancelEdit: () => void
  onChangeEditBody: (value: string) => void
  onChangeEditLocalOnly: (value: boolean) => void
  onSubmitEdit: (note: EntityNote) => void
  onDelete: (note: EntityNote, isLocal: boolean) => void
}

function NoteCard({
  entry,
  isLocalScope,
  clampBody,
  bodyExpanded,
  isEditing,
  editingBody,
  editingLocalOnly,
  updating,
  deletingAny,
  deletingThis,
  onToggleBodyExpand,
  onStartEdit,
  onCancelEdit,
  onChangeEditBody,
  onChangeEditLocalOnly,
  onSubmitEdit,
  onDelete,
}: NoteCardProps) {
  const { note, warmth } = entry
  const isLocal = note.local_only || note.visibility === "local"
  const author = nonEmpty(note.author_name) ?? nonEmpty(note.author_email)
  const timestamp = formatNoteTime(note.updated_at || note.created_at)
  const edited = Boolean(note.updated_at && note.created_at && note.updated_at !== note.created_at)
  const shouldClamp = clampBody && isLongNoteBody(note.body)

  return (
    <li className="flex flex-col gap-2 rounded-md border border-line bg-background p-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
          <Badge variant={isLocal ? "muted" : "info"}>
            {isLocal ? (
              <Lock className="size-3" aria-hidden="true" />
            ) : (
              <Users className="size-3" aria-hidden="true" />
            )}
            <span>{isLocal ? "Local only" : "Workspace"}</span>
          </Badge>
          {!isLocal && note.sync_state === "pending_upsert" ? (
            <Badge variant="muted" title={note.sync_error ?? undefined}>
              <span>Pending sync</span>
            </Badge>
          ) : null}
          {author ? <span className="font-medium text-foreground">{author}</span> : null}
          {warmth !== null ? (
            <span
              className="inline-flex items-center gap-1 tabular-nums text-foreground"
              title={`Author warmth ${warmth.toFixed(1)}`}
            >
              <WarmthBar value={warmth} />
              <span>{warmth.toFixed(1)}</span>
            </span>
          ) : null}
          {timestamp ? (
            <span>
              {timestamp}
              {edited ? " (edited)" : ""}
            </span>
          ) : null}
        </div>
        {note.can_edit && !isEditing ? (
          <div className="flex items-center gap-1">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              aria-label="Edit note"
              disabled={deletingAny}
              onClick={() => onStartEdit(note, isLocal)}
            >
              <Pencil className="size-3" aria-hidden="true" />
              <span>Edit</span>
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              aria-label="Delete note"
              disabled={deletingThis}
              onClick={() => onDelete(note, isLocal)}
            >
              <Trash2 className="size-3" aria-hidden="true" />
              <span>{deletingThis ? "Deleting…" : "Delete"}</span>
            </Button>
          </div>
        ) : null}
      </div>

      {isEditing ? (
        <div className="flex flex-col gap-2">
          <Textarea
            value={editingBody}
            maxLength={MAX_NOTE_BODY_LENGTH}
            onChange={(event) => onChangeEditBody(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Escape") {
                event.preventDefault()
                event.stopPropagation()
                onCancelEdit()
                return
              }
              if (!isSubmitShortcut(event)) return
              event.preventDefault()
              onSubmitEdit(note)
            }}
            rows={3}
            aria-label="Edit note body"
            disabled={updating}
            className="min-h-[60px] resize-y text-[13px]"
          />
          <div className="flex flex-wrap items-center justify-between gap-2">
            <VisibilityToggle
              localOnly={isLocalScope ? true : editingLocalOnly}
              lockedLocal={isLocalScope}
              disabled={updating}
              label="Edit note visibility"
              onChange={onChangeEditLocalOnly}
            />
            <div className="flex items-center gap-2">
              <CharCounter length={editingBody.length} />
              <div className="flex items-center gap-1.5">
                <Button type="button" variant="ghost" size="sm" disabled={updating} onClick={onCancelEdit}>
                  Cancel
                </Button>
                <Button
                  type="button"
                  variant="primary"
                  size="sm"
                  disabled={!editingBody.trim() || updating}
                  onClick={() => onSubmitEdit(note)}
                >
                  {updating ? "Saving…" : "Save"}
                </Button>
              </div>
            </div>
          </div>
        </div>
      ) : (
        <div className="flex flex-col items-start gap-1">
          <p
            className={cn(
              "m-0 w-full whitespace-pre-wrap break-words text-[13px] leading-relaxed text-foreground",
              shouldClamp && !bodyExpanded && "line-clamp-4",
            )}
          >
            {note.body}
          </p>
          {shouldClamp ? (
            <button
              type="button"
              onClick={() => onToggleBodyExpand(note.id)}
              className="cursor-pointer border-0 bg-transparent p-0 text-[11px] font-medium text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
            >
              {bodyExpanded ? "Show less" : "Read more"}
            </button>
          ) : null}
        </div>
      )}
    </li>
  )
}

export function EntityNotes({
  entityType,
  entityId,
  entityName,
  scope,
  authorWarmth,
  initialVisibleCount,
  className,
}: EntityNotesProps) {
  return (
    <EntityNotesContent
      key={`${scope}:${entityType}:${entityId}`}
      entityType={entityType}
      entityId={entityId}
      entityName={entityName}
      scope={scope}
      authorWarmth={authorWarmth}
      initialVisibleCount={initialVisibleCount}
      className={className}
    />
  )
}

function EntityNotesContent({
  entityType,
  entityId,
  entityName,
  scope,
  authorWarmth,
  initialVisibleCount = INITIAL_VISIBLE_NOTES,
  className,
}: EntityNotesProps) {
  const queryClient = useQueryClient()
  const isLocalScope = scope === "local"

  const [draft, setDraft] = useState("")
  const [localOnlyChoice, setLocalOnlyChoice] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editingBody, setEditingBody] = useState("")
  const [editingLocalOnly, setEditingLocalOnly] = useState(false)
  const [visibleCount, setVisibleCount] = useState(initialVisibleCount)
  const [pinnedNoteId, setPinnedNoteId] = useState<string | null>(null)
  const [expandedBodies, setExpandedBodies] = useState<ReadonlySet<string>>(() => new Set())
  const [modalOpen, setModalOpen] = useState(false)
  const [modalSearch, setModalSearch] = useState("")
  const [modalVisibility, setModalVisibility] = useState<ModalVisibilityFilter>("all")
  const [modalSort, setModalSort] = useState<NoteSortMode>("warmest")

  const localOnly = isLocalScope || localOnlyChoice
  const queryKey = ["entity-notes", scope, entityType, entityId] as const

  const notesQuery = useQuery({
    queryKey,
    queryFn: ({ signal }) => fetchEntityNotes(entityType, entityId, scope, signal),
    enabled: Boolean(entityId.trim()),
    retry: false,
  })

  const createMutation = useMutation({
    mutationFn: (text: string) =>
      createEntityNote({
        entity_type: entityType,
        entity_id: entityId,
        body: text,
        scope,
        local_only: localOnly,
      }),
    onSuccess: (created) => {
      setDraft("")
      setPinnedNoteId(created.id)
      queryClient.setQueryData<NotesListResponse>(queryKey, (previous) => ({
        ...previous,
        notes: [created, ...(previous?.notes ?? []).filter((item) => item.id !== created.id)],
      }))
      void queryClient.invalidateQueries({ queryKey })
    },
  })

  const updateMutation = useMutation({
    mutationFn: (note: { id: string; body: string; local_only: boolean }) =>
      updateEntityNote({
        id: note.id,
        body: note.body,
        scope,
        local_only: note.local_only,
      }),
    onSuccess: (updated) => {
      setEditingId(null)
      setEditingBody("")
      setEditingLocalOnly(false)
      queryClient.setQueryData<NotesListResponse>(queryKey, (previous) => ({
        ...previous,
        notes: (previous?.notes ?? []).map((item) => (item.id === updated.id ? updated : item)),
      }))
      void queryClient.invalidateQueries({ queryKey })
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (note: { id: string; local_only: boolean }) =>
      deleteEntityNote({
        id: note.id,
        scope,
        local_only: note.local_only,
      }),
    onSuccess: (_result, variables) => {
      if (editingId === variables.id) {
        setEditingId(null)
        setEditingBody("")
        setEditingLocalOnly(false)
      }
      queryClient.setQueryData<NotesListResponse>(queryKey, (previous) => ({
        ...previous,
        notes: (previous?.notes ?? []).filter((item) => item.id !== variables.id),
      }))
      void queryClient.invalidateQueries({ queryKey })
    },
  })

  const rawNotes = notesQuery.data?.notes
  const rankedNotes = useMemo(
    () => sortNotes(rawNotes ?? [], authorWarmth, "warmest"),
    [rawNotes, authorWarmth],
  )
  const hasWarmthSort = rankedNotes.length > 1 && rankedNotes.some((entry) => entry.warmth !== null)
  const pinnedIndex = pinnedNoteId ? rankedNotes.findIndex((entry) => entry.note.id === pinnedNoteId) : -1
  const effectiveVisibleCount = Math.max(visibleCount, pinnedIndex >= 0 ? pinnedIndex + 1 : visibleCount)
  const visibleNotes = rankedNotes.slice(0, effectiveVisibleCount)
  const remainingCount = Math.max(0, rankedNotes.length - visibleNotes.length)
  const syncStatus = notesQuery.data?.sync_status
  const syncError = notesQuery.data?.sync_error
  const mutationError = createMutation.error ?? updateMutation.error ?? deleteMutation.error

  const modalNotes = useMemo(() => {
    const base = modalSort === "warmest" ? rankedNotes : sortNotes(rawNotes ?? [], authorWarmth, "newest")
    const needle = modalSearch.trim().toLowerCase()
    return base.filter(({ note }) => {
      const isLocal = note.local_only || note.visibility === "local"
      if (modalVisibility === "workspace" && isLocal) return false
      if (modalVisibility === "local" && !isLocal) return false
      if (!needle) return true
      return (
        note.body.toLowerCase().includes(needle) ||
        (note.author_name ?? "").toLowerCase().includes(needle) ||
        (note.author_email ?? "").toLowerCase().includes(needle)
      )
    })
  }, [rankedNotes, rawNotes, authorWarmth, modalSort, modalSearch, modalVisibility])

  const submitDraft = () => {
    const cleaned = draft.trim()
    if (!cleaned || createMutation.isPending) return
    createMutation.mutate(cleaned)
  }

  const handleCreateSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    submitDraft()
  }

  const submitEdit = (note: EntityNote) => {
    const cleaned = editingBody.trim()
    if (!cleaned || updateMutation.isPending) return
    updateMutation.mutate({
      id: note.id,
      body: cleaned,
      local_only: isLocalScope ? true : editingLocalOnly,
    })
  }

  const toggleBodyExpand = (noteId: string) => {
    setExpandedBodies((previous) => {
      const next = new Set(previous)
      if (next.has(noteId)) next.delete(noteId)
      else next.add(noteId)
      return next
    })
  }

  const startEdit = (note: EntityNote, isLocal: boolean) => {
    setEditingId(note.id)
    setEditingBody(note.body)
    setEditingLocalOnly(isLocal)
  }

  const cancelEdit = () => {
    setEditingId(null)
    setEditingBody("")
    setEditingLocalOnly(false)
  }

  const handleDelete = (note: EntityNote, isLocal: boolean) => {
    deleteMutation.mutate({ id: note.id, local_only: isLocal })
  }

  const openModal = () => {
    setModalSearch("")
    setModalVisibility("all")
    setModalSort("warmest")
    setModalOpen(true)
  }

  const modalTitle = entityName?.trim()
    ? `Notes · ${entityName.trim()} (${rankedNotes.length})`
    : `Notes (${rankedNotes.length})`

  return (
    <section
      aria-label="Notes"
      className={cn(
        "flex min-w-0 flex-col gap-3 rounded-[var(--radius-m)] border border-line bg-surface-1 p-3.5",
        className,
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5">
          <h3 className="m-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
            Notes{rankedNotes.length > 0 ? ` (${rankedNotes.length})` : ""}
          </h3>
          {hasWarmthSort ? <span className="text-[11px] text-muted-foreground">· Warmest first</span> : null}
        </div>
        <div className="flex items-center gap-2">
          {rankedNotes.length > initialVisibleCount ? (
            <Button type="button" variant="ghost" size="sm" onClick={openModal}>
              <Maximize2 className="size-3" aria-hidden="true" />
              <span>View all ({rankedNotes.length})</span>
            </Button>
          ) : (
            <span className="text-[11px] text-muted-foreground">
              {localOnly ? "Only visible on this Mac" : "Visible to everyone in this workspace"}
            </span>
          )}
        </div>
      </div>

      <form onSubmit={handleCreateSubmit} className="flex flex-col gap-2">
        <Textarea
          value={draft}
          maxLength={MAX_NOTE_BODY_LENGTH}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (!isSubmitShortcut(event)) return
            event.preventDefault()
            submitDraft()
          }}
          rows={2}
          aria-label="Add a note"
          placeholder={localOnly ? "Add a local-only note…" : "Add a note for this workspace…"}
          disabled={createMutation.isPending}
          className="min-h-[68px] resize-y text-[13px]"
        />
        <div className="flex flex-wrap items-center justify-between gap-2">
          <VisibilityToggle
            localOnly={localOnly}
            lockedLocal={isLocalScope}
            disabled={createMutation.isPending}
            label="Note visibility"
            onChange={setLocalOnlyChoice}
          />
          <div className="flex items-center gap-2">
            <CharCounter length={draft.length} />
            <Button
              type="submit"
              variant="primary"
              size="sm"
              disabled={!draft.trim() || createMutation.isPending}
            >
              {createMutation.isPending ? "Saving…" : "Add note"}
            </Button>
          </div>
        </div>
      </form>

      {mutationError ? (
        <p role="alert" className="m-0 text-xs text-bad">
          {errorText(mutationError)}
        </p>
      ) : null}

      {!isLocalScope && syncStatus === "offline" ? (
        <div
          className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-line bg-background px-2.5 py-1.5 text-[11px] text-muted-foreground"
          title={syncError ?? undefined}
        >
          <span className="inline-flex items-center gap-1.5">
            <CloudOff className="size-3 shrink-0" aria-hidden="true" />
            <span>Saved locally · cloud sync paused</span>
          </span>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            disabled={notesQuery.isFetching}
            onClick={() => void notesQuery.refetch()}
          >
            <RefreshCw className="size-3" aria-hidden="true" />
            <span>Sync now</span>
          </Button>
        </div>
      ) : null}

      {notesQuery.isPending ? (
        <p className="m-0 text-xs text-muted-foreground">Loading notes…</p>
      ) : notesQuery.error ? (
        <div className="flex flex-wrap items-center justify-between gap-2">
          <p role="alert" className="m-0 text-xs text-bad">
            {errorText(notesQuery.error)}
          </p>
          <Button type="button" variant="ghost" size="sm" onClick={() => void notesQuery.refetch()}>
            Retry
          </Button>
        </div>
      ) : rankedNotes.length === 0 ? (
        <p className="m-0 text-xs text-muted-foreground">No notes yet.</p>
      ) : (
        <>
          <ul className="m-0 flex list-none flex-col gap-2 p-0">
            {visibleNotes.map((entry) => (
              <NoteCard
                key={entry.note.id}
                entry={entry}
                isLocalScope={isLocalScope}
                clampBody
                bodyExpanded={expandedBodies.has(entry.note.id)}
                isEditing={editingId === entry.note.id}
                editingBody={editingBody}
                editingLocalOnly={editingLocalOnly}
                updating={updateMutation.isPending}
                deletingAny={deleteMutation.isPending}
                deletingThis={deleteMutation.isPending && deleteMutation.variables.id === entry.note.id}
                onToggleBodyExpand={toggleBodyExpand}
                onStartEdit={startEdit}
                onCancelEdit={cancelEdit}
                onChangeEditBody={setEditingBody}
                onChangeEditLocalOnly={setEditingLocalOnly}
                onSubmitEdit={submitEdit}
                onDelete={handleDelete}
              />
            ))}
          </ul>
          {remainingCount > 0 || visibleNotes.length > initialVisibleCount ? (
            <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
              {remainingCount > 0 ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() =>
                    setVisibleCount(
                      (current) => Math.max(current, visibleNotes.length) + LOAD_MORE_NOTES_STEP,
                    )
                  }
                >
                  {remainingCount <= LOAD_MORE_NOTES_STEP
                    ? `Show ${remainingCount} more ${remainingCount === 1 ? "note" : "notes"}`
                    : `Show ${LOAD_MORE_NOTES_STEP} more (${remainingCount} left)`}
                </Button>
              ) : (
                <span />
              )}
              {visibleNotes.length > initialVisibleCount ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setVisibleCount(initialVisibleCount)
                    setPinnedNoteId(null)
                  }}
                >
                  Show less
                </Button>
              ) : null}
            </div>
          ) : null}
        </>
      )}

      <Dialog open={modalOpen} onOpenChange={setModalOpen}>
        <DialogContent className="max-h-[85vh] w-[min(680px,100%)] overflow-hidden">
          <DialogHeader>
            <DialogTitle>{modalTitle}</DialogTitle>
            <DialogDescription>
              {isLocalScope
                ? "Local-only notes stored on this Mac."
                : "Workspace notes are shared with your workspace; local-only notes stay on this Mac."}
            </DialogDescription>
          </DialogHeader>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative min-w-[180px] flex-1">
              <Search
                className="pointer-events-none absolute left-2.5 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground"
                aria-hidden="true"
              />
              <Input
                value={modalSearch}
                onChange={(event) => setModalSearch(event.target.value)}
                placeholder="Search notes or authors…"
                aria-label="Search notes"
                className="h-8 pl-8 text-xs"
              />
            </div>

            {!isLocalScope ? (
              <div
                role="radiogroup"
                aria-label="Filter notes by visibility"
                className="inline-flex items-center rounded-md border border-line bg-background p-0.5 text-xs"
              >
                {(
                  [
                    ["all", "All"],
                    ["workspace", "Workspace"],
                    ["local", "Local only"],
                  ] as const
                ).map(([value, label]) => (
                  <button
                    key={value}
                    type="button"
                    role="radio"
                    aria-checked={modalVisibility === value}
                    onClick={() => setModalVisibility(value)}
                    className={cn(
                      "cursor-pointer rounded-[5px] border-0 px-2 py-1 text-xs font-medium transition-colors",
                      modalVisibility === value
                        ? "bg-surface-2 text-foreground"
                        : "bg-transparent text-muted-foreground hover:text-foreground",
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>
            ) : null}

            {hasWarmthSort ? (
              <div
                role="radiogroup"
                aria-label="Sort notes"
                className="inline-flex items-center rounded-md border border-line bg-background p-0.5 text-xs"
              >
                {(
                  [
                    ["warmest", "Warmest"],
                    ["newest", "Newest"],
                  ] as const
                ).map(([value, label]) => (
                  <button
                    key={value}
                    type="button"
                    role="radio"
                    aria-checked={modalSort === value}
                    onClick={() => setModalSort(value)}
                    className={cn(
                      "cursor-pointer rounded-[5px] border-0 px-2 py-1 text-xs font-medium transition-colors",
                      modalSort === value
                        ? "bg-surface-2 text-foreground"
                        : "bg-transparent text-muted-foreground hover:text-foreground",
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>
            ) : null}
          </div>

          <DialogBody className="flex flex-col gap-2 pr-1">
            {modalNotes.length === 0 ? (
              <p className="m-0 py-6 text-center text-xs text-muted-foreground">
                No notes match that filter.
              </p>
            ) : (
              <ul className="m-0 flex list-none flex-col gap-2 p-0">
                {modalNotes.map((entry) => (
                  <NoteCard
                    key={entry.note.id}
                    entry={entry}
                    isLocalScope={isLocalScope}
                    clampBody={false}
                    bodyExpanded
                    isEditing={editingId === entry.note.id}
                    editingBody={editingBody}
                    editingLocalOnly={editingLocalOnly}
                    updating={updateMutation.isPending}
                    deletingAny={deleteMutation.isPending}
                    deletingThis={deleteMutation.isPending && deleteMutation.variables.id === entry.note.id}
                    onToggleBodyExpand={toggleBodyExpand}
                    onStartEdit={startEdit}
                    onCancelEdit={cancelEdit}
                    onChangeEditBody={setEditingBody}
                    onChangeEditLocalOnly={setEditingLocalOnly}
                    onSubmitEdit={submitEdit}
                    onDelete={handleDelete}
                  />
                ))}
              </ul>
            )}
          </DialogBody>
        </DialogContent>
      </Dialog>
    </section>
  )
}
