// Server replies for the question rows of the notification popover: the questions of one document, the document's
// title and body, the AI activity guard, the project's AI choices and the AI answer request.
import { apiFake, type RecordedRequest, type RouteHandle } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'

export const QUESTION_DOC_ID = 'p.m.1.0001-T'

/** One question of a document as the server lists it. An AI asked it and nobody answered yet. */
export function questionItem(id: number, seq: number, overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return { id, seq, title: null, body: 'Stored question body', asker_kind: 'ai', answer_count: 0, options: [], answers: [], created_at: null, ...overrides }
}

/** A question that has one answer. */
export const answeredQuestion = (id: number, seq: number): Record<string, unknown> =>
  questionItem(id, seq, { answer_count: 1, answers: [{ id: 1, body: 'Answer text', author_kind: 'human', author_id: 'u1' }] })

export interface QuestionServer {
  /** The questions the thread read lists. Change it to change the next read. */
  items: Record<string, unknown>[]
  /** The title of the document. */
  title: string
  /** The Flow was disposed: answering and asking an AI are not offered. */
  groupDisposed: boolean
  /** The document read fails (the title is unknown). */
  documentFails: boolean
  providers: { id: string; name: string }[]
  defaultProviderId: string | null
  content: string
  /** The AI answer request route. */
  aiRequest: RouteHandle
}

const lastSegment = (request: RecordedRequest): string => decodeURIComponent(request.path.split('/').filter(Boolean).pop() ?? '')

/**
 * Answer everything the question rows read for one document: its questions, its record (title, disposed Flow), its body,
 * whether an AI run is active, and the project's AI choices; and accept an AI answer request.
 */
export function serveQuestionDocument(initial: Partial<Omit<QuestionServer, 'aiRequest'>> = {}): QuestionServer {
  const server: QuestionServer = {
    items: [questionItem(42, 7)],
    title: 'Actual document title',
    groupDisposed: false,
    documentFails: false,
    providers: [{ id: 'ai', name: 'Provider' }],
    defaultProviderId: 'ai',
    content: 'Stored document body',
    aiRequest: undefined as unknown as RouteHandle,
    ...initial,
  }
  apiFake.on('GET /api/v1/q/:doc', (request) => apiFake.ok({ qa: { doc_id: lastSegment(request), status: 'pending', items: server.items } }))
  // The body route is registered after the record route: a later route wins, and `content` also fits `:id`.
  apiFake.on('GET /api/v1/documents/:id', (request) =>
    server.documentFails ? serverError() : apiFake.ok({ doc_id: lastSegment(request), title: server.title, group_disposed: server.groupDisposed }))
  apiFake.on('GET /api/v1/documents/content', () => apiFake.ok({ content: server.content }))
  apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ active: false }))
  apiFake.on('GET /api/v1/ai-invoke/providers', () => apiFake.ok({ providers: server.providers, default_provider_id: server.defaultProviderId }))
  server.aiRequest = apiFake.on('POST /api/v1/q/:doc/items/:item/answers/ai-request', apiFake.ok({ ok: true, run_id: 'run-1', status: 'started' }))
  return server
}

/** The document the question rows are drawn for, as the open-question list names it. */
export const questionTarget = { projectId: 'p', flowId: 'p.m.1', docId: QUESTION_DOC_ID, docType: 'T', cardDocuments: [], readOnly: null }

/** The open-question snapshot row of the first question; its own title is never shown. */
export const questionRow = { doc_id: QUESTION_DOC_ID, seq: 7, title: 'Question title from open items', type_code: 'T' }
