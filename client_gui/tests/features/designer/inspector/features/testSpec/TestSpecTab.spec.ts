// The test section of a TS / TSR / legacy TS in the Inspector: its reading (state, verdict, counts, recent runs, the open
// buttons, a failed read with its retry), ▶ Run (busy, the read again, the refusals of the start) and ■ Cancel (cancelling
// until the server's finish event, the refusals of the cancel).
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import TestSpecTab from '@/features/designer/inspector/features/testSpec/TestSpecTab.vue'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { closeAllDocumentWindows, documentWindowList } from '@/features/documentWindow'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { windowOpenCapture, type WindowOpenCapture } from '@testkit/browser/windowOpenCapture'
import { mountApp } from '@testkit/mount/mountApp'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  LEGACY_TS_NODE, TSR_DOC, TSR_NODE, TS_DOC, liveRun,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import {
  OTHER_TS, click, el, emitFrame, historyRuns, isDisabled, otherTsTarget, reasonOf, stateOfPage, tabTarget, testSpecTabServer,
  textOf, type Page, type TestSpecTabServer,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecTabServer'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'

installInspectorFeatureMessages()

const VIEW_ROUTE = `GET /api/v1/documents/${TS_DOC}/test-document`
let server: TestSpecTabServer
let events: ProjectEventFrames
let capture: WindowOpenCapture
let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
  server = testSpecTabServer()
  // a probe of the connection answers at once when a failed request starts it
  apiFake.on('GET /auth/connection-check', apiFake.ok({}))
  events = projectEventFrames()
  capture = windowOpenCapture()
  closeAllDocumentWindows()
})

afterEach(() => {
  // no browser tab is ever opened by the section
  expect(capture.calls).toEqual([])
  closeAllDocumentWindows()
})

async function mountTab(target: InspectorTarget): Promise<Page> {
  const { wrapper } = await mountApp(TestSpecTab, { props: { target } })
  await settle(3)
  return wrapper as unknown as Page
}
const reads = (): RecordedRequest[] => server.calls('GET', '/test-document')
const activityReads = (): RecordedRequest[] => server.calls('GET', '/ai-invoke/active')
const runsOf = (): RecordedRequest[] => server.calls('POST', '/test-spec/runs')
const cancelsOf = (): RecordedRequest[] => server.calls('POST', '/cancel')
const FAILURE_PERMISSION = '권한이 없어 거절되었습니다. 관리자 또는 테스트 실행 권한이 필요합니다.'

describe('test section — reading', () => {
  it('a specification TS: one read of its test view; state, verdict, Case tally, counts, recent runs, ▶ Run and the open buttons', async () => {
    const w = await mountTab(tabTarget())
    expect(reads()).toHaveLength(1)
    expect(reads()[0]!.path).toContain(TS_DOC)
    expect(el(w, 'inspector-test-spec').attributes('data-form')).toBe('spec')
    expect(stateOfPage(w)).toBe('done')
    expect(textOf(w, 'test-spec-state')).toBe('확인 필요 1')
    // the scenario line is its state badge only — no case tally beside it.
    expect(el(w, 'test-card-scenario-summary').exists()).toBe(false)
    expect(el(w, 'test-card-instruction-summary').exists()).toBe(false)
    expect(el(w, 'test-card-report-summary').exists()).toBe(false)
    expect(await historyRuns(w)).toEqual(['tr_0'])
    expect(document.querySelector('[data-test="test-spec-history-row"][data-run="tr_0"]')?.textContent).toContain('통과 2 · 실패 0 · 막힘 0 · 미실행 1')
    expect(isDisabled(w, 'test-spec-run')).toBe(false)
    expect(el(w, 'test-spec-cancel').exists()).toBe(false)
    expect(el(w, 'test-spec-reason').exists()).toBe(false)
    expect(el(w, 'test-spec-open').exists()).toBe(true)
    expect(isDisabled(w, 'test-spec-open')).toBe(false)
    expect(el(w, 'test-spec-open-spec').exists()).toBe(false)
    expect(el(w, 'test-spec-gate').exists()).toBe(false)
  })

  it('a TSR: its TS’s runs, the test gate, ↗ Test instruction; ▶ Run runs its TS', async () => {
    const w = await mountTab(tabTarget('v01', TSR_NODE))
    expect(reads().some((request) => request.path.includes(TSR_DOC))).toBe(true)
    expect(el(w, 'test-spec-gate').exists()).toBe(false)
    expect(el(w, 'test-card-scenario-open').exists()).toBe(true)
    expect(el(w, 'test-spec-open-report').exists()).toBe(false)
    // A TSR's view carries no Cases: no tally, and the server judges what runs.
    expect(el(w, 'test-spec-tally').exists()).toBe(false)
    await click(w, 'test-spec-run')
    expect(runsOf()).toHaveLength(1)
    expect(runsOf()[0]!.path).toContain(TS_DOC)
    expect(stateOfPage(w)).toBe('queued')
  })

  it('opens the same authoring surface for an existing TS without the retired legacy notice', async () => {
    const w = await mountTab(tabTarget('v01', LEGACY_TS_NODE))
    expect(el(w, 'inspector-test-spec').attributes('data-form')).toBe('legacy')
    expect(w.find('[data-test="test-spec-legacy"]').exists()).toBe(false)
    expect(w.findAll('[data-slot]').map(row => row.attributes('data-slot'))).toEqual(['scenario', 'report'])
  })

  it('the scenario and report entries are connected; opening them is independent of execution', async () => {
    const w = await mountTab(tabTarget())
    expect(isDisabled(w, 'test-card-scenario-open')).toBe(false)
    expect(el(w, 'test-card-scenario-open').attributes('title')).not.toBe('연결 예정')
    await click(w, 'test-card-scenario-open')
    expect(isDisabled(w, 'test-spec-open')).toBe(false)
    expect(el(w, 'test-spec-open').attributes('title')).toBe('문서 열기')
    await click(w, 'test-spec-open')
    expect(documentWindowList()).toEqual([])
    expect(runsOf()).toHaveLength(0)
  })

  it.each([
    ['403', () => httpError(403, { detail: 'Permission denied' }), '이 문서의 테스트 정보를 볼 권한이 없습니다.'],
    ['404', () => httpError(404, { detail: 'Document not found: x' }), '문서를 찾을 수 없습니다.'],
    ['network', () => networkError(), '서버에 연결하지 못했습니다.'],
    ['500', () => httpError(500, { detail: 'boom' }), '테스트 실행 정보를 불러오지 못했습니다.'],
  ])('a failed read (%s) shows why with a retry that reads again', async (_label, refusal, text) => {
    // the refusal is given for every read until the test changes it; a network failure is retried by the transport
    apiFake.on(VIEW_ROUTE, refusal())
    if (_label === 'network') apiFake.on('GET /auth/connection-check', networkError())
    const w = await mountTab(tabTarget())
    for (let i = 0; i < 30 && (!el(w, 'inspector-pane-state').exists() || el(w, 'inspector-pane-state').attributes('data-state') !== 'error'); i += 1) {
      await clock.advance(1000)
      await settle(2)
    }
    expect(el(w, 'inspector-pane-state').attributes('data-state')).toBe('error')
    expect(w.text()).toContain(text)
    expect(isDisabled(w, 'test-spec-run')).toBe(true)
    const failed = reads().length
    apiFake.on(VIEW_ROUTE, apiFake.ok(server.view(TS_DOC)))
    if (_label === 'network') {
      // Connection recovery automatically rereads the document; the retry button goes away.
      await restoreConnection(clock)
      await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
      await waitUntil(() => expect(el(w, 'inspector-pane-state').exists()).toBe(false))
    } else await click(w, 'inspector-pane-retry')
    expect(reads().length).toBeGreaterThan(failed)
    expect(stateOfPage(w)).toBe('done')
  })
})

describe('test section — ▶ Run and ■ Cancel', () => {
  it('▶ Run starts once, waits busy, then reads the view and the guard again: queued, ■ Cancel instead of ▶ Run', async () => {
    const w = await mountTab(tabTarget())
    const release = server.hold('start')
    await el(w, 'test-spec-run').trigger('click')
    await settle(3)
    expect(runsOf()).toHaveLength(1)
    expect(isDisabled(w, 'test-spec-run')).toBe(true)
    await el(w, 'test-spec-run').trigger('click')
    await settle(3)
    expect(runsOf()).toHaveLength(1)
    release()
    await settle(3)
    expect(reads()).toHaveLength(2)
    expect(activityReads()).toHaveLength(2)
    expect(stateOfPage(w)).toBe('queued')
    expect(el(w, 'test-spec-run').exists()).toBe(false)
    expect(isDisabled(w, 'test-spec-cancel')).toBe(false)
    expect(await historyRuns(w)).toEqual(['tr_1', 'tr_0'])
    expect(el(w, 'test-spec-failure').exists()).toBe(false)
  })

  it('■ Cancel cancels the live run: cancelling (disabled with its reason) until the server’s finish event, then cancelled', async () => {
    const w = await mountTab(tabTarget())
    events.open()
    await click(w, 'test-spec-run')
    await click(w, 'test-spec-cancel')
    expect(cancelsOf()).toHaveLength(1)
    expect(cancelsOf()[0]!.path).toContain('/tr_1/cancel')
    expect(stateOfPage(w)).toBe('cancelling')
    expect(isDisabled(w, 'test-spec-cancel')).toBe(true)
    expect(reasonOf(w)).toBe('취소를 처리하는 중입니다.')
    await click(w, 'test-spec-cancel')
    expect(cancelsOf()).toHaveLength(1)
    server.finishLive(TS_DOC, 'cancelled', null)
    await emitFrame(events, clock, 'test_run_finished', TS_DOC)
    expect(stateOfPage(w)).toBe('cancelled')
    expect(textOf(w, 'test-spec-state')).toBe('취소됨')
    expect(isDisabled(w, 'test-spec-run')).toBe(false)
    expect(el(w, 'test-spec-cancel').exists()).toBe(false)
  })

  it('one server answer lists the run being cancelled only in its history: still cancelling (not the old result) until the finish event', async () => {
    const w = await mountTab(tabTarget())
    events.open()
    await click(w, 'test-spec-run')
    // The server reads its run list and its live run separately (seen live: active_run null, last_execution cancelling).
    apiFake.on(VIEW_ROUTE, () => apiFake.ok({ ...server.view(TS_DOC), active_run: null }), (request) => apiFake.ok(server.view(request.path.split('/')[4]!)))
    await click(w, 'test-spec-cancel')
    expect(cancelsOf()[0]!.path).toContain('/tr_1/cancel')
    expect(stateOfPage(w)).toBe('cancelling')
    expect(el(w, 'test-spec-run').exists()).toBe(false)
    expect(isDisabled(w, 'test-spec-cancel')).toBe(true)
    expect(reasonOf(w)).toBe('취소를 처리하는 중입니다.')
    server.finishLive(TS_DOC, 'cancelled', null)
    await emitFrame(events, clock, 'test_run_finished', TS_DOC)
    expect(stateOfPage(w)).toBe('cancelled')
    expect(isDisabled(w, 'test-spec-run')).toBe(false)
  })

  it.each([
    ['409 run_in_progress (started elsewhere)', 'run_in_progress', '이미 실행 중이거나 AI 실행 중이라 거절되었습니다. 상태를 다시 읽었습니다.'],
    ['409 doc_not_approved (unapproved meanwhile)', 'doc_not_approved', '테스트 지시가 승인되지 않아 거절되었습니다. 상태를 다시 읽었습니다.'],
    ['409 tsr_already_approved', 'tsr_already_approved', '결과 보고서가 이미 승인되어 거절되었습니다.'],
    ['409 failure_origin_pending', 'failure_origin_pending', 'FAIL 원인 검토가 남아 있어 거절되었습니다. 문서 창에서 처리합니다.'],
    ['422 no_automated_bindings', 'no_automated_bindings', '서버가 실행할 수 있는 자동 케이스가 없어 거절되었습니다.'],
    ['423 (an AI run took the group)', 'locked', '이미 실행 중이거나 AI 실행 중이라 거절되었습니다. 상태를 다시 읽었습니다.'],
    ['409 another code', 'odd_state', '서버 상태가 바뀌어 실행이 거절되었습니다. 상태를 다시 읽었습니다.'],
    ['500', 'server', '테스트를 실행하지 못했습니다.'],
    ['network', 'network', '서버에 연결하지 못했습니다.'],
  ])('a refused start (%s) shows the refusal and reads the view and the guard again', async (_label, code, text) => {
    server.refuse('start', code === 'locked'
      ? httpError(423, { error: { code: 'GROUP_AI_RUN_LOCKED', message: 'm', run_live: true } })
      : code === 'server'
        ? httpError(500, { error: 'internal_error' })
        : code === 'network'
          ? networkError()
          : httpError(code === 'no_automated_bindings' ? 422 : 409, { error: code }))
    const w = await mountTab(tabTarget())
    const state = server.state()
    if (code === 'run_in_progress') state.active = liveRun('tr_other')
    if (code === 'doc_not_approved') state.review = 'revised'
    if (code === 'tsr_already_approved') state.tsrReview = 'approved'
    if (code === 'locked') server.flags.running = true
    await click(w, 'test-spec-run')
    if (code === 'network') {
      // the failed start starts the connection probe, which holds the reads until it answers
      await clock.advance(6000)
      await settle(3)
    }
    expect(runsOf()).toHaveLength(1)
    expect(textOf(w, 'test-spec-failure')).toBe(text)
    // A transport failure also triggers an automatic reconnect read.
    expect(reads()).toHaveLength(code === 'network' ? 3 : 2)
    expect(activityReads()).toHaveLength(code === 'network' ? 3 : 2)
    // What the read again found decides the buttons now.
    if (code === 'run_in_progress') {
      expect(stateOfPage(w)).toBe('executing')
      expect(isDisabled(w, 'test-spec-cancel')).toBe(false)
    } else if (code === 'doc_not_approved') {
      // revised with an earlier run may run again: the server decides; the view does not block it.
      expect(isDisabled(w, 'test-spec-run')).toBe(false)
    } else if (code === 'tsr_already_approved') {
      expect(isDisabled(w, 'test-spec-run')).toBe(true)
      expect(reasonOf(w)).toBe('결과 보고서가 이미 승인되어 다시 실행할 수 없습니다.')
    } else if (code === 'locked') {
      expect(reasonOf(w)).toBe('AI 실행 중이라 테스트를 실행할 수 없습니다.')
    } else {
      expect(isDisabled(w, 'test-spec-run')).toBe(false)
    }
  })

  it('403 on start: the refusal, then ▶ Run disabled with the permission reason; nothing more is sent for this document', async () => {
    server.flags.allowed = false
    const w = await mountTab(tabTarget())
    // No permission list on the client: the operation is offered until the server answers.
    expect(isDisabled(w, 'test-spec-run')).toBe(false)
    await click(w, 'test-spec-run')
    expect(textOf(w, 'test-spec-failure')).toBe(FAILURE_PERMISSION)
    expect(isDisabled(w, 'test-spec-run')).toBe(true)
    expect(reasonOf(w)).toBe('테스트 실행 권한(관리자 또는 테스트 실행 권한)이 없어 서버가 거절했습니다.')
    await click(w, 'test-spec-run')
    expect(runsOf()).toHaveLength(1)
    // Reading and opening are queries: still possible.
    await click(w, 'test-spec-open')
    expect(documentWindowList()).toHaveLength(0)
    expect(isDisabled(w, 'test-spec-open')).toBe(false)
  })

  it('403 holds for the document it was answered on: another TS offers ▶ Run again (and is refused again by the server)', async () => {
    server.flags.allowed = false
    const w = await mountTab(tabTarget())
    await click(w, 'test-spec-run')
    expect(isDisabled(w, 'test-spec-run')).toBe(true)
    await w.setProps({ target: otherTsTarget() })
    await settle(3)
    expect(reads().at(-1)!.path).toContain(OTHER_TS)
    expect(isDisabled(w, 'test-spec-run')).toBe(false)
    expect(el(w, 'test-spec-failure').exists()).toBe(false)
    await w.setProps({ target: tabTarget() })
    await settle(3)
    expect(isDisabled(w, 'test-spec-run')).toBe(false)
  })

  it('403 on cancel: ■ Cancel disabled with the permission reason; the live run goes on', async () => {
    const w = await mountTab(tabTarget())
    await click(w, 'test-spec-run')
    server.flags.allowed = false
    await click(w, 'test-spec-cancel')
    expect(textOf(w, 'test-spec-failure')).toBe(FAILURE_PERMISSION)
    expect(isDisabled(w, 'test-spec-cancel')).toBe(true)
    expect(reasonOf(w)).toBe('테스트 실행 권한(관리자 또는 테스트 실행 권한)이 없어 서버가 거절했습니다.')
    expect(stateOfPage(w)).toBe('queued')
    await click(w, 'test-spec-cancel')
    expect(cancelsOf()).toHaveLength(1)
  })

  it('a cancel of a run already gone (404): the refusal, and the read again shows the finished run', async () => {
    const w = await mountTab(tabTarget())
    await click(w, 'test-spec-run')
    server.finishLive(TS_DOC, 'passed')
    server.refuse('cancel', httpError(404, { error: 'run_not_found', run_id: 'tr_1' }))
    await click(w, 'test-spec-cancel')
    expect(textOf(w, 'test-spec-failure')).toBe('문서나 실행을 찾을 수 없습니다. 상태를 다시 읽었습니다.')
    expect(stateOfPage(w)).toBe('done')
    expect(el(w, 'test-spec-cancel').exists()).toBe(false)
  })
})
