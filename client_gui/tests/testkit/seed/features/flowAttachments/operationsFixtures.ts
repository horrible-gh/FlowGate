// Helpers for the Flow attachment work manager specs: the signed-in person, the two injected archive dependencies, the
// server's refusals, and readers of apiFake's records of deletes and uploads.
import { vi } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import * as ops from '@/features/flowAttachments/operations'
import type { FlowArchiveWatchDeps, FlowScope } from '@/features/flowAttachments/operations'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

export const flowA: FlowScope = { projectId: 'p', flowId: 'A' }
export const flowB: FlowScope = { projectId: 'p', flowId: 'B' }
/** The same Flow id in another Project. */
export const flowAOfProjectQ: FlowScope = { projectId: 'q', flowId: 'A' }

export const DELETE_ROUTE = 'DELETE /api/v1/flows/:flow/attachments/:key'
export const UPLOAD_ROUTE = 'POST /api/v1/flows/:flow/attachments'

/** A person signs in to the manager: their name owns the work the manager keeps. */
export function startSession(username = 'kim'): void {
  setCurrentUser({ username, email: null, isAdmin: false })
}

/** Drop the manager's work and sign the person out; run after every test that used the manager. */
export function endSession(): void {
  ops.disposeFlowAttachmentOperations()
  setCurrentUser(null)
}

/** A refusal with the server's message in the shape the manager reads (`error.message`). Status 409 is never retried. */
export const refusal = (message: string, status = 409): Reply => httpError(status, { error: { message } })

/** The answer to an upload whose name is taken: the key and hash of the file in the way. */
export const nameConflict = (key = 'original', hash = 'original-hash'): Reply => httpError(409, {
  error: { code: 'ATTACHMENT_NAME_CONFLICT', details: { key, content_sha256: hash } },
})

/** The key a delete request names (the last path segment, decoded). */
export const deletedKey = (request: RecordedRequest): string => decodeURIComponent(request.path.split('/').pop() ?? '')

/** The files of an upload batch: `0.txt`, `1.txt`, ... */
export const incoming = (count: number): File[] => Array.from({ length: count }, (_, index) => new File([`${index}`], `${index}.txt`))

/** Every delete request sent so far, in order: the Flow, the file key and the hash the client sent. */
export function deleteLog(): { flow: string; key: string; sha: string | undefined }[] {
  return apiFake.requests.filter((request) => request.method === 'DELETE').map((request) => ({
    flow: decodeURIComponent(request.path.split('/')[4] ?? ''),
    key: deletedKey(request),
    sha: request.query.expected_sha256,
  }))
}

/** The delete requests as `Flow:key`, in the order they were sent. */
export const deleteIds = (): string[] => deleteLog().map((entry) => `${entry.flow}:${entry.key}`)

/** Every upload request sent so far, in order: the file name, the conflict choice and, for an overwrite, the file in the way. */
export function uploadLog(): { name: string; conflict: unknown; key: unknown; sha: unknown }[] {
  return apiFake.requests.filter((request) => request.method === 'POST' && /\/attachments$/.test(request.path)).map((request) => {
    const body = request.body as Record<string, unknown>
    return { name: (body.file as File).name, conflict: body.conflict, key: body.key, sha: body.expected_sha256 }
  })
}

/** The names of the uploaded files, in the order they were sent. */
export const uploadedNames = (): string[] => uploadLog().map((entry) => entry.name)

type ArchiveSubscription = Parameters<FlowArchiveWatchDeps['subscribe']>[1]

/**
 * The manager's archive watch dependencies, passed to `startFlowAttachmentOperations`: the event subscription and the
 * archive read. `fire(project)` is the server's group_view_refresh, `resync(project)` a reconnect of the event stream.
 */
export function archiveWatchFake() {
  const subscriptions = new Map<string, ArchiveSubscription[]>()
  const unsubscribed: string[] = []
  const subscribe = vi.fn((projectId: string, subscription: ArchiveSubscription) => {
    subscriptions.set(projectId, [...(subscriptions.get(projectId) ?? []), subscription])
    return () => {
      subscriptions.set(projectId, (subscriptions.get(projectId) ?? []).filter((entry) => entry !== subscription))
      unsubscribed.push(projectId)
    }
  })
  const readArchived = vi.fn(async (_flowId: string): Promise<boolean> => false)
  const fire = (projectId: string) => { for (const entry of subscriptions.get(projectId) ?? []) entry.event() }
  const resync = (projectId: string) => { for (const entry of subscriptions.get(projectId) ?? []) entry.resync?.() }
  const listening = (projectId: string) => (subscriptions.get(projectId) ?? []).length
  return { subscribe, readArchived, fire, resync, listening, unsubscribed }
}

/** The error value a failed request hands to the manager's `actionFailed` and `readFailed` (the server's message inside). */
export const serverReason = (message: string) => ({ response: { data: { error: { message } } } })
