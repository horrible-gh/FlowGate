// The server calls of the test evidence delete requests as the chat's request line and windows use them.
import type { FileRequestService } from '@/features/conversation'
import {
  evidenceDeleteErrorOf, evidenceDeleteRequestContent, evidenceDeleteRequestDecide, evidenceDeleteRequestDecideMany, evidenceDeleteRequestPreview,
  type EvidenceDeleteDecision,
} from './api'

const decisionOf = (decision: 'accept' | 'reject'): EvidenceDeleteDecision => (decision === 'accept' ? 'delete' : 'reject')

export const evidenceFileRequests: FileRequestService = {
  decide: (request, decision) => evidenceDeleteRequestDecide(request.id, decisionOf(decision)),
  async decideMany(decision, requests) {
    return { bulk: await evidenceDeleteRequestDecideMany(decisionOf(decision), requests.map(({ id }) => id)) }
  },
  async preview(request) {
    const read = await evidenceDeleteRequestPreview(request.id)
    if (read.kind === 'image') return { kind: 'image', image: read.src }
    return read.kind === 'text' ? { ...read, truncated: false } : read
  },
  download: async (request) => ({ blob: await evidenceDeleteRequestContent(request.id), name: request.filename }),
  refusalOf: (error) => ({ code: evidenceDeleteErrorOf(error), target: null }),
}
