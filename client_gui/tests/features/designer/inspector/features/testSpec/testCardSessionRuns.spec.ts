// The TS card's runs, case commands, results and writing states as the Inspector shows them: the case retry and manual
// result entry, the guards of an active or Git-less run, the scenario and report of a TSR-bound card, the writing and
// review states from the AI activity, the stage 6 summary, the case reviews (실시 · 결과), the AI tab without zones, and the refresh by events.
import { beforeEach, describe, expect, it } from 'vitest'
import { defineComponent } from 'vue'
import { apiFake, type RecordedRequest } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  NO_PIN, cardUi, makeTarget, type CardUi,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testCardSessionHarness'
import {
  OTHER_TS_DOC, TEST_CARD_FLOW, testCardSessionServer, type TestCardSessionServer,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testCardSessionServer'
import {
  liveRun, runRow, TSR_DOC, TS_DOC, tsDocument, tsrDocument,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import { projectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { TEST_CARD_WINDOW_LOADERS } from '@/features/designer/inspector/features/testSpec/testCardSession'
import TestCardMenu from '@/features/designer/inspector/features/testSpec/TestCardMenu.vue'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'

installInspectorFeatureMessages()

let server: TestCardSessionServer
let ui: CardUi

beforeEach(() => {
  server = testCardSessionServer()
  ui = cardUi()
})

const readsOf = (path: string): RecordedRequest[] => apiFake.requests.filter((request) => request.method === 'GET' && request.path === path)
const bodiesOf = (method: string, part: string) => server.requests(method, part).map((request) => request.body as Record<string, unknown>)

describe('case commands, results and the card runs', () => {
  it('case retry rejects suite-only cases while human result entry accepts code and manual cases', async () => {
    await ui.render()
    const card = ui.contexts.one
    expect(await card.rerunCase('TC-2')).toBe(false)
    expect(await card.rerunCase('TC-1')).toBe(true)
    expect(server.requests('POST', '/cases/TC-1/run')).toHaveLength(1)
    expect(await card.enterResult({ case_id: 'TC-1', result: 'pass' })).toBe(true)
    expect(await card.enterResult({ case_id: 'TC-3', result: 'pass' })).toBe(true)
    expect(bodiesOf('POST', '/test-results')).toEqual([
      { doc_id: TS_DOC, results: [{ case_id: 'TC-1', result: 'pass' }] },
      { doc_id: TS_DOC, results: [{ case_id: 'TC-3', result: 'pass' }] },
    ])
    expect(card.can('caseAdd').reason).toBeNull()
    expect(card.can('decide').reason).toBe('guard.unconnected')
    expect(await card.rewriteAll()).toBe(true)
  })

  it('events refresh the one session, inactive cards unsubscribe and reactivated cards hear events', async () => {
    const clock = fakeClock()
    const stream = projectEventFrames()
    await ui.render()
    stream.open()
    const reads = () => readsOf(`/api/v1/documents/${TS_DOC}/test-document`).length
    const count = reads()
    stream.emit('test_run_phase', { docId: TS_DOC, groupId: TEST_CARD_FLOW })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(3)
    expect(reads()).toBe(count + 1)
    ui.target.value = makeTarget('gn_b', OTHER_TS_DOC)
    await settle(3)
    const before = reads()
    stream.emit('test_run_finished', { docId: TS_DOC, groupId: TEST_CARD_FLOW })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(3)
    expect(reads()).toBe(before)
    ui.target.value = makeTarget()
    await settle(3)
    const again = reads()
    stream.emit('test_run_finished', { docId: TS_DOC, groupId: TEST_CARD_FLOW })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(3)
    expect(reads()).toBe(again + 1)
  })

  it('active runs block direct run/retry/result commands, including a manually checked TS', async () => {
    server.views.get(TS_DOC)!.active_run = liveRun('run-live')
    await ui.render()
    const card = ui.contexts.one
    expect(card.can('run').reason).toBe('reason.run_active')
    expect(card.can('rerunCase', 'TC-1').reason).toBe('reason.run_active')
    expect(card.can('resultEntry', 'TC-3').reason).toBe('reason.run_active')
    expect(await card.run()).toBe(false)
    expect(await card.rerunCase('TC-1')).toBe(false)
    expect(await card.enterResult({ case_id: 'TC-3', result: 'pass' })).toBe(false)
    expect(server.requests('POST', '/runs')).toHaveLength(0)
    expect(server.requests('POST', '/cases/')).toHaveLength(0)
    expect(server.requests('POST', '/test-results')).toHaveLength(0)
  })

  it('a partial read does not discard a normal scenario or its open windows', async () => {
    await ui.render()
    const card = ui.contexts.one
    card.openWindow('scenario')
    server.views.set(TS_DOC, { doc_id: TS_DOC, kind: 'TS', contract_version: 2 })
    await card.test.reload()
    await settle(3)
    expect(card.presentation.value.hasScenario).toBe(true)
    expect(card.windows.scenario.open).toBe(true)
  })

  it('a completed card bound to TSR still reads and runs its scenario TS', async () => {
    ui.target.value = { ...makeTarget(), docId: TSR_DOC, docType: 'TSR' }
    await ui.render()
    expect(readsOf(`/api/v1/documents/${TS_DOC}/test-document`)).toHaveLength(1)
    expect(readsOf(`/api/v1/documents/${TSR_DOC}/test-document`)).toHaveLength(0)
    expect(readsOf(`/api/v1/documents/${TS_DOC}`)).not.toHaveLength(0)
    expect(await ui.contexts.one.run()).toBe(true)
    expect(server.requests('POST', '/test-spec/runs')[0]!.path).toContain(TS_DOC)
  })

  it('a TSR document node reads the TS guard, and the TS approval no longer locks the case save', async () => {
    ui.target.value = {
      ...makeTarget(), nodeType: null, nodeId: `doc:${TSR_DOC}`, docId: TSR_DOC, docType: 'TSR', cardDocType: null, cardDocuments: [],
    }
    server.views.set(TSR_DOC, tsrDocument())
    server.editableFor = (id) => id !== TS_DOC
    await ui.render()
    expect(readsOf(`/api/v1/documents/${TSR_DOC}/test-document`)).toHaveLength(1)
    expect(readsOf(`/api/v1/documents/${TS_DOC}`)).not.toHaveLength(0)
    expect(ui.contexts.one.can('caseSave').reason).not.toBe('guard.approved')
    // a pin of no snapshot of this card is still refused before any request.
    expect(await ui.contexts.one.saveCases(NO_PIN, () => [])).toBe(false)
    expect(server.requests('POST', '/revisions')).toHaveLength(0)
  })

  it('returning to a card after its AI finished releases the writing lock and retains its drafts', async () => {
    await ui.render()
    const card = ui.contexts.one
    server.activity = { active: true, action_scope: 'edit', status: 'running', doc_ref: TS_DOC }
    await card.reload()
    await settle(3)
    expect(card.writing.value).toBe('rewrite-all')
    card.drafts.case = 'keep'
    ui.target.value = makeTarget('gn_b', OTHER_TS_DOC)
    await settle(3)
    server.activity = { active: false }
    ui.target.value = makeTarget()
    await settle(3)
    expect(ui.contexts.one).toBe(card)
    expect(card.writing.value).toBeNull()
    expect(card.drafts.case).toBe('keep')
  })

  it('an AI activity response arriving before the scenario read still establishes initial writing', async () => {
    server.views.set(TS_DOC, tsDocument({ cases: [], latest_result: null, effective_result: null }))
    server.activity = { active: true, action_scope: 'edit', status: 'running', doc_ref: TS_DOC }
    // the scenario read is held until the activity has answered
    const gate = apiFake.hold()
    apiFake.on(`GET /api/v1/documents/${TS_DOC}/test-document`, gate.reply)
    await ui.render()
    gate.release(apiFake.ok(server.views.get(TS_DOC)))
    await settle(3)
    expect(ui.contexts.one.writing.value).toBe('initial')
    expect(ui.contexts.one.presentation.value.stage).toBe(2)
  })

  it.each([true, false])('review AI on a TS preserves stage/chips and leaves settings available (scenario=%s)', async (scenario) => {
    if (!scenario) server.views.set(TS_DOC, tsDocument({ cases: [], latest_result: null, effective_result: null }))
    const w = await ui.render()
    const card = ui.contexts.one
    const stage = card.presentation.value.stage
    const header = w.get('[data-test="test-card-header-state"]').text()
    const chip = w.get('[data-test="test-card-scenario-state"]').text()
    server.activity = { active: true, status: 'running', action_scope: 'review', doc_ref: TS_DOC, mutation_locked: true }
    await card.reload()
    await settle(3)
    expect(card.test.guard.value).toMatchObject({ aiRunning: true, writingDocument: null })
    expect(card.writing.value).toBeNull()
    expect(card.presentation.value.stage).toBe(stage)
    expect(w.get('[data-test="test-card-header-state"]').text()).toBe(header)
    expect(w.get('[data-test="test-card-scenario-state"]').text()).toBe(chip)
    expect(card.can('settingChange', undefined, 'review_count').enabled).toBe(true)
    expect(await card.changeSetting('result_cause', 'human')).toBe(true)
    expect(card.can('run').reason).toBe('reason.ai_running')
    expect(card.can('rawSave').reason).toBe('reason.ai_running')
  })

  it.each(['missing_spec_section', 'unsupported_contract', 'invalid'])('zero-case %s errors retain an authoring and raw repair surface', async (code) => {
    server.views.set(TS_DOC, tsDocument({ cases: [], errors: [{ code, field: 'cases', message: code }], latest_result: null, effective_result: null }))
    const w = await ui.render()
    const card = ui.contexts.one
    expect(card.presentation.value.stage).toBe(1)
    expect(card.openReason('scenario', true)).toBeNull()
    expect(w.get('[data-test="test-card-scenario-open"]').attributes('disabled')).toBeUndefined()
    const menu = w.findAllComponents(TestCardMenu)[0]!.findAll('[data-test="inspector-menu-item"]')[0]!
    expect(menu.attributes('disabled')).toBeUndefined()
    await menu.trigger('click')
    await w.get('[data-test="test-card-scenario-open"]').trigger('click')
    await settle(3)
    expect(card.windows.scenario.open).toBe(true)
    expect(card.openWindow('scenario')).toBe(true)
    expect(card.can('rawSave').reason).toBeNull()
    let saved = 0
    expect(await card.changeDocument('rawSave', async () => { saved += 1 })).toBe(true)
    expect(saved).toBe(1)
  })

  it('connected windows share stage-specific open reasons with menu and section cards', async () => {
    const connected = ['./windows/ScenarioWindow.vue', './windows/ReportWindow.vue']
    // the window components count as connected for this test; the loaders are the card session's own table
    const loaders = TEST_CARD_WINDOW_LOADERS as Record<string, unknown>
    for (const key of connected) loaders[key] = async () => ({ default: defineComponent({ render: () => null }) })
    try {
      server.views.set(TS_DOC, tsDocument({ cases: [], latest_result: null, effective_result: null, tsr_doc_id: null }))
      const w = await ui.render()
      const card = ui.contexts.one
      expect(card.openReason('scenario', false)).toBe('guard.unconnected')
      expect(card.openReason('scenario', true)).toBeNull()
      expect(card.openReason('report', true)).toBe('guard.no_result')
      expect(w.get('[data-test="test-card-scenario-open"]').attributes('disabled')).toBeUndefined()
      expect(w.find('[data-test="test-spec-open"]').exists()).toBe(false)
      card.writing.value = 'initial'
      await settle(3)
      expect(card.openReason('scenario', true)).toBe('guard.writing')
      expect(card.openReason('report', true)).toBe('guard.writing')
      expect(w.get('[data-test="test-card-scenario-open"]').attributes('title')).toBe('시나리오를 작성하는 중입니다')
      const items = w.findAllComponents(TestCardMenu)[0]!.findAll('[data-test="inspector-menu-item"]')
      expect(items.map((item) => item.attributes('title'))).toEqual(['시나리오를 작성하는 중입니다'])
      card.writing.value = null
      expect(await card.changeSetting('instruction', 'omit')).toBe(true)
      await settle(3)
      expect(w.find('[data-slot="brief"]').exists()).toBe(false)
      expect(w.find('[data-slot="scenario"]').exists()).toBe(true)
    } finally {
      for (const key of connected) delete loaders[key]
    }
  })

  it('stage 6 keeps the passing case results in the shared list, each one executed and its review result not judged yet', async () => {
    const w = await ui.render()
    const card = ui.contexts.one
    expect(card.presentation.value.stage).toBe(5)
    expect(w.find('[data-slot="report"]').exists()).toBe(false)
    const result = {
      summary: { overall: 'PASS', counts: { total: 3, pass: 3, fail: 0, blocked: 0, not_run: 0 } },
      cases: ['TC-1', 'TC-2', 'TC-3'].map((id) => ({ case_id: id, status: 'PASS' })),
    }
    server.views.set(TS_DOC, tsDocument({ effective_result: result, latest_result: runRow('tr_1', { summary: result.summary }) }))
    await card.reload()
    await settle(3)
    expect(card.presentation.value.stage).toBe(6)
    expect(w.find('[data-test="test-card-report-summary"]').exists()).toBe(false)
    expect(card.scenarioRows.value.map(row => [row.caseId, row.result, row.execution, row.reviewResult])).toEqual([
      ['TC-1', 'pass', 'done', 'not_run'], ['TC-2', 'pass', 'done', 'not_run'], ['TC-3', 'pass', 'done', 'not_run'],
    ])
  })

  it('reads execution and review result from the case reviews and records a review result there; a live run holds it', async () => {
    let reviews: Record<string, unknown>[] = [{ case_id: 'TC-1', execution: 'done', review_result: 'not_run' }, { case_id: 'TC-3', execution: 'broken', review_result: 'not_run' }]
    apiFake.on('GET /api/v1/documents/:doc/test-spec/case-reviews', () => apiFake.ok({ doc_id: TS_DOC, cases: reviews }))
    apiFake.on('POST /api/v1/documents/:doc/test-spec/case-reviews', (request) => {
      const [sent] = (request.body as { results: { case_id: string; result: string; note?: string }[] }).results
      reviews = reviews.map(row => row.case_id === sent!.case_id ? { ...row, review_result: sent!.result, review_note: sent!.note ?? '', reviewed_by: 'Kim', reviewed_at: '2026-10-11T10:00:00Z' } : row)
      return apiFake.ok({ doc_id: TS_DOC, cases: reviews })
    })
    await ui.render()
    const card = ui.contexts.one
    const shown = () => card.scenarioRows.value.map(row => [row.caseId, row.execution, row.reviewResult])
    expect(shown()).toEqual([['TC-1', 'done', 'not_run'], ['TC-2', 'not_run', 'not_run'], ['TC-3', 'broken', 'not_run']])
    expect(card.can('caseReview', 'TC-1').enabled).toBe(true)
    expect(card.can('caseReview', 'TC-9').reason).toBe('guard.no_case')
    expect(await card.reviewCase('TC-1', 'fail', ' Wrong order ')).toEqual({ ok: true, code: null })
    expect(bodiesOf('POST', '/case-reviews')).toEqual([{ results: [{ case_id: 'TC-1', result: 'fail', note: 'Wrong order' }] }])
    await settle(3)
    expect(shown()[0]).toEqual(['TC-1', 'done', 'fail'])
    expect(card.scenarioRows.value[0]).toMatchObject({ reviewNote: 'Wrong order', reviewedBy: 'Kim' })

    server.views.get(TS_DOC)!.active_run = liveRun('run-live')
    await card.reload()
    await settle(3)
    expect(card.can('caseReview', 'TC-1').reason).toBe('reason.run_active')
    expect(await card.reviewCase('TC-1', 'pass', '')).toEqual({ ok: false, code: null })
    expect(server.requests('POST', '/case-reviews')).toHaveLength(1)
  })

  it('a refused review result returns the server code and reads the case reviews again', async () => {
    apiFake.on('GET /api/v1/documents/:doc/test-spec/case-reviews', () => apiFake.ok({ doc_id: TS_DOC, cases: [] }))
    apiFake.on('POST /api/v1/documents/:doc/test-spec/case-reviews', httpError(409, { error: 'review_requires_execution' }))
    await ui.render()
    const card = ui.contexts.one
    const reads = () => server.requests('GET', '/case-reviews').length
    const before = reads()
    expect(await card.reviewCase('TC-2', 'pass', '')).toEqual({ ok: false, code: 'review_requires_execution' })
    expect(reads()).toBe(before + 1)
  })

  it('review activity after a writer ends releases writing and the settings lock', async () => {
    await ui.render()
    const card = ui.contexts.one
    server.activity = { active: true, action_scope: 'edit', status: 'running', doc_ref: TS_DOC }
    await card.reload()
    await settle(3)
    expect(card.writing.value).toBe('rewrite-all')
    server.activity = { active: true, action_scope: 'review', status: 'running', doc_ref: TS_DOC, mutation_locked: true }
    await card.reload()
    await settle(3)
    expect(card.writing.value).toBeNull()
    expect(card.can('settingChange').enabled).toBe(true)
    expect(card.can('rawSave').reason).toBe('reason.ai_running')
  })

  it('the AI tab of a test card has no zones of its own, even with scenario_pre_approval', async () => {
    server.stored.set('gn_a', { case_review_count: 1, scenario_pre_approval: true })
    const w = await ui.render('ai')
    expect(w.find('[data-test="ai-acc"]').exists()).toBe(false)
    expect(w.find('[data-zone="case_write"]').exists()).toBe(false)
  })

  it.each(['TC-1', 'TC-3'])('records every human result for %s without Git integration, but keeps run disabled', async (caseId) => {
    server.views.set(TS_DOC, tsDocument({ run_available: false }))
    await ui.render()
    const card = ui.contexts.one
    expect(card.can('resultEntry', caseId).enabled).toBe(true)
    expect(card.can('run').reason).toBe('reason.git_disabled')
    expect(card.can('rerunCase', 'TC-1').reason).toBe('reason.git_disabled')
    expect(await card.run()).toBe(false)
    expect(await card.test.rerunCase('TC-1')).toBe(false)
    expect(server.requests('POST', '/runs')).toHaveLength(0)
    expect(server.requests('POST', '/cases/')).toHaveLength(0)
    for (const result of ['pass', 'fail', 'skip', 'not_run'] as const) {
      const payload = { case_id: caseId, result, ...(result === 'skip' ? { skip_reason: 'Not applicable' } : {}) }
      expect(await card.enterResult(payload)).toBe(true)
      expect(bodiesOf('POST', '/test-results').at(-1)).toMatchObject({ doc_id: TS_DOC, results: [payload] })
    }
  })

  it.each(['archived', 'conflict', 'revision'] as const)('keeps %s result entry locked without a working folder', async (readOnly) => {
    server.views.set(TS_DOC, tsDocument({ run_available: false }))
    ui.target.value = { ...ui.target.value, readOnly, viewsLatest: false }
    await ui.render()
    const card = ui.contexts.one
    expect(card.can('resultEntry', 'TC-1').enabled).toBe(false)
    expect(await card.test.enterResult({ case_id: 'TC-1', result: 'pass' })).toBe(false)
    expect(server.requests('POST', '/test-results')).toHaveLength(0)
  })

  it.each([['the latest revision', { viewsLatest: true, editLock: null }], ['the revision a run goes on with', { viewsLatest: false, editLock: 'run' as const }]])(
    'records a result in a revision view of %s', async (_label, view) => {
      ui.target.value = { ...ui.target.value, readOnly: 'revision', ...view }
      await ui.render()
      const card = ui.contexts.one
      expect(card.can('resultEntry', 'TC-1').enabled).toBe(true)
      expect(await card.test.enterResult({ case_id: 'TC-1', result: 'pass' })).toBe(true)
      expect(server.requests('POST', '/test-results')).toHaveLength(1)
    },
  )

  it('keeps AI activity locked without a working folder', async () => {
    server.views.set(TS_DOC, tsDocument({ run_available: false }))
    server.activity = { active: true, action_scope: 'review', status: 'running', doc_ref: TS_DOC, mutation_locked: true }
    await ui.render()
    const card = ui.contexts.one
    expect(card.can('resultEntry', 'TC-1').reason).toBe('reason.ai_running')
    expect(await card.test.enterResult({ case_id: 'TC-1', result: 'pass' })).toBe(false)
    expect(server.requests('POST', '/test-results')).toHaveLength(0)
  })

  it('a chat answer holds no write lock (mutation_locked false): case ▶, results and saves stay open', async () => {
    server.activity = { active: true, action_scope: 'chat', status: 'running', doc_ref: null, mutation_locked: false }
    await ui.render()
    const card = ui.contexts.one
    await settle(3)
    expect(card.test.guard.value).toMatchObject({ aiRunning: false })
    expect(card.can('rerunCase', 'TC-1').reason).toBeNull()
    expect(card.can('resultEntry', 'TC-1').reason).toBeNull()
    expect(card.can('caseSave').reason).toBeNull()
  })
})
