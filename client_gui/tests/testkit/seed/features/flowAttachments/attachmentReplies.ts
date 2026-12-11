// Test data and server replies for the Flow attachment routes: list, upload, delete and the waiting requests.
import type { FlowFile } from '@/features/flowAttachments/api'
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'

/** A file of a Flow as the server lists it. `key` is also used for the name, the content hash and the size. */
export function flowFile(key: string, overrides: Partial<FlowFile> = {}): FlowFile {
  return {
    key,
    filename: `${key}.txt`,
    display_name: `${key}.txt`,
    doc_id: 'doc',
    size: 1,
    content_sha256: `sha-${key}`,
    source_type: 'R',
    source_title: 'Req',
    ...overrides,
  }
}

/** The path of a Flow's attachment list as the client sends it (the Flow id is URL-encoded). */
export const attachmentsPath = (flowId: string): string => `/api/v1/flows/${encodeURIComponent(flowId)}/attachments`

/** The path of one attachment, with the hash the client sends as `expected_sha256` when it deletes. */
export const attachmentPath = (flowId: string, key: string): string => `${attachmentsPath(flowId)}/${encodeURIComponent(key)}`

export interface AttachmentServer {
  /** What the list route answers. Change it in a test to change the next list read. */
  files: FlowFile[]
  list: RouteHandle
  upload: RouteHandle
  remove: RouteHandle
  requests: RouteHandle
}

/**
 * Answer the attachment routes of any Flow: the list from `files` (copied on every read), uploads and deletes with an
 * empty success, and no waiting attachment requests. Register a later route with `apiFake.on` to change one answer.
 */
export function attachmentServer(files: FlowFile[] = []): AttachmentServer {
  const server: AttachmentServer = {
    files,
    list: apiFake.on('GET /api/v1/flows/:flow/attachments', () => apiFake.ok({ attachments: server.files.map((file) => ({ ...file })) })),
    upload: apiFake.on('POST /api/v1/flows/:flow/attachments', apiFake.ok({})),
    remove: apiFake.on('DELETE /api/v1/flows/:flow/attachments/:key', apiFake.ok({})),
    requests: apiFake.on('GET /api/v1/flows/:flow/attachment-requests', apiFake.ok({ requests: [] })),
  }
  return server
}
