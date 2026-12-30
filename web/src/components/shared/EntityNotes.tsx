import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { CloudOff, Lock, Pencil, RefreshCw, Trash2, Users } from "lucide-react"
import { type FormEvent, type KeyboardEvent, useId, useState } from "react"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Textarea } from "@/components/ui/textarea"
import { body, errorText, failure } from "@/lib/api/http"
import { cn } from "@/lib/utils"

export type EntityNoteType = "person" | "company"
export type EntityNoteVisibility = "local" | "set"
export type EntityNoteSyncState = "local" | "pending_upsert" | "pending_delete" | "synced"
export type EntityNotesSyncStatus = "local" | "synced" | "pending" | "offline"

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
  /** "local" or a Powerset set id. */
  scope: string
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

export function EntityNotes({ entityType, entityId, scope, className }: EntityNotesProps) {
  return (
    <EntityNotesContent
      key={`${scope}:${entityType}:${entityId}`}
      entityType={entityType}
      entityId={entityId}
      scope={scope}
      className={className}
    />
  )
}

function EntityNotesContent({ entityType, entityId, scope, className }: EntityNotesProps) {
  const queryClient = useQueryClient()
  const checkboxId = useId()
  const isLocalScope = scope === "local"

  const [draft, setDraft] = useState("")
  const [localOnlyChoice, setLocalOnlyChoice] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editingBody, setEditingBody] = useState("")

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
      }
      queryClient.setQueryData<NotesListResponse>(queryKey, (previous) => ({
        ...previous,
        notes: (previous?.notes ?? []).filter((item) => item.id !== variables.id),
      }))
      void queryClient.invalidateQueries({ queryKey })
    },
  })

  const notes = notesQuery.data?.notes ?? []
  const syncStatus = notesQuery.data?.sync_status
  const syncError = notesQuery.data?.sync_error
  const mutationError = createMutation.error ?? updateMutation.error ?? deleteMutation.error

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
      local_only: note.local_only || note.visibility === "local",
    })
  }

  return (
    <section
      aria-label="Notes"
      className={cn(
        "flex min-w-0 flex-col gap-3 rounded-[var(--radius-m)] border border-line bg-surface-1 p-3.5",
        className,
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="m-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
          Notes{notes.length > 0 ? ` (${notes.length})` : ""}
        </h3>
        <span className="text-[11px] text-muted-foreground">
          {localOnly ? "Only visible on this Mac" : "Visible to everyone in this set"}
        </span>
      </div>

      <form onSubmit={handleCreateSubmit} className="flex flex-col gap-2">
        <Textarea
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (!isSubmitShortcut(event)) return
            event.preventDefault()
            submitDraft()
          }}
          rows={2}
          aria-label="Add a note"
          placeholder={localOnly ? "Add a local-only note…" : "Add a note for this set…"}
          disabled={createMutation.isPending}
          className="min-h-[68px] resize-y text-[13px]"
        />
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label
            htmlFor={checkboxId}
            className={cn(
              "inline-flex items-center gap-2 text-xs text-foreground select-none",
              isLocalScope ? "cursor-not-allowed text-muted-foreground" : "cursor-pointer",
            )}
          >
            <input
              id={checkboxId}
              type="checkbox"
              checked={localOnly}
              disabled={isLocalScope || createMutation.isPending}
              onChange={(event) => setLocalOnlyChoice(event.target.checked)}
              className="h-3.5 w-3.5 rounded-sm border border-border accent-primary disabled:cursor-not-allowed disabled:opacity-60"
            />
            <span>Local only</span>
          </label>
          <Button
            type="submit"
            variant="primary"
            size="sm"
            disabled={!draft.trim() || createMutation.isPending}
          >
            {createMutation.isPending ? "Saving…" : "Add note"}
          </Button>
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
      ) : notes.length === 0 ? (
        <p className="m-0 text-xs text-muted-foreground">No notes yet.</p>
      ) : (
        <ul className="m-0 flex list-none flex-col gap-2 p-0">
          {notes.map((note) => {
            const isLocal = note.local_only || note.visibility === "local"
            const isEditing = editingId === note.id
            const author = nonEmpty(note.author_name) ?? nonEmpty(note.author_email)
            const timestamp = formatNoteTime(note.updated_at || note.created_at)
            const edited = Boolean(note.updated_at && note.created_at && note.updated_at !== note.created_at)
            const deletingThis = deleteMutation.isPending && deleteMutation.variables.id === note.id

            return (
              <li
                key={`${isLocal ? "local" : "set"}:${note.id}`}
                className="flex flex-col gap-2 rounded-md border border-line bg-background p-2.5"
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-muted-foreground">
                    <Badge variant={isLocal ? "muted" : "info"}>
                      {isLocal ? (
                        <Lock className="size-3" aria-hidden="true" />
                      ) : (
                        <Users className="size-3" aria-hidden="true" />
                      )}
                      <span>{isLocal ? "Local only" : "Set visible"}</span>
                    </Badge>
                    {!isLocal && note.sync_state === "pending_upsert" ? (
                      <Badge variant="muted" title={note.sync_error ?? undefined}>
                        <span>Pending sync</span>
                      </Badge>
                    ) : null}
                    {author ? <span className="font-medium text-foreground">{author}</span> : null}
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
                        disabled={deleteMutation.isPending}
                        onClick={() => {
                          setEditingId(note.id)
                          setEditingBody(note.body)
                        }}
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
                        onClick={() =>
                          deleteMutation.mutate({
                            id: note.id,
                            local_only: isLocal,
                          })
                        }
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
                      onChange={(event) => setEditingBody(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Escape") {
                          setEditingId(null)
                          setEditingBody("")
                          return
                        }
                        if (!isSubmitShortcut(event)) return
                        event.preventDefault()
                        submitEdit(note)
                      }}
                      rows={2}
                      aria-label="Edit note body"
                      disabled={updateMutation.isPending}
                      className="min-h-[60px] resize-y text-[13px]"
                    />
                    <div className="flex items-center justify-end gap-1.5">
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        disabled={updateMutation.isPending}
                        onClick={() => {
                          setEditingId(null)
                          setEditingBody("")
                        }}
                      >
                        Cancel
                      </Button>
                      <Button
                        type="button"
                        variant="primary"
                        size="sm"
                        disabled={!editingBody.trim() || updateMutation.isPending}
                        onClick={() => submitEdit(note)}
                      >
                        {updateMutation.isPending ? "Saving…" : "Save"}
                      </Button>
                    </div>
                  </div>
                ) : (
                  <p className="m-0 whitespace-pre-wrap break-words text-[13px] leading-relaxed text-foreground">
                    {note.body}
                  </p>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </section>
  )
}
