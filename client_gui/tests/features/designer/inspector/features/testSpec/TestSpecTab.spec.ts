// The test section of a TS / TSR / legacy TS in the Inspector: the work card's lines (no report line), the scenario line's
// buttons (the hidden download, Open, the decision), opening the scenario, and a failed read with its retry.
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import TestSpecTab from '@/features/designer/inspector/features/testSpec/TestSpecTab.vue'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { closeAllDocumentWindows, documentWindowList } from '@/features/documentWindow'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { windowOpenCapture, type WindowOpenCapture } from '@testkit/browser/windowOpenCapture'
import { mountApp } from '@testkit/mount/mountApp'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { LEGACY_TS_NODE, TSR_DOC, TSR_NODE, TS_DOC } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import {
  click, el, isDisabled, tabTarget, testSpecTabServer, textOf, type Page, type TestSpecTabServer,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecTabServer'
import { fakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'

installInspectorFeatureMessages()

const VIEW_ROUTE = `GET /api/v1/documents/${TS_DOC}/test-document`
let server: TestSpecTabServer
let capture: WindowOpenCapture
let clock: FakeClock

beforeEach(() => {
  clock = fakeClock()
  server = testSpecTabServer()
  // a probe of the connection answers at once when a failed request starts it
  apiFake.on('GET /auth/connection-check', apiFake.ok({}))
  projectEventFrames()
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
const runsOf = (): RecordedRequest[] => server.calls('POST', '/test-spec/runs')
const slotsOf = (w: Page) => w.findAll('[data-slot]').map((row) => row.attributes('data-slot'))
/** The buttons of the report line, gone with it. */
const REMOVED = ['test-spec-run', 'test-spec-cancel', 'test-card-run-history', 'test-spec-open', 'test-spec-follow', 'test-card-scenario-ai', 'test-card-review-history', 'test-spec-state']

describe('test section — reading', () => {
  it('a specification TS: one read of its test view; the scenario line only, with its state, Open and the hidden download', async () => {
    const w = await mountTab(tabTarget())
    expect(reads()).toHaveLength(1)
    expect(reads()[0]!.path).toContain(TS_DOC)
    expect(el(w, 'inspector-test-spec').attributes('data-form')).toBe('spec')
    expect(slotsOf(w)).toEqual(['scenario'])
    expect(textOf(w, 'test-card-scenario-state')).toBe('작성 완료')
    expect(isDisabled(w, 'test-card-scenario-open')).toBe(false)
    const download = el(w, 'test-card-scenario-download')
    expect(download.exists()).toBe(true)
    expect(download.attributes('aria-hidden')).toBe('true')
    expect(download.classes()).toContain('test-card-io-hidden')
    for (const name of REMOVED) expect(el(w, name).exists(), name).toBe(false)
  })

  it('a TSR: its TS’s view, the scenario line only', async () => {
    const w = await mountTab(tabTarget('v01', TSR_NODE))
    expect(reads().some((request) => request.path.includes(TSR_DOC))).toBe(true)
    expect(slotsOf(w)).toEqual(['scenario'])
    expect(el(w, 'test-card-scenario-open').exists()).toBe(true)
    for (const name of REMOVED) expect(el(w, name).exists(), name).toBe(false)
  })

  it('opens the same authoring surface for an existing TS without the retired legacy notice', async () => {
    const w = await mountTab(tabTarget('v01', LEGACY_TS_NODE))
    expect(el(w, 'inspector-test-spec').attributes('data-form')).toBe('legacy')
    expect(w.find('[data-test="test-spec-legacy"]').exists()).toBe(false)
    expect(slotsOf(w)).toEqual(['scenario'])
  })

  it('opening the scenario opens no document window and starts nothing', async () => {
    const w = await mountTab(tabTarget())
    expect(el(w, 'test-card-scenario-open').attributes('title')).toBe('문서 열기')
    await click(w, 'test-card-scenario-open')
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
    const failed = reads().length
    apiFake.on(VIEW_ROUTE, apiFake.ok(server.view(TS_DOC)))
    if (_label === 'network') {
      // Connection recovery automatically rereads the document; the retry button goes away.
      await restoreConnection(clock)
      await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
      await waitUntil(() => expect(el(w, 'inspector-pane-state').exists()).toBe(false))
    } else await click(w, 'inspector-pane-retry')
    expect(reads().length).toBeGreaterThan(failed)
    expect(el(w, 'inspector-pane-state').exists()).toBe(false)
    expect(el(w, 'inspector-test-spec').attributes('data-status')).toBe('ready')
  })
})
