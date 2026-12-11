import { beforeEach, describe, expect, it } from 'vitest'
import { DOCUMENTS_EVENTS } from '@/features/designer/inspector/features/documents/useDocuments'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  documentsFind,
  documentsMountTab,
  documentsResetWindows,
} from '@testkit/seed/features/designer/inspector/features/documents/documentsScreen'
import {
  documentsGraphId,
  documentsSequenceBody,
  documentsSequenceFlow,
  documentsSequenceId,
  documentsServer,
  type DocumentsServer,
} from '@testkit/seed/features/designer/inspector/features/documents/documentsServer'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let server: DocumentsServer

beforeEach(() => {
  documentsResetWindows()
  server = documentsServer()
})

/** The document as the server keeps it before its rejection. */
const PENDING_BODY = { ...documentsSequenceBody, doc_review_status: 'pending_review', rejection_reason: null, rejection_history: [] }

describe('the documents tab following the server events', () => {
  it('reads again on its document events (coalesced) and shows the new state, and ignores other documents', async () => {
    const clock = fakeClock()
    server.documents.set(documentsSequenceId, PENDING_BODY)
    const { wrapper, frames } = await documentsMountTab(targetOf(SELECTIONS.sequence))
    const receive = async (type: string, docId: string | null) => {
      frames.emit(type, { docId, groupId: documentsSequenceFlow })
      await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
      await settle()
    }
    const review = () => documentsFind(wrapper, 'documents-current-review').text()
    expect(review()).toBe('검수 대기')

    server.documents.set(documentsSequenceId, documentsSequenceBody)
    await receive('doc_review_status_changed', 'flowgate.v02.0048.0013-TR')
    expect(review()).toBe('검수 대기')

    frames.emit('doc_review_status_changed', { docId: documentsSequenceId, groupId: documentsSequenceFlow })
    await receive('ai_review_arrived', documentsSequenceId)
    expect(review()).toBe('반려됨')
    expect(documentsFind(wrapper, 'documents-rejection-reason').text()).toBe('반려 사유: 구조 검사 누락')

    server.documents.set(documentsSequenceId, PENDING_BODY)
    await receive('document_explorer_refresh', null)
    expect(review()).toBe('검수 대기')
  })

  it('reads again once for two frames inside the window, and not before the window has passed', async () => {
    const clock = fakeClock()
    const { wrapper, frames } = await documentsMountTab(targetOf(SELECTIONS.sequence))
    server.documents.set(documentsSequenceId, PENDING_BODY)
    frames.emit('doc_review_status_changed', { docId: documentsSequenceId })
    frames.emit('ai_review_arrived', { docId: documentsSequenceId })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS - 1)
    await settle()
    expect(documentsFind(wrapper, 'documents-current-review').text()).toBe('반려됨')
    await clock.advance(1)
    await settle()
    expect(documentsFind(wrapper, 'documents-current-review').text()).toBe('검수 대기')
  })

  it('listens to the document events only', async () => {
    const { frames } = await documentsMountTab(targetOf(SELECTIONS.sequence))
    const [connection] = frames.connections()
    expect([...DOCUMENTS_EVENTS]).toEqual(['doc_review_status_changed', 'ai_review_arrived', 'document_explorer_refresh'])
    for (const event of DOCUMENTS_EVENTS) expect(frames.listened(connection, event), event).toBe(1)
    expect(frames.listened(connection, 'qna_q_registered')).toBe(0)
  })

  it("does not let a slow answer for the previous Node cover the new Node's document", async () => {
    const release = server.holdReads(documentsSequenceId)
    const { wrapper } = await documentsMountTab(targetOf(SELECTIONS.sequence))
    await wrapper.setProps({ target: targetOf(SELECTIONS.graph) })
    await settle()
    release()
    await settle()
    expect(documentsFind(wrapper, 'documents-current').attributes('data-doc')).toBe(documentsGraphId)
    expect(documentsFind(wrapper, 'documents-current-title').text()).toBe('테스트 지시')
    expect(documentsFind(wrapper, 'documents-slot').exists()).toBe(false)
    expect(documentsFind(wrapper, 'documents-rejections').exists()).toBe(false)
  })
})
