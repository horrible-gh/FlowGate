import api, { downloadBlobRequest, extractApiErrorMessage, patchRequest, postFormRequest, postRequest, putRequest } from '@shared/api'
import { toSlashes } from './gitApiShared'
import type { GroupArchiveResult, GroupRenameResult, SourceDownload, SourceMutationRefusal, SourceUploadResult } from './types'

// ── Group / Flow / source file commands ──────────────────────────
// The same server contracts the v0.1 explorer calls (CreateFileFolderModal, FileTreeNode, useFileUpload,
// GroupTreeNode / DocHeader dispose, module / group edit). Each Flow worktree call sends the Flow's group_id, so
// the server resolves that worktree or refuses (no silent Base fallback). A refusal is thrown as an Error whose
// `refusal` says what the screen shows; `cause` keeps the transport error.

const projectPath = (projectId: string) => `/api/v1/projects/${encodeURIComponent(projectId)}`

/** The server code and message of a refused call, from the shapes these routes answer with. */
export function refusalParts(error: unknown): { status: number | null; code: string | null; text: string; subject?: string; busy?: { group_id: string; reason: string; status?: string }[]; holderArchived?: boolean; documents?: number; limit?: number; titleChanged?: boolean } {
  const response = (error as { response?: { status?: number; data?: unknown } } | null)?.response
  const data = response?.data && typeof response.data === 'object' ? (response.data as Record<string, any>) : null
  const nested = data?.error && typeof data.error === 'object' ? data.error : data?.detail && typeof data.detail === 'object' ? data.detail : null
  const code = nested?.code ?? data?.code ?? null
  const text = [nested?.message, typeof data?.detail === 'string' ? data.detail : null, data?.message]
    .filter((part): part is string => typeof part === 'string')
    .join(' ')
  return { status: typeof response?.status === 'number' ? response.status : null, code: typeof code === 'string' ? code : null, text,
    subject: refusalSubject(data?.details), ...(Array.isArray(data?.details?.busy) ? { busy: data.details.busy } : {}), ...(typeof data?.details?.holder?.archived === "boolean" ? { holderArchived: data.details.holder.archived } : {}), ...(typeof data?.details?.documents === "number" ? { documents: data.details.documents } : {}), ...(typeof data?.details?.limit === "number" ? { limit: data.details.limit } : {}), ...(typeof data?.title_changed === "boolean" ? { titleChanged: data.title_changed } : {}) }
}

/** The name a Group rename refusal carries (module_routes.patch_module `details`), for the window's sentence. */
function refusalSubject(details: unknown): string | undefined {
  if (!details || typeof details !== 'object') return undefined
  const d = details as Record<string, any>
  if (d.holder && typeof d.holder === 'object') return String(d.holder.title || d.holder.module || '') || undefined
  const listed = (items: unknown, key: string) => Array.isArray(items)
    ? [...new Set(items.map((item) => (item && typeof item === 'object' ? String((item as Record<string, unknown>)[key] ?? '') : '')).filter(Boolean))]
    : []
  const names = [...listed(d.busy, 'group_id'), ...listed(d.branches, 'branch')]
  return names.length ? names.join(', ') : undefined
}

/**
 * The transport error under a thrown one: itself when it has the HTTP response, else the first `cause` that has it
 * (the loaders' `loadError` keeps the transport error there). The error itself when none has a response (network).
 */
function transportError(error: unknown): unknown {
  let current: unknown = error
  for (let depth = 0; depth < 5 && current && typeof current === 'object'; depth += 1) {
    if ((current as { response?: unknown }).response) return current
    current = (current as { cause?: unknown }).cause
  }
  return error
}

/**
 * What a refused Group / Flow / source command (or a failed read of the Review changes window) means on screen. The server's
 * text is only read, never shown.
 */
export function sourceMutationRefusal(error: unknown): SourceMutationRefusal {
  const own = (error as { refusal?: SourceMutationRefusal } | null)?.refusal
  if (own) return own
  const transport = transportError(error)
  const hasResponse = !!(transport as { response?: unknown } | null)?.response
  const { status, code, text, subject, busy, holderArchived, documents, limit, titleChanged } = refusalParts(transport)
  const lower = text.toLowerCase()
  const reason: SourceMutationRefusal['reason'] = !hasResponse
    ? 'network'
    : code === 'TR2_MANAGED_FILE'
      ? 'managed'
      : code === 'SOURCE_MUTATION_BUSY' || code === 'GROUP_AI_RUN_LOCKED' || status === 423
        ? 'locked'
        : code === 'SOURCE_WORKTREE_UNAVAILABLE' || code === 'WORKTREE_UNAVAILABLE' || lower.includes('worktree is unavailable') || lower.includes('worktree is not available')
          ? 'worktree'
          : lower.includes('group_disposed') || lower.includes('already disposed')
            ? 'disposed'
            : status === 403 || code === 'FORBIDDEN'
              ? 'forbidden'
              : status === 413 || code === 'PAYLOAD_TOO_LARGE'
                ? 'too_large'
                : lower.includes('already exists')
                  ? 'exists'
                  : status === 404 || /NOT_FOUND$/.test(code ?? '') || lower.includes('not found')
                    ? 'not_found'
                    : status === 400 || status === 409 || status === 422
                      ? 'invalid'
                      : 'failed'
  return { reason, status, code, ...(subject ? { subject } : {}), ...(busy ? { busy } : {}), ...(holderArchived !== undefined ? { holderArchived } : {}), ...(documents !== undefined ? { documents } : {}), ...(limit !== undefined ? { limit } : {}), ...(titleChanged !== undefined ? { titleChanged } : {}) }
}

function refused(error: unknown, fallback: string): Error {
  const wrapped = new Error(extractApiErrorMessage(error, fallback)) as Error & { cause?: unknown; refusal?: SourceMutationRefusal }
  wrapped.cause = error
  wrapped.refusal = sourceMutationRefusal(error)
  return wrapped
}

/**
 * PATCH /api/v1/projects/{pid}/modules/{name} — a Group's display name (v0.1 module title) and, when `identifier`
 * is given, its identifier (v02gui.0012). The identifier is the module key itself: changing it renames every Flow
 * id, document id/path and branch of the Group on the server, so the answer lists old -> new Flow ids for the screen
 * to follow. The old identifier is free afterwards.
 */
export async function renameGroup(projectId: string, moduleName: string, title: string, identifier?: string): Promise<GroupRenameResult> {
  try {
    const body: { title: string; name?: string } = { title }
    if (identifier !== undefined) body.name = identifier
    const response = await patchRequest<{ name?: string; previous_name?: string; renamed_groups?: Record<string, string> }>(
      `${projectPath(projectId)}/modules/${encodeURIComponent(moduleName)}`, body)
    const data: unknown = response?.data
    const answer = (data && typeof data === 'object' ? data : {}) as { name?: string; previous_name?: string; renamed_groups?: Record<string, string> }
    return {
      name: answer.name ?? identifier ?? moduleName,
      previousName: answer.previous_name ?? moduleName,
      renamedGroups: answer.renamed_groups && typeof answer.renamed_groups === 'object' ? answer.renamed_groups : {},
    }
  } catch (error) {
    throw refused(error, 'Failed to rename the group.')
  }
}

/**
 * POST /api/v1/projects/{pid}/modules/{name}/archive | /restore (v02gui.0027) — a Group's display-only archive: the
 * Group (with its Flows) leaves the default project tree, or comes back. Its Flows, documents, runs and Git are not
 * touched. Already archived / not archived is refused with 409 `already_archived` / `not_archived`.
 */
export async function setGroupArchived(projectId: string, moduleName: string, archived: boolean): Promise<GroupArchiveResult> {
  try {
    const response = await postRequest<{ archived?: boolean; archived_at?: string | null }>(
      `${projectPath(projectId)}/modules/${encodeURIComponent(moduleName)}/${archived ? 'archive' : 'restore'}`, {})
    const data: unknown = response?.data
    const answer = (data && typeof data === 'object' ? data : {}) as { archived?: boolean; archived_at?: string | null }
    return {
      archived: typeof answer.archived === 'boolean' ? answer.archived : archived,
      archivedAt: answer.archived_at ?? null,
    }
  } catch (error) {
    throw refused(error, archived ? 'Failed to archive the group.' : 'Failed to restore the group.')
  }
}

/**
 * DELETE /api/v1/projects/{pid}/modules/{name} (v02gui.0027 0008-T) — deletes an empty Group: only its module record
 * goes. A Group with any Flow (archived or discarded included) is refused with 409 `module_not_empty` and the
 * `flow_count`, carried as the refusal's `count`. No Flow, document, run or branch is deleted.
 */
export async function deleteGroup(projectId: string, moduleName: string): Promise<void> {
  try {
    await api.delete(`${projectPath(projectId)}/modules/${encodeURIComponent(moduleName)}`)
  } catch (error) {
    const wrapped = refused(error, 'Failed to delete the group.') as Error & { refusal?: SourceMutationRefusal }
    const data = (transportError(error) as { response?: { data?: unknown } } | null)?.response?.data
    const count = data && typeof data === 'object' ? (data as { flow_count?: unknown }).flow_count : undefined
    if (wrapped.refusal && typeof count === 'number') wrapped.refusal = { ...wrapped.refusal, count }
    throw wrapped
  }
}

/** PUT /api/v1/groups/{gid} with the title only — a Flow's display name (its id stays; a disposed Flow is 409). */
export async function renameFlow(flowId: string, title: string): Promise<void> {
  try {
    await putRequest(`/api/v1/groups/${encodeURIComponent(flowId)}`, { title })
  } catch (error) {
    throw refused(error, 'Failed to rename the flow.')
  }
}

/**
 * POST /api/v1/groups/{gid}/dispose — the existing Flow dispose (DC): a file-less DC document and the
 * group_disposed event, then the server cleans the Flow's worktree / work branch. The reason goes as
 * `reason_detail`, as the v0.1 dispose confirm sends it. The route answers 200 with `status: 'error'` for a Flow
 * that is gone or already disposed; that is a refusal too.
 */
export async function disposeFlow(flowId: string, reason: string): Promise<void> {
  let answer: { status?: string; message?: string } | null = null
  try {
    answer = (await postRequest<{ status?: string; message?: string }>(`/api/v1/groups/${encodeURIComponent(flowId)}/dispose`, {
      reason_detail: reason,
    })).data ?? null
  } catch (error) {
    throw refused(error, 'Failed to dispose the flow.')
  }
  if (answer?.status === 'error') {
    const message = (answer.message ?? '').toLowerCase()
    const reasonOf: SourceMutationRefusal['reason'] = message.includes('already disposed')
      ? 'disposed'
      : message.includes('not found') ? 'not_found' : 'failed'
    const wrapped = new Error('Failed to dispose the flow.') as Error & { refusal?: SourceMutationRefusal }
    wrapped.refusal = { reason: reasonOf, status: 200, code: null }
    throw wrapped
  }
}

/**
 * POST /api/v1/storage/folder | /storage/file — an empty folder / file named `name` under `parentPath` ('' = the
 * root) of the Flow's worktree. Refusals come back as HTTP 400 with `{status: 'error', message, code?}`.
 */
export async function createSourceEntry(
  projectId: string,
  flowId: string,
  kind: 'folder' | 'file',
  parentPath: string,
  name: string,
): Promise<void> {
  try {
    await postRequest(`/api/v1/storage/${kind}`, { project_id: projectId, parent_path: parentPath, name, group_id: flowId })
  } catch (error) {
    throw refused(error, kind === 'folder' ? 'Failed to create the folder.' : 'Failed to create the file.')
  }
}

function filenameOf(disposition: unknown, fallback: string): string {
  if (typeof disposition !== 'string') return fallback
  const encoded = /filename\*=UTF-8''([^;]+)/i.exec(disposition)
  if (encoded) {
    try {
      return decodeURIComponent(encoded[1])
    } catch {
      // A malformed encoded name falls through to the plain one.
    }
  }
  const plain = /filename="([^"]+)"/i.exec(disposition)
  return plain ? plain[1] : fallback
}

/** A refusal of a blob request arrives as a blob too: read it back into the JSON envelope before classifying. */
async function readBlobRefusal(error: unknown): Promise<void> {
  const response = (error as { response?: { data?: unknown } } | null)?.response
  const data = response?.data
  if (!response || typeof Blob === 'undefined' || !(data instanceof Blob)) return
  try {
    response.data = JSON.parse(await blobText(data))
  } catch {
    // Not JSON: the status alone is read.
  }
}

function blobText(blob: Blob): Promise<string> {
  if (typeof blob.text === 'function') return blob.text()
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result ?? ''))
    reader.onerror = () => reject(reader.error)
    reader.readAsText(blob)
  })
}

/**
 * GET /api/v1/projects/{pid}/files/download (file) | /files/download-zip (folder, empty folders not included) —
 * from the Flow's worktree (`group_id`). `path` '.' is the worktree root.
 */
export async function downloadSourceEntry(
  projectId: string,
  flowId: string,
  kind: 'folder' | 'file',
  path: string,
  fallbackName: string,
): Promise<SourceDownload> {
  try {
    const response = await downloadBlobRequest(`${projectPath(projectId)}/files/${kind === 'file' ? 'download' : 'download-zip'}`, {
      path,
      group_id: flowId,
    })
    return { filename: filenameOf(response.headers?.['content-disposition'], fallbackName), blob: response.data }
  } catch (error) {
    await readBlobRefusal(error)
    throw refused(error, 'Failed to download.')
  }
}

/**
 * POST /api/v1/projects/{pid}/files/upload — multipart `files[]` under `target_path` ('' = the root) of the Flow's
 * worktree. The server overwrites an existing file and checks every path before writing any (one batch).
 */
export async function uploadSourceFiles(
  projectId: string,
  flowId: string,
  targetPath: string,
  files: readonly File[],
): Promise<SourceUploadResult> {
  const form = new FormData()
  form.append('target_path', targetPath)
  form.append('group_id', flowId)
  for (const file of files) form.append('files[]', file, file.name)
  try {
    const response = await postFormRequest<Partial<SourceUploadResult>>(`${projectPath(projectId)}/files/upload`, form)
    const data = response.data ?? {}
    return {
      uploaded: Array.isArray(data.uploaded) ? data.uploaded.map((u) => ({ path: toSlashes(u.path), size: u.size })) : [],
      skipped: Array.isArray(data.skipped) ? data.skipped.map((u) => ({ path: toSlashes(u.path), reason: u.reason })) : [],
    }
  } catch (error) {
    throw refused(error, 'Failed to upload.')
  }
}

/**
 * DELETE /api/v1/projects/{pid}/files {path, type, group_id} — one file, or a folder with everything under it, in
 * the Flow's worktree. The server refuses the root, a type mismatch, a managed path under it and a busy group.
 */
export async function deleteSourceEntry(projectId: string, flowId: string, kind: 'folder' | 'file', path: string): Promise<void> {
  try {
    await api.delete(`${projectPath(projectId)}/files`, { data: { path, type: kind, group_id: flowId } })
  } catch (error) {
    throw refused(error, 'Failed to delete.')
  }
}
