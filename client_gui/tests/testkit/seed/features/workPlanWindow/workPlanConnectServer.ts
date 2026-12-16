// A server for the work plan edit window opened from the Inspector: the plan's read and save, the AI activity read and the
// pre-instruction upload, with the requests they got, and the reset of the windows kept between tests.
import { setCurrentUser } from '@/core/auth/currentUser'
import { forgetWorkPlanOpeners } from '@/features/designer/inspector/openDocument'
import { closeAllDocumentWindows, closeAllSlotWriteWindows } from '@/features/documentWindow'
import { closeAllWorkPlanEditWindows } from '@/features/workPlanWindow'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { PLAN_DOC, planReadAnswer } from '@testkit/seed/features/workPlanWindow/workPlanWindowData'

const copy = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T

/** A plan body as the save route sees it: its steps carry the card ids the server gives. */
type PlanBody = Record<string, any> & { steps: Record<string, any>[] }

export interface SavedPlan {
  base_revision_no: number
  body: PlanBody
}

export interface ConnectServer {
  /** The read answer of the plan; replace it (its `revision_no` too) to change the next reads. */
  answer: Record<string, any>
  /** The next save is answered with this reply (once) instead of being applied. */
  refuseNextSave: (reply: Reply) => void
  reads: () => RecordedRequest[]
  /** Every save sent, in order, applied or refused. */
  saves: () => SavedPlan[]
  /** The plan body the server stored with the last applied save (new steps carry their card id), or null before one. */
  storedBody: () => PlanBody | null
  /** The pre-instruction file uploads sent, in order. */
  uploads: () => RecordedRequest[]
}

/** The reference the server gives an uploaded pre-instruction file. */
const referenceOf = (name: string) => ({ doc_id: PLAN_DOC, filename: `__wp_pre_instruction__T-1__${name}`, original_filename: name, content_sha256: 'b'.repeat(64) })

/**
 * Forget the windows, the noted Flow verdicts and the signed-in user of an earlier test, then answer the plan's routes. Every other
 * read of the API is "not found".
 */
export function connectServer(): ConnectServer {
  closeAllWorkPlanEditWindows()
  closeAllDocumentWindows()
  closeAllSlotWriteWindows()
  forgetWorkPlanOpeners()
  setCurrentUser(null)
  answerReadsNotFound()
  let refusal: Reply | null = null
  let stored: PlanBody | null = null
  const server: ConnectServer = {
    answer: planReadAnswer(),
    refuseNextSave: (reply) => {
      refusal = reply
    },
    reads: () => readRoute.requests,
    saves: () => saveRoute.requests.map((request) => request.body as SavedPlan),
    storedBody: () => stored,
    uploads: () => uploadRoute.requests,
  }
  const readRoute = apiFake.on('GET /api/v1/documents/:doc/work-plan', () => apiFake.ok(copy(server.answer)))
  const saveRoute = apiFake.on('PUT /api/v1/documents/:doc/work-plan', (request) => {
    if (refusal) {
      const reply = refusal
      refusal = null
      return reply
    }
    const sent = request.body as SavedPlan
    stored = copy(sent.body)
    for (const step of stored.steps) if (!step.card_id) step.card_id = `new_${step.pair_role === 'result' ? step.pair_key : step.key}`
    server.answer = { ...server.answer, body: stored, revision_no: sent.base_revision_no + 1 }
    return apiFake.ok({ ok: true, ...copy(server.answer) })
  })
  const uploadRoute = apiFake.on('POST /api/v1/documents/:doc/work-plan/pre-instruction-attachments', (request) =>
    apiFake.ok({ ok: true, reference: referenceOf((request.body as { file: File }).file.name) }),
  )
  apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ active: false }))
  return server
}
