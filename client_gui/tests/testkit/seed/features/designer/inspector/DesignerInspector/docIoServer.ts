// A server for the upload and download buttons on the Inspector's document lines: the document read the buttons judge by, the
// Markdown download, the stored plan body, and the card document routes an upload saves through.
import type { VueWrapper } from '@vue/test-utils'
import type { FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { CARD_SETTINGS_ROUTE, cardGraph, cardSettingsBody, mountCardFrame } from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { workPlanDocument } from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanInspectorData'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { cardDocumentReplies, type CardDocumentReplies } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

export const docIoFlow = 'flowgate.v02.0068'
/** The id of a document of the Flow. */
export const docIoDoc = (key: string, type: string): string => `${docIoFlow}.${key}-${type}`

/** The stored body of the plan the plan card shows. */
export const docIoPlanBody = { wp_version: 2, binding: 'advisory', steps: [] }

export interface DocIoServer {
  /** The document reads, the Markdown downloads and the stored plan reads sent so far. */
  documentReads(): RecordedRequest[]
  downloads(): RecordedRequest[]
  planReads(): RecordedRequest[]
  /** The card document routes an upload saves through. */
  cards: CardDocumentReplies
}

const docIdOf = (request: RecordedRequest, index: number): string => decodeURIComponent(request.path.split('/')[index] ?? '')

/** Answer the reads of a card with document lines (every document editable and downloadable; `-WP` ids are work plans). */
export function docIoServer(): DocIoServer {
  answerReadsNotFound()
  apiFake.on(CARD_SETTINGS_ROUTE, apiFake.ok(cardSettingsBody()))
  const documents = apiFake.on('GET /api/v1/documents/:doc', (request) => {
    const docId = docIdOf(request, 4)
    return apiFake.ok({
      doc_id: docId,
      project_id: 'flowgate',
      group_id: docIoFlow,
      type_code: docId.split('-').pop(),
      title: '',
      status: 'draft',
      is_editable: true,
      download_available: true,
      group_disposed: false,
    })
  })
  const downloads = apiFake.on('GET /api/v1/document/:doc/download', apiFake.ok('# r'))
  const plans = apiFake.on('GET /api/v1/documents/:doc/work-plan', (request) =>
    apiFake.ok({ ...workPlanDocument({ doc_id: docIdOf(request, 4), revision_no: 4, stored_path: 'x.json', steps: [] }), body: docIoPlanBody }),
  )
  const cards = cardDocumentReplies(() => ({ content: 'x' }), () => undefined)
  return { documentReads: () => documents.requests, downloads: () => downloads.requests, planReads: () => plans.requests, cards }
}

/** Mount the Frame on a card of the Flow (an unassigned draft) and wait until its reads are answered. */
export async function docIoMountFrame(node: FlowGraphNode): Promise<VueWrapper> {
  const frames = projectEventFrames()
  const wrapper = await mountCardFrame(node, cardGraph(node, 'draft', 'unassigned', null, docIoFlow))
  frames.open()
  await settle(2)
  return wrapper
}
