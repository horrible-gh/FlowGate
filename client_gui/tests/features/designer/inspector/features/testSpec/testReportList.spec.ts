import { describe, expect, it, afterEach } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { mountApp } from '@testkit/mount/mountApp'
import { docTestCardServer, docTestCardView } from '@testkit/seed/features/designer/inspector/features/testSpec/docTestCardServer'
import { decisionProviderFlow, decisionProviderNode, decisionProviderTarget } from '@testkit/seed/features/designer/inspector/parts/decisionProviders'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { testSpecOverallCommentSave, toTestSpecDocument, type DocumentInfo } from '@/features/document'
import { documentIoView, documentLockedType } from '@/features/documentWindow/documentIoModel'
import { testDocumentStructured, testReportPlannedRows, testReportTextRows } from '@/features/documentWindow/specialDocumentModel'
import {
  requestTestCardReport, requestTestCardScenario, testCardScenarioRequest,
} from '@/features/designer/inspector/features/testSpec/testCardSession'
import TestCardWindowHost from '@/features/designer/inspector/features/testSpec/TestCardWindowHost.vue'
import ReportWindow from '@/features/designer/inspector/features/testSpec/windows/ReportWindow.vue'
import ScenarioWindow from '@/features/designer/inspector/features/testSpec/windows/ScenarioWindow.vue'

const record = (typeCode: string): DocumentInfo => ({
  docId: 'd', projectId: 'p', groupId: 'g', typeCode, seq: 1, title: 't', status: 'open', docReviewStatus: null, revisionNo: 0,
  rejectionReason: null, supersededBy: null, updatedAt: null, isEditable: true,
}) as DocumentInfo

describe('the Canvas report button opens the report window', () => {
  const requestOfCard = { projectId: 'p_provider', flowId: decisionProviderFlow, nodeKey: decisionProviderNode }

  afterEach(() => { testCardScenarioRequest.value = null })

  it('asks for the report window, not the scenario one', async () => {
    docTestCardServer(['instruction', 'report'], ['TC-1'])
    const card = decisionProviderTarget('TS', ['instruction', 'report'])
    const { wrapper } = await mountApp(TestCardWindowHost, { props: { target: card } })
    requestTestCardReport(requestOfCard)
    await waitUntil(() => wrapper.findComponent(ReportWindow).exists())
    expect(wrapper.findComponent(ScenarioWindow).exists()).toBe(false)
    expect(testCardScenarioRequest.value).toBeNull()
    wrapper.unmount()
  })

  it('waits until the report can open', async () => {
    docTestCardServer(['scenario'], ['TC-1'])
    const gate = apiFake.hold()
    apiFake.on('GET /api/v1/documents/:doc/test-document', gate.reply)
    const card = decisionProviderTarget('TS', ['scenario'])
    const { wrapper } = await mountApp(TestCardWindowHost, { props: { target: card } })
    requestTestCardReport(requestOfCard)
    await settle(2)
    expect(wrapper.findComponent(ReportWindow).exists()).toBe(false)
    gate.release(apiFake.ok({
      ...docTestCardView(['TC-1']),
      latest_result: {
        run_id: 'old-run', status: 'passed', overall: 'PASS',
        created_at: '2026-11-04T10:00:00+09:00', finished_at: '2026-11-04T10:05:00+09:00',
        summary: { counts: { pass: 1, fail: 0, blocked: 0, not_run: 0 } },
        cases: [{ case_id: 'TC-1', status: 'PASS' }],
      },
    }))
    await waitUntil(() => wrapper.findComponent(ReportWindow).exists())
    wrapper.unmount()
  })

  it('keeps the scenario request as it was', async () => {
    docTestCardServer(['scenario'], ['TC-1'])
    const card = decisionProviderTarget('TS', ['scenario'])
    const { wrapper } = await mountApp(TestCardWindowHost, { props: { target: card } })
    requestTestCardScenario(requestOfCard)
    await waitUntil(() => wrapper.findComponent(ScenarioWindow).exists())
    wrapper.unmount()
  })
})

describe('a TSR in the document window', () => {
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

describe('the overall comment', () => {
  it('is sent to the TS result entry as overall_comment with no result', async () => {
    const write = apiFake.on('POST /api/v1/documents/test-results', apiFake.ok({ ok: true }))
    await testSpecOverallCommentSave('ts-1', '총평')
    expect(write.requests).toHaveLength(1)
    expect(write.requests[0]!.body).toEqual({ doc_id: 'ts-1', results: [], overall_comment: '총평' })
    await settle()
  })
})
