// A chat AI's test evidence delete requests: the user side. The AI only lists the files; a person previews /
// downloads each and deletes it (the server deletes with that person's rights) or rejects the request.
//   preview   GET  /api/v1/evidence-delete-requests/{id}/preview    -> { kind: text, text } | { kind: image, src } | { kind: image, download } | { kind: file }
//   content   GET  /api/v1/evidence-delete-requests/{id}/content    (blob)
//   decision  POST /api/v1/evidence-delete-requests/{id}/decision   { decision: delete|reject } -> { ok, request }
//   bulk      POST /api/v1/evidence-delete-requests/decisions       { decision, items: [{ request_id }] } -> { results, counts }
import { normalizeApiError } from '@shared/apiErrors'
import { downloadBlobRequest, getRequest, postRequest } from '@shared/api'

type Raw = Record<string, unknown>

const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null)
const record = (value: unknown): Raw => (value && typeof value === 'object' && !Array.isArray(value) ? (value as Raw) : {})
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : [])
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

export type EvidenceDeleteBulkOutcome = 'done' | 'skipped' | 'failed'

export interface EvidenceDeleteBulkResult {
  readonly id: string
  readonly outcome: EvidenceDeleteBulkOutcome
  readonly request: EvidenceDeleteRequest | null
  readonly code: string | null
}

export interface EvidenceDeleteBulkSummary {
  readonly decision: EvidenceDeleteDecision
  readonly results: readonly EvidenceDeleteBulkResult[]
  readonly done: number
  readonly skipped: number
  readonly failed: number
}

/** The server's bulk limit; larger selections are sent in chunks of this size. */
export const EVIDENCE_DELETE_BULK_MAX = 100

export async function evidenceDeleteRequestDecideMany(decision: EvidenceDeleteDecision, ids: readonly string[]): Promise<EvidenceDeleteBulkSummary> {
  const results: EvidenceDeleteBulkResult[] = []
  for (let start = 0; start < ids.length; start += EVIDENCE_DELETE_BULK_MAX) {
    const items = ids.slice(start, start + EVIDENCE_DELETE_BULK_MAX).map((id) => ({ request_id: id }))
    const response = await postRequest<unknown>(`${base}/decisions`, { decision, items })
    for (const raw of list(record(response.data).results)) {
      const row = record(raw)
      const id = text(row.request_id)
      if (!id) continue
      const outcome = text(row.outcome)
      results.push({
        id,
        outcome: outcome === 'done' || outcome === 'skipped' ? outcome : 'failed',
        request: toEvidenceDeleteRequest(row.request),
        code: text(record(row.error).code) ?? text(row.error),
      })
    }
  }
  const count = (outcome: EvidenceDeleteBulkOutcome) => results.filter((r) => r.outcome === outcome).length
  return { decision, results, done: count('done'), skipped: count('skipped'), failed: count('failed') }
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
