// A server for the Inspector documents tab: the document reads of the sequence and graph fixtures (as the v0.1 API answers them), with
// documents that refuse, wait or change between reads.
import { getRetryDelayMs } from '@shared/api'
import { fixedRandom } from '@testkit/browser/fixedRandom'
import { apiFake, type Hold, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import type { FakeClock } from '@testkit/time/fakeClock'

export const documentsSequenceId = 'flowgate.v02.0048.0011-TR'
export const documentsPreviousId = 'flowgate.v02.0048.0009-TR'
export const documentsGraphId = 'flowgate.v02.0049.0007-TS'
export const documentsSequenceFlow = 'flowgate.v02.0048'
export const documentsDocumentRoute = 'GET /api/v1/documents/:doc'

/** The sequence fixture's document as the server answers its read: rejected twice, an AI review on record. */
export const documentsSequenceBody = {
  doc_id: documentsSequenceId,
  project_id: 'flowgate',
  group_id: documentsSequenceFlow,
  type_code: 'TR',
  seq: 11,
  title: '작업레포트 — T#1',
  status: 'open',
  doc_review_status: 'rejected',
  revision_no: 2,
  rejection_reason: '구조 검사 누락',
  rejection_history: [
    { rejection_id: 'rj_01', reason: '테스트 결과 누락', rejected_at: '2026-10-09T14:10:00+09:00', rejected_by: 'u1', ai_response: '테스트 결과를 추가했습니다.' },
    { rejection_id: 'rj_02', reason: '구조 검사 누락', rejected_at: '2026-10-09T15:00:00+09:00', rejected_by: 'u1', ai_response: null },
  ],
  ai_review: { id: 77 },
  ai_review_history: [{ id: 77 }],
  updated_at: '2026-10-09T15:00:00+09:00',
  is_editable: true,
  download_available: true,
}

/** The document the sequence document superseded. */
export const documentsPreviousBody = {
  doc_id: documentsPreviousId,
  type_code: 'TR',
  seq: 9,
  title: '작업레포트 — T#1 (1차)',
  status: 'closed',
  doc_review_status: 'rejected',
  superseded_by: documentsSequenceId,
  is_editable: true,
  download_available: true,
}

/** The graph fixture's document: approved, nothing rejected, no AI review. */
export const documentsGraphBody = {
  doc_id: documentsGraphId,
  project_id: 'flowgate',
  group_id: 'flowgate.v02.0049',
  type_code: 'TS',
  seq: 7,
  title: '테스트 지시',
  status: 'closed',
  doc_review_status: 'approved',
  revision_no: 1,
  rejection_reason: null,
  rejection_history: [],
  ai_review: null,
  ai_review_history: [],
  is_editable: true,
  download_available: true,
}

export interface DocumentsServer {
  /** The documents the server holds, by doc_id. */
  documents: Map<string, Record<string, unknown>>
  /** Every read of the document fails with this reply until `heal`. */
  fail(docId: string, reply: Reply): void
  heal(docId: string): void
  /** Every read of the document waits (the tab's and the upload buttons'); the returned function answers them with the document as it is then. */
  holdReads(docId: string): () => void
  /** The document reads sent so far, of one document or of every one. */
  reads(docId?: string): RecordedRequest[]
  /** Every request that is not a read. */
  writes(): RecordedRequest[]
}

const docIdOf = (request: RecordedRequest): string => decodeURIComponent(request.path.split('/')[4] ?? '')

/**
 * Answer the document read of the sequence document, the document it superseded and the graph document; any other read is not
 * found. `fail` also pins the random part of the read retries at 0, so a dropped connection waits the same time every run.
 */
export function documentsServer(): DocumentsServer {
  answerReadsNotFound()
  const documents = new Map<string, Record<string, unknown>>([
    [documentsSequenceId, documentsSequenceBody],
    [documentsPreviousId, documentsPreviousBody],
    [documentsGraphId, documentsGraphBody],
  ])
  const failures = new Map<string, Reply>()
  const holds = new Map<string, Hold>()

  const answerOf = (docId: string): Reply => {
    const failure = failures.get(docId)
    if (failure) return failure
    const body = documents.get(docId)
    return body ? apiFake.ok(body) : notFound(`Document not found: ${docId}`)
  }

  const route = apiFake.on(documentsDocumentRoute, (request) => {
    const docId = docIdOf(request)
    const held = holds.get(docId)
    if (held) return held.reply
    return answerOf(docId)
  })
  apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ active: false }))

  return {
    documents,
    fail(docId, reply) {
      fixedRandom(0)
      failures.set(docId, reply)
    },
    heal: (docId) => void failures.delete(docId),
    holdReads(docId) {
      const held = apiFake.hold()
      holds.set(docId, held)
      return () => {
        holds.delete(docId)
        held.release(answerOf(docId))
      }
    },
    reads: (docId) => route.requests.filter((request) => docId === undefined || docIdOf(request) === docId),
    writes: () => apiFake.requests.filter((request) => request.method !== 'GET'),
  }
}

/** Move the clock through the waits of a read that found no connection: the shared API sends it again after each of them. */
export async function documentsPassRetries(clock: FakeClock): Promise<void> {
  const waits = [0, 1, 2, 3, 4].map((attempt) => getRetryDelayMs(attempt))
  await clock.advance(waits.reduce((total, ms) => total + ms, 0))
}
