// Wire-shaped AI attachment requests and the rows they read into, shared by the request row and bulk bar specs.
import { toAttachmentRequest, type AttachmentRequest } from '@/features/document/api/attachmentRequests'

export const REQUEST_ID = 'aur_0123456789abcdef01234567'
export const FLOW_ID = 'fgp.v02.0001'
export const TARGET_DOC = 'fgp.v02.0001.0002-R'
export const DECISION_ROUTE = 'POST /api/v1/attachment-requests/:id/decision'
export const BULK_ROUTE = 'POST /api/v1/attachment-requests/decisions'

/** A request that waits for a person, as the server sends it. */
export const PENDING_RAW: Record<string, unknown> = {
  request_id: REQUEST_ID,
  origin: 'chat',
  status: 'pending',
  project_id: 'fgp',
  flow_id: FLOW_ID,
  node_key: 'n_report',
  target_doc_id: TARGET_DOC,
  target_title: 'Report card',
  ai_run_id: 'run-1',
  provider_name: 'Claude',
  filename: 'report.md',
  original_filename: 'report.md',
  size: 2048,
  content_type: 'text/markdown',
  content_sha256: 'a'.repeat(64),
  note: 'weekly report',
  decision: null,
  conflict: null,
  preview: 'text',
  created_at: '2026-11-10T10:00:00+09:00',
}

/** An approved request that kept both: its file is now the attachment "report (2).md" of the target document. */
export const APPROVED_RAW: Record<string, unknown> = {
  request_id: REQUEST_ID,
  origin: 'chat',
  status: 'approved',
  flow_id: FLOW_ID,
  target_doc_id: TARGET_DOC,
  target_title: 'Report card',
  provider_name: 'Claude',
  filename: 'report.md',
  size: 2048,
  content_type: 'text/markdown',
  content_sha256: 'a'.repeat(64),
  decision: 'keep_both',
  final_doc_id: TARGET_DOC,
  final_filename: 'report (2).md',
  preview: 'text',
}

/** The row a raw request reads into, with fields of the raw replaced by `extra`. */
export function requestOf(raw: Record<string, unknown>, extra: Record<string, unknown> = {}): AttachmentRequest {
  return toAttachmentRequest({ ...raw, ...extra })!
}

/** Fields that turn a raw request into one that waits and has no registered file. */
export const WAITING_FIELDS = { status: 'pending', decision: null, final_doc_id: null, final_filename: null }
