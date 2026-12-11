import { beforeEach, describe, expect, it } from 'vitest'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { type Reply } from '@testkit/network/apiFake'
import { httpError, networkError, notFound } from '@testkit/network/httpErrors'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  documentsFind,
  documentsMountTab,
  documentsPaneState,
  documentsResetWindows,
} from '@testkit/seed/features/designer/inspector/features/documents/documentsScreen'
import {
  documentsPassRetries,
  documentsPreviousId,
  documentsSequenceId,
  documentsServer,
  type DocumentsServer,
} from '@testkit/seed/features/designer/inspector/features/documents/documentsServer'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

let server: DocumentsServer

beforeEach(() => {
  documentsResetWindows()
  server = documentsServer()
})

// [case, the server's refusal, the reason shown]
const REFUSALS: [string, Reply, string][] = [
  ['404', notFound('Document not found'), '문서를 찾을 수 없습니다.'],
  ['403', httpError(403, { detail: { code: 'permission_denied' } }), '이 문서를 볼 권한이 없습니다.'],
  ['409', httpError(409, { detail: { code: 'GROUP_DISPOSED' } }), '문서 정보를 불러오지 못했습니다.'],
  ['network', networkError(), '서버에 연결하지 못했습니다.'],
]

describe('the documents tab when the document cannot be read', () => {
  // Only a dropped connection waits: the shared API sends the read again after growing waits before it gives up.
  it.each(REFUSALS)('%s: shows the reason with a retry, keeps the Canvas values and the open button, and the retry shows the document', async (_name, reply, message) => {
    const clock = fakeClock()
    server.fail(documentsSequenceId, reply)
    const { wrapper } = await documentsMountTab(targetOf(SELECTIONS.sequence))
    await documentsPassRetries(clock)
    await settle()
    expect(documentsPaneState(wrapper).attributes('data-state')).toBe('error')
    expect(documentsPaneState(wrapper).text()).toContain(message)
    expect(documentsFind(wrapper, 'documents-current-title').text()).toBe('T#1 결과 레포트')
    expect(documentsFind(wrapper, 'documents-open').exists()).toBe(true)

    server.heal(documentsSequenceId)
    await documentsFind(wrapper, 'inspector-pane-retry').trigger('click')
    await settle()
    expect(documentsPaneState(wrapper).exists()).toBe(false)
    expect(documentsFind(wrapper, 'documents-current-title').text()).toBe('작업레포트 — T#1')
    // After a dropped connection the recovery probe is still pending: let it finish before the test ends.
    await restoreConnection(clock)
  })

  it('keeps the last data on show and says why when a read after a server event fails', async () => {
    const clock = fakeClock()
    const { wrapper, frames } = await documentsMountTab(targetOf(SELECTIONS.sequence))
    server.fail(documentsSequenceId, networkError())
    frames.emit('doc_review_status_changed', { docId: documentsSequenceId })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await documentsPassRetries(clock)
    await settle()
    expect(documentsPaneState(wrapper).attributes('data-state')).toBe('error')
    expect(documentsPaneState(wrapper).text()).toContain('서버에 연결하지 못했습니다.')
    expect(documentsFind(wrapper, 'documents-current-title').text()).toBe('작업레포트 — T#1')
    expect(documentsFind(wrapper, 'documents-rejection-reason').exists()).toBe(true)
    await restoreConnection(clock)
  })

  it('lists a superseded document that cannot be read by its id and shows the rest of the tab', async () => {
    server.fail(documentsPreviousId, notFound('Document not found'))
    const { wrapper } = await documentsMountTab(targetOf(SELECTIONS.sequence))
    const item = wrapper.get('[data-test="documents-previous-item"]')
    expect(item.attributes('data-state')).toBe('missing')
    expect(item.text()).toContain(documentsPreviousId)
    expect(documentsFind(wrapper, 'documents-previous-missing').text()).toBe('불러오지 못한 문서')
    expect(documentsPaneState(wrapper).exists()).toBe(false)
    expect(documentsFind(wrapper, 'documents-current-title').text()).toBe('작업레포트 — T#1')
  })
})
