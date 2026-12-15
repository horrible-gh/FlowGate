// A chat AI's test evidence delete requests: the user side. The AI only lists the files; a person previews /
// downloads each and deletes it (the server deletes with that person's rights) or rejects the request.
//   preview   GET  /api/v1/evidence-delete-requests/{id}/preview    -> { kind: text, text } | { kind: image, src } | { kind: image, download } | { kind: file }
//   content   GET  /api/v1/evidence-delete-requests/{id}/content    (blob)
//   decision  POST /api/v1/evidence-delete-requests/{id}/decision   { decision: delete|reject } -> { ok, request }
//   bulk      POST /api/v1/evidence-delete-requests/decisions       { decision, items: [{ request_id }] } -> 202 { bulk }
//             (taken in at once, carried out by the server; the block's `bulk` shows its progress and result)
import { normalizeApiError } from '@shared/apiErrors'
import { downloadBlobRequest, getRequest, postRequest } from '@shared/api'

type Raw = Record<string, unknown>

const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)
const record = (value: unknown): Raw => (value && typeof value === 'object' && !Array.isArray(value) ? (value as Raw) : {})
const whole = (value: unknown): number | null => (typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null)

export type EvidenceDeleteStatus = 'pending' | 'deleting' | 'deleted' | 'skipped' | 'rejected' | 'expired' | 'failed'
export const EVIDENCE_DELETE_STATUSES: readonly EvidenceDeleteStatus[] = ['pending', 'deleting', 'deleted', 'skipped', 'rejected', 'expired', 'failed']
export type EvidenceDeleteDecision = 'delete' | 'reject'

export interface EvidenceDeleteRequest {
  readonly id: string
  readonly status: EvidenceDeleteStatus | string
  readonly tsDocId: string | null
  readonly cardName: string | null
  readonly caseId: string | null
  readonly attempt: number | null
  readonly kind: string | null
  readonly key: string | null
  readonly filename: string
  readonly size: number
  readonly contentType: string | null
  readonly preview: 'text' | 'image' | null
  readonly inReport: boolean
  readonly note: string | null
  readonly providerName: string | null
  readonly runId: string | null
  readonly resultCode: string | null
  readonly decidedBy: string | null
  readonly decidedAt: string | null
  readonly expiresAt: string | null
  readonly createdAt: string | null
}

export function toEvidenceDeleteRequest(raw: unknown): EvidenceDeleteRequest | null {
  const row = record(raw)
  const id = text(row.request_id)
  const filename = text(row.filename)
  if (!id || !filename) return null
  const preview = text(row.preview)
  return {
    id,
    status: text(row.status) ?? 'pending',
    tsDocId: text(row.ts_doc_id),
    cardName: text(row.card_name),
    caseId: text(row.case_id),
    attempt: whole(row.attempt),
    kind: text(row.kind),
    key: text(row.key),
    filename,
    size: whole(row.size) ?? 0,
    contentType: text(row.content_type),
    preview: preview === 'image' ? 'image' : preview === 'text' ? 'text' : null,
    inReport: row.in_report === true,
    note: text(row.note),
    providerName: text(row.provider_name),
    runId: text(row.ai_run_id),
    resultCode: text(row.result_code),
    decidedBy: text(row.decided_by),
    decidedAt: text(row.decided_at),
    expiresAt: text(row.expires_at),
    createdAt: text(row.created_at),
  }
}

const base = '/api/v1/evidence-delete-requests'
const one = (id: string) => `${base}/${encodeURIComponent(id)}`

/** `image` carries a data: URL the server read; `binary` has nothing to show here (download it). */
export type EvidenceDeletePreview = { readonly kind: 'text'; readonly text: string } | { readonly kind: 'image'; readonly src: string } | { readonly kind: 'binary' }

export async function evidenceDeleteRequestPreview(id: string): Promise<EvidenceDeletePreview> {
  const response = await getRequest<unknown>(`${one(id)}/preview`)
  const data = record(response.data)
  if (data.kind === 'text') return { kind: 'text', text: typeof data.text === 'string' ? data.text : '' }
  const src = text(data.src)
  if (data.kind === 'image' && src && src.startsWith('data:image/')) return { kind: 'image', src }
  return { kind: 'binary' }
}

export async function evidenceDeleteRequestContent(id: string): Promise<Blob> {
  try {
    const response = await downloadBlobRequest(`${one(id)}/content`)
    return response.data
  } catch (error) {
    await readBlobRefusal(error)
    throw error
  }
}

async function readBlobRefusal(error: unknown): Promise<void> {
  const response = record(record(error).response)
  const data = response.data
  if (typeof Blob === 'undefined' || !(data instanceof Blob)) return
  try {
    response.data = JSON.parse(typeof data.text === 'function' ? await data.text() : '')
  } catch {
    // Not JSON: the status alone is read.
  }
}

export async function evidenceDeleteRequestDecide(id: string, decision: EvidenceDeleteDecision): Promise<EvidenceDeleteRequest> {
  const response = await postRequest<unknown>(`${one(id)}/decision`, { decision })
  const row = toEvidenceDeleteRequest(record(response.data).request)
  if (!row) throw new Error('decision response without request')
  return row
}

/** A block's bulk delete / reject as the server carries it out (`GET /chat-activity` `evidence_deletes[].bulk`). */
export interface EvidenceDeleteBulk {
  readonly id: string
  readonly decision: EvidenceDeleteDecision
  readonly running: boolean
  readonly total: number
  readonly processed: number
  readonly done: number
  readonly skipped: number
  readonly failed: number
}

export function toEvidenceDeleteBulk(raw: unknown): EvidenceDeleteBulk | null {
  const row = record(raw)
  const id = text(row.bulk_id)
  const decision = text(row.decision)
  if (!id || (decision !== 'delete' && decision !== 'reject')) return null
  return {
    id,
    decision,
    running: row.state === 'running',
    total: whole(row.total) ?? 0,
    processed: whole(row.processed) ?? 0,
    done: whole(row.done) ?? 0,
    skipped: whole(row.skipped) ?? 0,
    failed: whole(row.failed) ?? 0,
  }
}

/** One call for the whole selection; answers once the server took it in. */
export async function evidenceDeleteRequestDecideMany(decision: EvidenceDeleteDecision, ids: readonly string[]): Promise<EvidenceDeleteBulk | null> {
  const response = await postRequest<unknown>(`${base}/decisions`, { decision, items: ids.map((id) => ({ request_id: id })) })
  return toEvidenceDeleteBulk(record(response.data).bulk)
}

export type EvidenceDeleteErrorKind = 'in_report' | 'already_decided' | 'forbidden' | 'closed' | 'invalid' | 'server' | 'network' | 'other'

export function evidenceDeleteErrorOf(error: unknown): EvidenceDeleteErrorKind {
  const { network, status, code: registered, source } = normalizeApiError(error)
  // The evidence routes answer `detail: { error: <code> }` as well as `{ code }`.
  const code = registered ?? text(source.error)
  if (network) return 'network'
  if (code === 'evidence_in_report') return 'in_report'
  if (status === 403) return 'forbidden'
  if (status === 404 || status === 410) return 'closed'
  if (status === 409) return 'already_decided'
  if (status === 400 || status === 422) return 'invalid'
  if (status !== null && status >= 500) return 'server'
  return 'other'
}
