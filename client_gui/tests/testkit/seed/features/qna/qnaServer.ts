// A server for the Q&A of three documents: the questions, the answer / question / AI request routes, the reads that guard answering (AI run, document) and the project's AIs.
import { onTestFinished } from 'vitest'
import { getRetryDelayMs } from '@shared/api'
import { closeAllQnaWindows } from '@/features/qna/useQnaWindows'
import { apiFake, type Hold, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { httpError, notFound } from '@testkit/network/httpErrors'
import { SEQUENCE_GRAPH, SEQUENCE_TASK_NODE } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import type { FakeClock } from '@testkit/time/fakeClock'

/** The document the Q&A of the default selection belongs to, and the Flow it sits in. */
export const qnaDoc = SEQUENCE_TASK_NODE.document!.docId
export const qnaFlow = SEQUENCE_GRAPH.flowId
/** Another document of the same Flow, with one question. */
export const qnaOtherDoc = 'flowgate.v02.0048.0013-TR'
/** A document of the same Flow that has no question. */
export const qnaEmptyDoc = 'flowgate.v02.0048.0099-T'
/** When the first question of the default document was registered. */
export const qnaAskedAt = '2026-10-18T09:00:00+09:00'

interface QuestionRow {
  id: number
  seq: number | null
  title: string | null
  body: string
  asker_kind: string
  options: { id: string; label: string }[]
  asker_provider: Record<string, unknown> | null
  answers: Record<string, unknown>[]
  /** Its card was started again before anyone answered; absent: no. */
  ended?: boolean
  created_at?: string
}

/** One question as the server stores it: asked by an AI, no answer, no options, unless `fields` say otherwise. */
export function qnaQuestion(fields: Partial<QuestionRow> & Pick<QuestionRow, 'id'>): QuestionRow {
  return { seq: fields.id, title: null, body: `q${fields.id}`, asker_kind: 'ai', options: [], asker_provider: null, answers: [], ...fields }
}

/** One stored answer: a person's "ok" unless `fields` say otherwise. */
export function qnaAnswer(fields: Record<string, unknown> = {}): Record<string, unknown> {
  return { id: 9, body: 'ok', author_kind: 'human', author_id: 'u1', selected_options: [], author_provider: null, ...fields }
}

/** Refusals of the Q&A routes, as the server words them. */
export const qnaRunLocked = (): Reply => httpError(423, { error: { code: 'GROUP_AI_RUN_LOCKED', message: 'm' } })
export const qnaDisposed = (): Reply => httpError(409, { ok: false, http_status: 409, error_message: 'Modification not allowed: the group has been disposed.' })
export const qnaAdmission = (code: string): Reply => httpError(409, { ok: false, http_status: 409, error_message: 'm', code, message: 'm' })
export const qnaRefusal = (status: number, message: string): Reply => httpError(status, { ok: false, http_status: status, error_message: message })

type Call = 'read' | 'answer' | 'ask' | 'ai' | 'activity' | 'document' | 'providers'

interface Held {
  hold: Hold
  compute: (() => Reply) | null
}

const segment = (request: RecordedRequest, index: number): string => decodeURIComponent(request.path.split('/').filter(Boolean)[index] ?? '')
const docOf = (request: RecordedRequest): string => segment(request, 3)
const flowOf = (docId: string): string => docId.split('.').slice(0, 3).join('.')

const defaultThread = (): QuestionRow[] => [
  qnaQuestion({
    id: 10,
    seq: 1,
    title: '조사 범위 확인',
    body: '어느 범위를 조사할까요?',
    options: [{ id: 'o1', label: '코드 품질' }, { id: 'o2', label: '성능' }],
    asker_provider: { ai_run_id: 'aiv_1', ai_provider_id: 'p1', ai_provider_name: 'Claude Opus 5.5' },
    created_at: qnaAskedAt,
  }),
  qnaQuestion({ id: 11, seq: 2, title: '가정 안내', body: '범위를 가정했습니다.', answers: [qnaAnswer()] }),
  qnaQuestion({ id: 12, seq: 3, title: '사람 질문', body: '이 항목은 필요한가요?', asker_kind: 'human' }),
  qnaQuestion({ id: 13, seq: 4, title: '두 번째 대기', body: '완료 기준은?' }),
]

/**
 * Answer the Q&A routes of the default document (four questions: two waiting for the user, one asked by a person, one answered)
 * and of the other document (one question); the reads around them (the AI run of the Flow, the document, the project's two
 * AIs) answer as the flags say, and any other read is not found. Open Q&A windows are closed before and after the test.
 */
export function qnaServer() {
  closeAllQnaWindows()
  onTestFinished(closeAllQnaWindows)
  answerReadsNotFound()
  const threads = new Map<string, QuestionRow[]>([
    [qnaDoc, defaultThread()],
    [qnaOtherDoc, [qnaQuestion({ id: 20, seq: 1, title: '다른 문서 질문', body: '?' })]],
  ])
  const pendingAi: { docId: string; itemId: number; providerId: string | null }[] = []
  const holds = new Map<Call, Held>()
  const refusals = new Map<Call, Reply>()
  const failures = new Map<Call, Reply>()
  let answerSeq = 100
  let itemSeq = 30

  const server = {
    threads,
    /** Flags the guard reads answer from. */
    aiRunning: false,
    disposed: false,
    supersededBy: null as string | null,
    /** The documents a start card kind change handed over to a document, the nearest first; each of them reads as superseded. */
    predecessors: new Map<string, string[]>(),
    providers: [{ id: 'p1', name: 'Claude Opus 5.5' }, { id: 'p2', name: 'Codex' }],
    defaultProviderId: 'p1' as string | null,
    /** Questions an AI run was started for and has not answered. */
    pendingAi,
    /** The questions of a document (the default one unless given), in the server's order. */
    thread(docId: string = qnaDoc): QuestionRow[] {
      return threads.get(docId) ?? []
    },
    item(docId: string, id: number): QuestionRow {
      const found = threads.get(docId)?.find((candidate) => candidate.id === id)
      if (!found) throw new Error(`no question ${id} on ${docId}`)
      return found
    },
    /** The next request of the call is refused with this reply (once). */
    refuseNext(call: Call, reply: Reply): void {
      refusals.set(call, reply)
    },
    /** Every request of the call fails with this reply until it is called again with null. */
    failReads(call: Call, reply: Reply | null): void {
      if (reply) failures.set(call, reply)
      else failures.delete(call)
    },
    /** The next request of the call waits; the returned function answers it (with the reply given, else as the server would then). */
    holdNext(call: Call): (reply?: Reply) => void {
      const held: Held = { hold: apiFake.hold(), compute: null }
      holds.set(call, held)
      return (reply) => held.hold.release(reply ?? held.compute?.() ?? notFound())
    },
    /** The AI run answers every question it was started for and ends. */
    aiAnswers(body = 'AI 답입니다.'): void {
      for (const { docId, itemId, providerId } of pendingAi.splice(0)) {
        server.item(docId, itemId).answers.push(
          qnaAnswer({
            id: 900 + itemId,
            body,
            author_kind: 'ai',
            author_id: null,
            author_provider: { ai_run_id: 'aiv_9', ai_provider_id: providerId ?? 'p1', ai_provider_name: providerId === 'p2' ? 'Codex' : 'Claude Opus 5.5' },
          }),
        )
      }
      server.aiRunning = false
    },
    /** The AI run ends without an answer. */
    endAiRun(): void {
      pendingAi.length = 0
      server.aiRunning = false
    },
    reads: (docId?: string): RecordedRequest[] => readRoute.requests.filter((request) => docId === undefined || docOf(request) === docId),
    answers: (): RecordedRequest[] => answerRoute.requests,
    asks: (): RecordedRequest[] => askRoute.requests,
    aiRequests: (): RecordedRequest[] => aiRoute.requests,
    activityReads: (): RecordedRequest[] => activityRoute.requests,
    documentReads: (): RecordedRequest[] => documentRoute.requests,
    providerReads: (): RecordedRequest[] => providerRoute.requests,
    /** Every request that is not a read. */
    writes: (): RecordedRequest[] => apiFake.requests.filter((request) => request.method !== 'GET'),
  }

  function serve(call: Call, compute: () => Reply): Reply {
    const held = holds.get(call)
    if (held) {
      holds.delete(call)
      held.compute = compute
      return held.hold.reply
    }
    const refused = refusals.get(call)
    if (refused) {
      refusals.delete(call)
      return refused
    }
    return failures.get(call) ?? compute()
  }

  function treeOf(docId: string): Reply {
    const items = threads.get(docId) ?? []
    const status = items.length ? (items.every((entry) => entry.answers.length) ? 'done' : 'pending') : null
    return apiFake.ok({ ok: true, qa: { doc_id: docId, status, items: items.map((entry) => ({ ...entry, answer_count: entry.answers.length })) } })
  }

  function storeAnswer(request: RecordedRequest): Reply {
    const docId = docOf(request)
    const itemId = Number(segment(request, 5))
    const entry = threads.get(docId)?.find((candidate) => candidate.id === itemId)
    if (!entry) return notFound(`question_item ${itemId} does not exist`)
    const sent = request.body as { body: string; selected_option_ids: string[] }
    const label = entry.options.find((option) => option.id === sent.selected_option_ids[0])?.label
    answerSeq += 1
    entry.answers.push(qnaAnswer({ id: answerSeq, body: sent.body || label || '', selected_options: sent.selected_option_ids }))
    return apiFake.ok({ ok: true, doc_id: docId, item_id: itemId, answer_id: answerSeq, author_kind: 'human', status: 'pending' })
  }

  function storeQuestion(request: RecordedRequest): Reply {
    const docId = docOf(request)
    const list = threads.get(docId) ?? []
    itemSeq += 1
    list.push(qnaQuestion({ id: itemSeq, seq: list.length + 1, body: (request.body as { questions: { body: string }[] }).questions[0]!.body, asker_kind: 'human' }))
    threads.set(docId, list)
    return apiFake.ok({ ok: true, doc_id: docId, added_item_ids: [itemSeq] })
  }

  function startRun(request: RecordedRequest): Reply {
    if (server.aiRunning) return qnaAdmission('run_in_progress')
    const providerId = (request.body as { provider_id?: string } | null)?.provider_id ?? null
    const itemId = Number(segment(request, 5))
    pendingAi.push({ docId: docOf(request), itemId, providerId })
    server.aiRunning = true
    return apiFake.ok({ ok: true, doc_id: docOf(request), item_id: itemId, run_id: 'aiv_9', status: 'running' })
  }

  const documentRow = (docId: string): Record<string, unknown> => ({
    doc_id: docId,
    project_id: 'flowgate',
    group_id: flowOf(docId),
    type_code: docId.split('-').pop(),
    title: docId,
    status: 'open',
    doc_review_status: 'approved',
    group_disposed: server.disposed,
    superseded_by: server.supersededBy ?? [...server.predecessors].find(([, earlier]) => earlier.includes(docId))?.[0] ?? null,
    converted_predecessors: server.predecessors.get(docId) ?? [],
    is_editable: true,
  })

  const readRoute = apiFake.on('GET /api/v1/q/:doc', (request) => serve('read', () => treeOf(docOf(request))))
  const answerRoute = apiFake.on('POST /api/v1/q/:doc/items/:item/answers', (request) => serve('answer', () => storeAnswer(request)))
  const askRoute = apiFake.on('POST /api/v1/q/:doc/questions', (request) => serve('ask', () => storeQuestion(request)))
  const aiRoute = apiFake.on('POST /api/v1/q/:doc/items/:item/answers/ai-request', (request) => serve('ai', () => startRun(request)))
  const activityRoute = apiFake.on('GET /api/v1/ai-invoke/active', (request) =>
    serve('activity', () =>
      apiFake.ok(server.aiRunning ? { active: true, run_id: 'aiv_9', status: 'running', group_id: request.query.group_id } : { active: false, group_id: request.query.group_id }),
    ),
  )
  const documentRoute = apiFake.on('GET /api/v1/documents/:doc', (request) => serve('document', () => apiFake.ok(documentRow(docOf(request)))))
  const providerRoute = apiFake.on('GET /api/v1/ai-invoke/providers', () =>
    serve('providers', () => apiFake.ok({ providers: server.providers, default_provider_id: server.defaultProviderId })),
  )
  return server
}

/**
 * Move the clock through the waits of a read that found no connection: the shared API sends it again after each of them.
 * Pin the random part first (`fixedRandom(0)`).
 */
export async function qnaPassReadRetries(clock: FakeClock): Promise<void> {
  const waits = [0, 1, 2, 3, 4].map((attempt) => getRetryDelayMs(attempt))
  await clock.advance(waits.reduce((total, ms) => total + ms, 0))
}
