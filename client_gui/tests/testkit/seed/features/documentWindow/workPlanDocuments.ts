// Server replies of the document read, the work plan read and the document download, answered from a record per document.
import { apiFake, type Reply, type RouteHandle } from '@testkit/network/apiFake'
import { notFound, httpError } from '@testkit/network/httpErrors'
import { hiddenPlanBody, readAnswer } from '@testkit/seed/features/workPlanWindow/workPlanFixtures'

const READ = 'GET /api/v1/documents/:doc'
const PLAN = 'GET /api/v1/documents/:doc/work-plan'
const DOWNLOAD = 'GET /api/v1/document/:doc/download'

export interface WorkPlanDocuments {
  /** The record the document read answers with, per document id. */
  records: Record<string, Record<string, unknown>>
  /** A status the document read answers with for a document; `'hold'` leaves that read unanswered. */
  access: Record<string, number | 'hold'>
  /** The answer of the work plan read; replace `reply` to change what the read gives. */
  plan: { reply: () => Reply }
  releaseHeldReads: () => void
  readRoute: RouteHandle
  planRoute: RouteHandle
  downloadRoute: RouteHandle
}

export function workPlanDocuments(): WorkPlanDocuments {
  const records: Record<string, Record<string, unknown>> = {}
  const access: Record<string, number | 'hold'> = {}
  const held = new Map<string, ReturnType<typeof apiFake.hold>>()
  const plan = { reply: (): Reply => apiFake.ok(readAnswer({ body: hiddenPlanBody() })) }
  return {
    records,
    access,
    plan,
    releaseHeldReads: () => {
      for (const [docId, gate] of held) {
        const record = records[docId]
        gate.release(record ? apiFake.ok({ ...record, download_available: true }) : notFound())
      }
      held.clear()
    },
    readRoute: apiFake.on(READ, (request) => {
      const docId = request.path.split('/').pop() ?? ''
      const status = access[docId]
      if (status === 'hold') {
        let gate = held.get(docId)
        if (!gate) { gate = apiFake.hold(); held.set(docId, gate) }
        return gate.reply
      }
      if (status) return httpError(status)
      const record = records[docId]
      return record ? apiFake.ok({ ...record, download_available: true }) : notFound()
    }),
    planRoute: apiFake.on(PLAN, () => plan.reply()),
    downloadRoute: apiFake.on(DOWNLOAD, apiFake.ok('# md')),
  }
}
