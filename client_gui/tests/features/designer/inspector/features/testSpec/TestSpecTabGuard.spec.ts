// The test section's guards and its live view: ▶ Run blocked by an AI run, a disposed group or a read-only Flow; a
// written TS that was never run starts without an approval; the test run events of the TS (started, progress, finished,
// execution failure) and a reconnect read again; frames of other documents and Flows are ignored.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import TestSpecTab from '@/features/designer/inspector/features/testSpec/TestSpecTab.vue'
import { TEST_SPEC_EVENTS } from '@/features/designer/inspector/features/testSpec/useTestSpec'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { closeAllDocumentWindows, documentWindowList } from '@/features/documentWindow'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { windowOpenCapture, type WindowOpenCapture } from '@testkit/browser/windowOpenCapture'
import type { RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { TSR_DOC, TSR_NODE, TS_DOC, liveRun } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import {
  FLOW, OTHER_TS, click, el, emitFrame, historyRuns, isDisabled, reasonOf, stateOfPage, tabTarget, testSpecTabServer, textOf,
  type Page, type TestSpecTabServer,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecTabServer'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

installInspectorFeatureMessages()

let server: TestSpecTabServer
let events: ProjectEventFrames
let capture: WindowOpenCapture
let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
  server = testSpecTabServer()
  events = projectEventFrames()
  capture = windowOpenCapture()
  closeAllDocumentWindows()
})

afterEach(() => {
  expect(capture.calls).toEqual([])
  closeAllDocumentWindows()
})

async function mountTab(target: InspectorTarget): Promise<Page> {
  const { wrapper } = await mountApp(TestSpecTab, { props: { target } })
  await settle(3)
  return wrapper as unknown as Page
}
const reads = (): RecordedRequest[] => server.calls('GET', '/test-document')
const runsOf = (): RecordedRequest[] => server.calls('POST', '/test-spec/runs')
const approvesOf = (): RecordedRequest[] => server.calls('POST', '/review_transitions/approve')
const READ_ONLY_REVISION = '확정된 Graph revision 보기라 읽기 전용입니다. draft 보기에서 테스트를 실행합니다.'

describe('test section — the guard and the TS state', () => {
  it('AI running: ▶ Run disabled with the reason, nothing sent; ai_invoke_finished of the Flow opens it again', async () => {
    server.flags.running = true
    const w = await mountTab(tabTarget())
    events.open()
    expect(isDisabled(w, 'test-spec-run')).toBe(true)
    expect(reasonOf(w)).toBe('AI 실행 중이라 테스트를 실행할 수 없습니다.')
    await click(w, 'test-spec-run')
    expect(runsOf()).toHaveLength(0)
    server.flags.running = false
    await emitFrame(events, clock, 'ai_invoke_finished', null)
    expect(isDisabled(w, 'test-spec-run')).toBe(false)
  })

  it('a disposed group: disabled with the disposed reason', async () => {
    server.flags.disposed = true
    const w = await mountTab(tabTarget())
    expect(isDisabled(w, 'test-spec-run')).toBe(true)
    expect(reasonOf(w)).toBe('폐기된 그룹이라 테스트를 실행할 수 없습니다.')
  })

  // written (instruction · Scenario writing complete) but awaiting its review and never run — nothing on the card
  // approves a TS on its own, so ▶ is open and the start runs it without an approval.
  it.each(['draft', 'pending_review', 'revised', 'rejected'])('a written TS (%s, never run) starts without a document approval', async (review) => {
    server.state().review = review
    server.state().history = []
    server.state().last = null
    const w = await mountTab(tabTarget())
    expect(textOf(w, 'test-card-scenario-state')).toBe('작성 완료')
    expect(isDisabled(w, 'test-spec-run')).toBe(false)
    expect(reasonOf(w)).toBe('테스트 코드 실행')
    await click(w, 'test-spec-run')
    expect(approvesOf()).toHaveLength(0)
    expect(runsOf()[0]!.path).toContain(TS_DOC)
    expect(server.state().review).toBe(review)
    expect(stateOfPage(w)).toBe('queued')
    expect(el(w, 'test-spec-failure').exists()).toBe(false)
  })

  it('a refused run on ▶ draws no sentence under the report and nothing starts', async () => {
    server.state().review = 'pending_review'
    server.state().history = []
    server.state().last = null
    server.refuse('start', httpError(403, { detail: 'Insufficient permissions' }))
    const w = await mountTab(tabTarget())
    await click(w, 'test-spec-run')
    expect(approvesOf()).toHaveLength(0)
    expect(runsOf()).toHaveLength(1)
    expect(el(w, 'inspector-test-spec').findAll(':scope > :not([data-test="inspector-slot-list"])')).toHaveLength(0)
  })

  it('an approved TS or one that already ran starts its run as before, without an approval', async () => {
    const w = await mountTab(tabTarget())
    await click(w, 'test-spec-run')
    expect(runsOf()[0]!.path).toContain(TS_DOC)
    expect(approvesOf()).toHaveLength(0)
  })

  it('a draft TS remains runnable before and after a review event', async () => {
    server.state().review = 'draft'
    server.state().history = []
    const w = await mountTab(tabTarget())
    events.open()
    expect(isDisabled(w, 'test-spec-run')).toBe(false)
    expect(reasonOf(w)).toBe('테스트 코드 실행')
    expect(el(w, 'test-card-run-history').exists()).toBe(false)
    server.state().review = 'approved'
    await emitFrame(events, clock, 'doc_review_status_changed', TS_DOC)
    expect(isDisabled(w, 'test-spec-run')).toBe(false)
  })
})

describe('test section — run events', () => {
  it('listens to the test run events of the TS', () => {
    expect(TEST_SPEC_EVENTS).toEqual(expect.arrayContaining(['test_run_started', 'test_run_phase', 'test_case_finished', 'test_run_finished']))
  })

  it('a run started by someone else: started -> executing with progress -> Case finished -> finished, each read again once', async () => {
    const w = await mountTab(tabTarget())
    events.open()
    server.state().active = liveRun('tr_9', { reported_case_ids: [] })
    await emitFrame(events, clock, 'test_run_started', TS_DOC)
    expect(reads()).toHaveLength(2)
    expect(stateOfPage(w)).toBe('executing')
    expect(textOf(w, 'test-spec-state')).toBe('실행 중 0/2')
    server.state().active = liveRun('tr_9', { reported_case_ids: ['TC-1'] })
    events.emit('test_case_finished', { docId: TS_DOC, groupId: FLOW })
    events.emit('test_run_phase', { docId: TS_DOC, groupId: FLOW })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(3)
    // Two frames in the window: one read again.
    expect(reads()).toHaveLength(3)
    expect(textOf(w, 'test-spec-state')).toBe('실행 중 1/2')
    server.finishLive(TS_DOC, 'passed', 'FAIL')
    await emitFrame(events, clock, 'test_run_finished', TS_DOC)
    expect(stateOfPage(w)).toBe('done')
    expect(textOf(w, 'test-spec-state')).toBe('확인 필요 2')
    expect(el(w, 'test-card-report-summary').exists()).toBe(false)
    expect(await historyRuns(w)).toEqual(['tr_9', 'tr_0'])
    expect(document.querySelector('[data-test="test-spec-history-row"][data-run="tr_9"]')?.textContent).toContain('통과 1 · 실패 1 · 막힘 0 · 미실행 1')
    expect(el(w, 'test-spec-run').exists()).toBe(true)
  })

  it('a run that fails to execute (status failed) shows the execution failure', async () => {
    const w = await mountTab(tabTarget())
    events.open()
    await click(w, 'test-spec-run')
    server.finishLive(TS_DOC, 'failed', null)
    await emitFrame(events, clock, 'test_run_finished', TS_DOC)
    expect(stateOfPage(w)).toBe('execution_failed')
    expect(textOf(w, 'test-spec-state')).toBe('실행 실패')
    expect(isDisabled(w, 'test-spec-run')).toBe(false)
  })

  it('a TSR hears its TS’s run frames', async () => {
    const w = await mountTab(tabTarget('v01', TSR_NODE))
    events.open()
    server.state().active = liveRun('tr_9')
    await emitFrame(events, clock, 'test_run_started', TS_DOC)
    // the TSR's view is read once at mount and once for the frame
    expect(reads().filter((request) => request.path.includes(TSR_DOC))).toHaveLength(2)
    expect(stateOfPage(w)).toBe('executing')
  })

  it('frames of another document or another Flow are ignored', async () => {
    await mountTab(tabTarget())
    events.open()
    await emitFrame(events, clock, 'test_run_started', OTHER_TS)
    await emitFrame(events, clock, 'test_run_finished', 'doc_foreign_ts', 'flow_foreign')
    await emitFrame(events, clock, 'ai_invoke_started', TS_DOC)
    expect(reads()).toHaveLength(1)
  })

  it('a reconnect reads again', async () => {
    await mountTab(tabTarget())
    events.open()
    events.reconnect()
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(3)
    expect(reads()).toHaveLength(2)
  })
})

describe('test section — read-only Flows', () => {
  it('Graph revision view: ▶ Run shown but disabled with the read-only reason; reading and ↗ Open work', async () => {
    const w = await mountTab(tabTarget('graphRevision'))
    expect(isDisabled(w, 'test-spec-run')).toBe(true)
    expect(reasonOf(w)).toBe(READ_ONLY_REVISION)
    await click(w, 'test-spec-run')
    expect(runsOf()).toHaveLength(0)
    await click(w, 'test-spec-open')
    expect(documentWindowList()).toHaveLength(0)
    expect(isDisabled(w, 'test-spec-open')).toBe(false)
  })

  it('Graph draft view: enabled; ■ Cancel of a live run in revision view is disabled the same way', async () => {
    const draft = await mountTab(tabTarget('graph'))
    expect(isDisabled(draft, 'test-spec-run')).toBe(false)
    draft.unmount()
    server.state().active = liveRun('tr_9')
    const w = await mountTab(tabTarget('graphRevision'))
    expect(isDisabled(w, 'test-spec-cancel')).toBe(true)
    expect(reasonOf(w)).toBe(READ_ONLY_REVISION)
  })

  // the Canvas opens a run Flow on its latest revision: the test card's run stays open there, as the command card's does.
  it.each([['the latest revision', { viewsLatest: true }], ['the revision a run goes on with', { viewsLatest: false, editLock: 'run' as const }]])(
    'Graph revision view of %s: â¶ Run enabled and it starts', async (_label, view) => {
      const w = await mountTab({ ...tabTarget('graphRevision'), ...view })
      expect(isDisabled(w, 'test-spec-run')).toBe(false)
      expect(reasonOf(w)).not.toBe(READ_ONLY_REVISION)
      await click(w, 'test-spec-run')
      expect(runsOf()[0]!.path).toContain(TS_DOC)
    },
  )

  it('ownership conflict: the conflict reason', async () => {
    const w = await mountTab(tabTarget('conflict'))
    expect(isDisabled(w, 'test-spec-run')).toBe(true)
    expect(reasonOf(w)).toBe('플로우 소유가 충돌해 읽기 전용입니다.')
  })

  it('unassigned Flow: enabled', async () => {
    expect(isDisabled(await mountTab(tabTarget('unassigned')), 'test-spec-run')).toBe(false)
  })
})
