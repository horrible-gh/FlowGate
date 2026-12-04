// F81-23 (flowgate.v02test.0081.0045-T): a test report is the result list wherever it opens — the Canvas 레포트 button
// opens the report window, a TSR in the document window is the list (never its Markdown) with no edit, and the
// report window saves one overall comment.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick, ref } from 'vue'
import { testSpecOverallCommentSave, toTestSpecDocument, type DocumentInfo } from '@/features/document'
import { documentIoView, documentLockedType } from '@/features/documentWindow/documentIoModel'
import { testDocumentStructured, testReportPlannedRows, testReportTextRows } from '@/features/documentWindow/specialDocumentModel'
import { requestTestCardReport, requestTestCardScenario, testCardScenarioRequest } from '@/features/designer/inspector/features/testSpec/testCardSession'
import TestCardWindowHost from '@/features/designer/inspector/features/testSpec/TestCardWindowHost.vue'

const fixture = vi.hoisted(() => ({ canOpen: null as any, openWindow: vi.fn(() => true), post: vi.fn(async () => ({ data: { ok: true } })) }))
vi.mock('@shared/api', async (importOriginal) => ({ ...(await importOriginal<object>()), postRequest: fixture.post }))
vi.mock('@/features/designer/inspector/features/testSpec/useTestCard', async () => {
  const { computed } = await import('vue')
  return {
    useTestCard: (target: () => unknown) => computed(() => target()
      ? { canOpen: (kind: string) => !!fixture.canOpen.value?.[kind], openWindow: fixture.openWindow, windows: {} }
      : null),
  }
})

const target = (nodeId: string) => ({ projectId: 'p1', flowId: 'f1', nodeId, nodeType: 'document', cardDocuments: [] }) as never
const record = (typeCode: string): DocumentInfo => ({
  docId: 'd', projectId: 'p', groupId: 'g', typeCode, seq: 1, title: 't', status: 'open', docReviewStatus: null, revisionNo: 0,
  rejectionReason: null, supersededBy: null, updatedAt: null, isEditable: true,
}) as DocumentInfo

describe('F81-23 the Canvas 레포트 button opens the report window', () => {
  let wrapper: VueWrapper<any> | null = null
  beforeEach(() => { fixture.canOpen = ref({ scenario: true, report: true }); fixture.openWindow.mockClear(); testCardScenarioRequest.value = null })
  afterEach(() => { wrapper?.unmount(); wrapper = null; testCardScenarioRequest.value = null })

  it('asks for the report window, not the scenario one', async () => {
    wrapper = mount(TestCardWindowHost, { props: { target: target('gn_t') } })
    requestTestCardReport({ projectId: 'p1', flowId: 'f1', nodeKey: 'gn_t' }); await nextTick(); await flushPromises()
    expect(fixture.openWindow).toHaveBeenCalledWith('report')
    expect(fixture.openWindow).not.toHaveBeenCalledWith('scenario')
    expect(testCardScenarioRequest.value).toBeNull()
  })
  it('waits until the report can open', async () => {
    fixture.canOpen.value = { scenario: true, report: false }
    wrapper = mount(TestCardWindowHost, { props: { target: target('gn_t') } })
    requestTestCardReport({ projectId: 'p1', flowId: 'f1', nodeKey: 'gn_t' }); await nextTick(); await flushPromises()
    expect(fixture.openWindow).not.toHaveBeenCalled()
    fixture.canOpen.value = { scenario: true, report: true }; await nextTick(); await flushPromises()
    expect(fixture.openWindow).toHaveBeenCalledWith('report')
  })
  it('keeps the scenario request as it was', async () => {
    wrapper = mount(TestCardWindowHost, { props: { target: target('gn_t') } })
    requestTestCardScenario({ projectId: 'p1', flowId: 'f1', nodeKey: 'gn_t' }); await nextTick(); await flushPromises()
    expect(fixture.openWindow).toHaveBeenCalledWith('scenario')
  })
})

describe('F81-23 a TSR in the document window', () => {
  it('is the list whatever its contract', () => {
    expect(testDocumentStructured(toTestSpecDocument({ kind: 'TSR', doc_id: 'r', contract_version: 1 }))).toBe(true)
    expect(testDocumentStructured(toTestSpecDocument({ kind: 'TSR', doc_id: 'r', contract_version: null }))).toBe(true)
    expect(testDocumentStructured(toTestSpecDocument({ kind: 'TS', doc_id: 't', contract_version: 1 }))).toBe(false)
  })
  it('before its run lists the scenario cases, every one not run', () => {
    const ts = toTestSpecDocument({ kind: 'TS', doc_id: 't', contract_version: 2, cases: [{ case_id: 'TC-1', title: 'A', execution_mode: 'automated' }, { case_id: 'TC-2', title: 'B', execution_mode: 'manual' }] })
    expect(testReportPlannedRows(ts).map((row) => [row.caseId, row.title, row.result])).toEqual([['TC-1', 'A', 'not_run'], ['TC-2', 'B', 'not_run']])
    expect(testReportPlannedRows(null)).toEqual([])
  })
  it('of contract 1 keeps the cases and results its saved text has', () => {
    const legacy = [
      '---', 'title: 테스트 레포트', '---', '# 테스트 레포트 — 로그인', '', '## 준비 단계', '',
      '| 단계 | 종류 | 명령 | 결과 | 소요 |', '|---|---|---|---|---|', '| S1 | 준비 | npm ci | ok | 1.0s |', '',
      '## 케이스별 결과', '', '| 케이스 | 이름 | 결과 | exit | 소요 |', '|---|---|---|---|---|',
      '| TC-1 | 로그인 성공 | pass | 0 | 1.2s |', '| TC-2 | 잘못된 암호 \\| 거절 | fail | 1 | 0.4s |', '| TC-3 | 느린 응답 | timeout |  | 30.0s |', '',
      '## 출력 발췌', '', '### TC-1: 로그인 성공 (pass, 1.2s)',
    ].join('\n')
    expect(testReportTextRows(legacy)!.map((row) => [row.caseId, row.title, row.result])).toEqual([
      ['TC-1', '로그인 성공', 'pass'], ['TC-2', '잘못된 암호 | 거절', 'fail'], ['TC-3', '느린 응답', 'fail'],
    ])
    expect(testReportTextRows('| Case | Name | Result | exit | Duration |\n|---|---|---|---|---|\n| C-1 | A | pass | 0 | 0.1s |')!
      .map((row) => [row.caseId, row.result])).toEqual([['C-1', 'pass']])
  })
  it('with no case table in its text is left to the scenario list', () => {
    expect(testReportTextRows('# 테스트 레포트 — 로그인\n\n본문')).toBeNull()
    expect(testReportTextRows('')).toBeNull()
  })
  it('has no edit and no upload, as a TR2', () => {
    expect(documentLockedType('TSR')).toBe(true)
    expect(documentLockedType(' tsr ')).toBe(true)
    expect(documentLockedType('TR2')).toBe(true)
    expect(documentLockedType('TS')).toBe(false)
    expect(documentIoView({ state: 'READY', record: record('TSR'), uploadDenied: false }, false, false).upload.reason).toBe('locked')
    expect(documentIoView({ state: 'READY', record: record('TS'), uploadDenied: false }, false, false).upload.enabled).toBe(true)
  })
})

describe('F81-23 the overall comment', () => {
  it('is sent to the TS result entry as overall_comment with no result', async () => {
    fixture.post.mockClear()
    await testSpecOverallCommentSave('ts-1', '총평')
    expect(fixture.post).toHaveBeenCalledWith('/api/v1/documents/test-results', { doc_id: 'ts-1', results: [], overall_comment: '총평' })
  })
})
