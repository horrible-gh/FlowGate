import { beforeEach, describe, expect, it } from 'vitest'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  documentsFind,
  documentsMountTab,
  documentsPaneState,
  documentsResetWindows,
  documentsTexts,
} from '@testkit/seed/features/designer/inspector/features/documents/documentsScreen'
import {
  documentsGraphId,
  documentsPreviousId,
  documentsSequenceId,
  documentsServer,
  type DocumentsServer,
} from '@testkit/seed/features/designer/inspector/features/documents/documentsServer'

// What the documents tab shows for the sequence and graph fixtures: the server answers go through the real readers.

let server: DocumentsServer

beforeEach(() => {
  documentsResetWindows()
  server = documentsServer()
})

const readPaths = (): string[] => [...new Set(server.reads().map((request) => request.path))].sort()

describe('the documents tab with the document read', () => {
  it('shows the sequence document, its rejection reason and history, the AI review, the slot and the superseded document', async () => {
    const { wrapper } = await documentsMountTab(targetOf(SELECTIONS.sequence))
    expect(readPaths()).toEqual([`/api/v1/documents/${documentsPreviousId}`, `/api/v1/documents/${documentsSequenceId}`])

    expect(documentsFind(wrapper, 'documents-current').attributes('data-doc')).toBe(documentsSequenceId)
    expect(documentsFind(wrapper, 'documents-current-type').text()).toBe('TR')
    expect(documentsFind(wrapper, 'documents-current-seq').text()).toBe('#11')
    expect(documentsFind(wrapper, 'documents-current-title').text()).toBe('작업레포트 — T#1')
    expect(documentsFind(wrapper, 'documents-current-review').text()).toBe('반려됨')
    expect(documentsFind(wrapper, 'documents-current-review').attributes('data-tone')).toBe('danger')
    expect(documentsFind(wrapper, 'documents-current-status').text()).toBe('문서 상태 open')
    expect(documentsFind(wrapper, 'documents-current-revision').text()).toBe('rev 2')
    expect(documentsFind(wrapper, 'documents-current-ai-review').text()).toBe('AI 검수 이력 있음')
    expect(documentsFind(wrapper, 'documents-rejection-reason').text()).toBe('반려 사유: 구조 검사 누락')

    expect(documentsTexts(wrapper, 'documents-rejection')).toEqual([
      '2026-10-09 15:00구조 검사 누락',
      '2026-10-09 14:10테스트 결과 누락AI 응답: 테스트 결과를 추가했습니다.',
    ])

    expect(documentsFind(wrapper, 'documents-slot').exists()).toBe(true)
    expect(documentsFind(wrapper, 'documents-slot-order').text()).toBe('4')
    expect(documentsFind(wrapper, 'documents-slot-type').text()).toBe('TR')
    expect(documentsFind(wrapper, 'documents-slot-label').text()).toBe('T#1 결과')
    expect(documentsFind(wrapper, 'documents-slot-derived_status').text()).toBe('in_progress')
    expect(documentsFind(wrapper, 'documents-slot-wp_card').text()).toBe('c_t1')
    expect(documentsFind(wrapper, 'documents-slot-protected').exists()).toBe(false)
    expect(documentsFind(wrapper, 'documents-run').exists()).toBe(false)

    const previous = wrapper.findAll('[data-test="documents-previous-item"]')
    expect(previous.map((item) => [item.attributes('data-doc'), item.attributes('data-state')])).toEqual([[documentsPreviousId, 'ready']])
    expect(previous[0].text()).toContain('작업레포트 — T#1 (1차)')
    expect(previous[0].text()).toContain('#9')

    expect(documentsPaneState(wrapper).exists()).toBe(false)
    // No prose line; where editing happens is the open button's hover text, which says only that the document opens.
    expect(documentsFind(wrapper, 'documents-edit-hint').exists()).toBe(false)
    expect(documentsFind(wrapper, 'documents-open').attributes('title')).toBe('문서 열기')
  })

  it('shows the graph document and the node run, with no slot, no rejection and no previous document', async () => {
    const { wrapper } = await documentsMountTab(targetOf(SELECTIONS.graph))
    expect(readPaths()).toEqual([`/api/v1/documents/${documentsGraphId}`])
    expect(documentsFind(wrapper, 'documents-current-title').text()).toBe('테스트 지시')
    expect(documentsFind(wrapper, 'documents-current-seq').text()).toBe('#7')
    expect(documentsFind(wrapper, 'documents-current-review').text()).toBe('승인됨')
    expect(documentsFind(wrapper, 'documents-current-ai-review').exists()).toBe(false)
    expect(documentsFind(wrapper, 'documents-rejection-reason').exists()).toBe(false)
    expect(documentsFind(wrapper, 'documents-run-status').text()).toBe('completed')
    expect(documentsFind(wrapper, 'documents-run-opened_at').text()).toBe('2026-10-09 01:00')
    expect(documentsFind(wrapper, 'documents-run-finished_at').text()).toBe('2026-10-09 01:20')
    expect(documentsFind(wrapper, 'documents-run-result_doc').text()).toBe(documentsGraphId)
    expect(documentsFind(wrapper, 'documents-run-open').exists()).toBe(false)
    expect(documentsFind(wrapper, 'documents-slot').exists()).toBe(false)
    expect(documentsFind(wrapper, 'documents-rejections').exists()).toBe(false)
    expect(documentsFind(wrapper, 'documents-previous').exists()).toBe(false)
  })

  it('shows the Canvas values and draws no loading state until the read answers', async () => {
    server.holdReads(documentsSequenceId)
    const { wrapper } = await documentsMountTab(targetOf(SELECTIONS.sequence))
    expect(documentsFind(wrapper, 'documents-current-title').text()).toBe('T#1 결과 레포트')
    expect(documentsFind(wrapper, 'documents-current-review').text()).toBe('검수 대기')
    expect(documentsFind(wrapper, 'documents-current-seq').exists()).toBe(false)
    expect(documentsPaneState(wrapper).exists()).toBe(false)
    expect(wrapper.find('[role="status"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="documents-previous-item"]').map((item) => item.attributes('data-state'))).toEqual(['pending'])
    expect(documentsFind(wrapper, 'documents-open').exists()).toBe(true)
  })

  it('draws no pair slot, result slot or write line, and gives each document line its upload and download before its open button', async () => {
    const { wrapper } = await documentsMountTab(targetOf(SELECTIONS.sequence))
    expect(wrapper.text()).not.toMatch(/작성\s*$|결과 슬롯|지시서/)
    const io = [
      ['', undefined, '파일 내용으로 문서 전체를 교체'],
      ['', undefined, '서버에 저장된 문서를 파일로 받기'],
    ]
    expect(wrapper.findAll('button').map((button) => [button.text(), button.attributes('data-icon'), button.attributes('title')])).toEqual([
      ...io,
      ['', 'document', '문서 열기'],
      ...io,
      ['', 'document', '문서 열기'],
    ])
  })
})
