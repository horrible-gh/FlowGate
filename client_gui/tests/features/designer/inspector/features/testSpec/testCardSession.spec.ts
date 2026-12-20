// The shared TS card session as the Inspector shows it: the open and completion states of the report, the header chips
// from the Node's run (intervention, working, live run), one shared read and settings state for every consumer, the
// setting and run commands with their refusals, and the guards of a card that is read-only, disposed or busy.
import { beforeEach, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  NO_PIN, cardUi, makeTarget, type CardUi,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testCardSessionHarness'
import {
  OTHER_TS_DOC, testCardSessionServer, type TestCardSessionServer,
} from '@testkit/seed/features/designer/inspector/features/testSpec/testCardSessionServer'
import { liveRun, TSR_DOC, TS_DOC, tsDocument } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import { testScenarioServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testScenarioServer'
import { settle } from '@testkit/time/settle'
import type { VueWrapper } from '@vue/test-utils'

installInspectorFeatureMessages()

/** The test section draws its section cards only: no sentence, notice or button outside them. */
const outsideLines = (w: VueWrapper) => w.get('[data-test="inspector-test-spec"]').findAll(':scope > :not([data-test="inspector-slot-list"])')

let server: TestCardSessionServer
let ui: CardUi

beforeEach(() => {
  server = testCardSessionServer()
  ui = cardUi()
})

describe('the shared test card session', () => {
  it('opens an existing report without run records and keeps completion blocked; the tab draws no report line', async () => {
    server.views.set(TS_DOC, tsDocument({ latest_result: null, effective_result: null, run_history: [], last_execution: null, tsr_doc_id: TSR_DOC }))
    const w = await ui.render()
    expect(ui.contexts.one.canOpen('report')).toBe(true)
    expect(w.find('[data-slot="report"]').exists()).toBe(false)
    expect(w.find('[data-test="test-spec-open"]').exists()).toBe(false)
    expect(outsideLines(w)).toHaveLength(0)
    expect(ui.contexts.one.presentation.value.canFollow).toBe(false)
  })

  it('uses the bound report even when the test read has not found a report', async () => {
    server.views.set(TS_DOC, tsDocument({ latest_result: null, effective_result: null, run_history: [], last_execution: null, tsr_doc_id: null }))
    ui.target.value = {
      ...ui.target.value,
      cardDocuments: [...ui.target.value.cardDocuments, { slot: 'report', docType: 'TSR', docId: TSR_DOC, title: 'Report', author: 'ai', status: 'open', docReviewStatus: null }],
    }
    await ui.render()
    expect(ui.contexts.one.canOpen('report')).toBe(true)
    expect(ui.contexts.one.presentation.value.canFollow).toBe(false)
  })

  it('keeps a bound report window open without results when the test view is read again; closes it without a report', async () => {
    server.views.set(TS_DOC, tsDocument({ latest_result: null, effective_result: null, run_history: [], last_execution: null, tsr_doc_id: TSR_DOC }))
    await ui.render()
    const card = ui.contexts.one
    expect(card.openWindow('report')).toBe(true)
    card.writing.value = 'rewrite-all'
    await settle(2)
    card.writing.value = null
    await card.reload()
    await settle(2)
    expect(card.windows.report.open).toBe(true)

    server.views.set(TS_DOC, tsDocument({ latest_result: null, effective_result: null, run_history: [], last_execution: null, tsr_doc_id: null }))
    await card.reload()
    await settle(2)
    card.writing.value = 'rewrite-all'
    await settle(2)
    card.writing.value = null
    await settle(2)
    expect(card.windows.report.open).toBe(false)
  })

  it('all consumers share one test read and one settings state, including an unbound card', async () => {
    const w = await ui.render()
    expect(ui.contexts.one).toBe(ui.contexts.two)
    expect(server.requests('GET', '/test-document')).toHaveLength(1)
    expect(server.requests('GET', '/test-document')[0]!.path).toContain(TS_DOC)
    expect(server.requests('GET', '/settings')).toHaveLength(1)
    expect(w.findAll('[data-slot]').map((line) => line.attributes('data-slot'))).toEqual(['brief', 'scenario'])
    expect(w.find('[data-test="test-spec-details"]').exists()).toBe(false)
    expect(w.get('[data-test="test-card-header-state"]').text()).toBe('확인 필요 3')
    expect(w.get('[data-test="settings-instruction-switch"]').attributes('role')).toBe('switch')
    expect(w.findAll('[data-test="inspector-menu-item"]')).toHaveLength(1)
  })

  it('a card stopped for a person shows the intervention chip in its header, never the test stage', async () => {
    // every case has a result ("완료" by the test stage) but the report review was not passed: the card waits for a person
    server.views.set(TS_DOC, tsDocument({ doc_review_status: 'approved' }))
    const run = { status: 'review', resultDocId: TSR_DOC, openedAt: null, finishedAt: null, intervention: { kind: 'needs_intervention', reason: 'review_not_passed:review_count_exhausted' } }
    ui.target.value = { ...ui.target.value, nodeRun: run as InspectorTarget['nodeRun'] }
    const w = await ui.render()
    expect(w.find('[data-test="test-card-header-state"]').exists()).toBe(false)
    const chip = w.get('[data-test="test-card-header-intervention"]')
    expect(chip.text()).toBe('개입 필요')
    expect(chip.attributes('data-card-state')).toBe('needs_intervention')
    expect(chip.attributes('data-tone')).toBe('warning')
  })

  it('a card stopped on a system error shows it in its header', async () => {
    const run = { status: 'review', resultDocId: TSR_DOC, openedAt: null, finishedAt: null, intervention: { kind: 'system_error', reason: 'review_not_started' } }
    ui.target.value = { ...ui.target.value, nodeRun: run as InspectorTarget['nodeRun'] }
    const w = await ui.render()
    expect(w.get('[data-test="test-card-header-intervention"]').attributes('data-card-state')).toBe('system_error')
    expect(w.find('[data-test="test-card-header-state"]').exists()).toBe(false)
  })

  it('a result stage its server code run stopped names that stop in a short chip, its cause and code on hover, never "Ready to run"', async () => {
    const cause = 'test_code_run_refused:attempt_worktree_prepare_failed:group_input_missing'
    const run = { status: 'open', stage: 'result', resultDocId: null, openedAt: null, finishedAt: null, dispatchErrorCode: cause,
      waitReason: { code: 'ai_unavailable', detail: cause, role: 'execution' }, runningExecutionCount: 0, requestedExecutionCount: 0 }
    ui.target.value = { ...ui.target.value, nodeRun: run as InspectorTarget['nodeRun'] }
    const w = await ui.render()
    expect(w.find('[data-test="test-card-header-state"]').exists()).toBe(false)
    const chip = w.get('[data-test="test-card-header-code-run-stop"]')
    expect(chip.text()).toBe('실행 못 함')
    expect(chip.attributes('title')).toBe('테스트 코드 실행을 시작하지 못함 (attempt_worktree_prepare_failed:group_input_missing)')
    expect(chip.attributes('data-tone')).toBe('danger')
  })

  it.each([
    ['test_code_run_refused:failure_origin_pending', '원인 확인 대기', 'warning', '테스트 코드 실행을 시작하지 못함 (failure_origin_pending)'],
    ['test_code_run_failed:runner_exited', '실행 실패', 'danger', '테스트 코드 실행이 결과 없이 끝남 (runner_exited)'],
  ])('the code run stop chip of %s is "%s" (%s); the hover is unchanged', async (cause, label, tone, title) => {
    const run = { status: 'open', stage: 'result', resultDocId: null, openedAt: null, finishedAt: null, dispatchErrorCode: cause,
      waitReason: { code: 'ai_unavailable', detail: cause, role: 'execution' }, runningExecutionCount: 0, requestedExecutionCount: 0 }
    ui.target.value = { ...ui.target.value, nodeRun: run as InspectorTarget['nodeRun'] }
    const w = await ui.render()
    const chip = w.get('[data-test="test-card-header-code-run-stop"]')
    expect(chip.text()).toBe(label)
    expect(chip.attributes('data-tone')).toBe(tone)
    expect(chip.attributes('title')).toBe(title)
  })

  it('while the card still works (report written / reviewed, a rerun), its header tells that, not the result verdict', async () => {
    // every case has a result (the test stage alone says "확인 필요 3") but the card is still running
    const run = { status: 'review', resultDocId: TSR_DOC, openedAt: null, finishedAt: null, nodeRunning: true }
    ui.target.value = {
      ...ui.target.value,
      nodeRun: run as InspectorTarget['nodeRun'],
      cardDocuments: [...ui.target.value.cardDocuments, { slot: 'report', docType: 'TSR', docId: TSR_DOC, title: 'Report', author: 'ai', status: 'open', docReviewStatus: 'revised' }],
    }
    const w = await ui.render()
    expect(ui.contexts.one.presentation.value.stage).toBe(5)
    expect(w.find('[data-test="test-card-header-state"]').exists()).toBe(false)
    const chip = w.get('[data-test="test-card-header-working"]')
    expect(chip.attributes('data-card-state')).toBe('working')
    expect(chip.text()).toBe(i18n.global.t('gui.designer.center.card_states.working'))
  })

  it('once the card stops working, the header shows the result verdict again', async () => {
    const run = { status: 'review', resultDocId: TSR_DOC, openedAt: null, finishedAt: null, nodeRunning: false }
    ui.target.value = { ...ui.target.value, nodeRun: run as InspectorTarget['nodeRun'] }
    const w = await ui.render()
    expect(w.find('[data-test="test-card-header-working"]').exists()).toBe(false)
    expect(w.get('[data-test="test-card-header-state"]').text()).toBe('확인 필요 3')
  })

  it('a live test run keeps its own running stage in the header while the card works', async () => {
    const current = server.views.get(TS_DOC)!
    current.active_run = liveRun('run-live')
    current.last_execution = current.active_run
    const run = { status: 'open', resultDocId: null, openedAt: null, finishedAt: null, nodeRunning: true }
    ui.target.value = { ...ui.target.value, nodeRun: run as InspectorTarget['nodeRun'] }
    const w = await ui.render()
    expect(w.find('[data-test="test-card-header-working"]').exists()).toBe(false)
    expect(w.get('[data-test="test-card-header-state"]').attributes('data-stage')).toBe('4')
  })

  it('starts before any report exists using the scenario TS and cancels the test run id; the tab has no ▶ / ■', async () => {
    server.views.set(TS_DOC, tsDocument({ latest_result: null, effective_result: null, run_history: [], last_execution: null, tsr_doc_id: null }))
    const w = await ui.render()
    const card = ui.contexts.one
    expect(outsideLines(w)).toHaveLength(0)
    expect(w.find('[data-test="test-spec-run"]').exists()).toBe(false)
    expect(card.can('run').enabled).toBe(true)
    // the start is held until the server answers; the run is not live before that
    const gate = apiFake.hold()
    server.next('run', gate.reply)
    const started = card.run()
    await settle(3)
    expect(await card.run()).toBe(false)
    expect(server.requests('POST', '/test-spec/runs')).toHaveLength(1)
    expect(server.requests('POST', '/test-spec/runs')[0]!.path).toContain(TS_DOC)
    const current = server.views.get(TS_DOC)!
    current.active_run = liveRun('run-live')
    gate.release(apiFake.ok({ run_id: 'run-live', status: 'running' }))
    expect(await started).toBe(true)
    await card.reload()
    await settle(3)
    expect(await card.cancel()).toBe(true)
    await settle(3)
    expect(server.requests('POST', '/cancel')[0]!.path).toContain('/run-live/cancel')
    expect(w.find('[data-test="test-spec-cancel"]').exists()).toBe(false)
    expect(w.find('[data-test="test-spec-reason"]').exists()).toBe(false)
  })

  it('a setting changed by a window updates the settings tab; OFF removes the brief line only after acceptance', async () => {
    const w = await ui.render()
    const card = ui.contexts.one
    expect(w.get('[data-slot="brief"] [data-test="test-card-brief-edit"]').attributes('disabled')).toBeUndefined()
    expect(await ui.contexts.two.changeSetting('follow_scope', 'full')).toBe(true)
    await settle(3)
    expect(w.get('[data-test="settings-follow_scope"]').text()).toContain('요약 + 로그 · 증거')
    // the write waits; the brief line remains until the server accepts OFF
    const gate = apiFake.hold()
    server.next('setting', gate.reply)
    const change = card.changeSetting('instruction', 'omit')
    await settle(3)
    expect(w.find('[data-slot="brief"]').exists()).toBe(true)
    server.stored.set('gn_a', { ...server.stored.get('gn_a'), instruction: 'omit' })
    gate.release(apiFake.ok(server.settingsOf('gn_a')))
    expect(await change).toBe(true)
    await settle(3)
    expect(w.find('[data-slot="brief"]').exists()).toBe(false)
    expect(w.find('[data-slot="scenario"]').exists()).toBe(true)
    expect(ui.contexts.two.settings.node.value?.fields.instruction.value).toBe('omit')
  })

  it('a refused scope change restores the server value for every consumer and shows its failure', async () => {
    const w = await ui.render()
    server.next('setting', httpError(422, { error: 'invalid_request' }))
    expect(await ui.contexts.one.changeSetting('follow_scope', 'full')).toBe(false)
    await settle(3)
    expect(ui.contexts.two.settings.node.value?.fields.follow_scope.value).toBe('summary')
    expect(w.get('[data-test="settings-follow_scope"]').text()).toContain('결함 요약')
    expect(w.get('[data-field="follow_scope"]').attributes('title')).toContain('저장')
  })

  it('late reads and a late permission refusal cannot affect the next card; returning restores its drafts/windows', async () => {
    await ui.render()
    const old = ui.contexts.one
    old.openWindow('scenario')
    old.windows.scenario.minimized = true
    old.windows.scenario.geometry.left = 123
    old.drafts['case:TC-1'] = { title: 'unsaved' }
    const gate = apiFake.hold()
    server.next('run', gate.reply)
    const started = old.run()
    await settle(3)
    ui.target.value = makeTarget('gn_b', OTHER_TS_DOC)
    await settle(3)
    const next = ui.contexts.one
    expect(next).not.toBe(old)
    gate.release(httpError(403, { error: 'permission_denied' }))
    expect(await started).toBe(false)
    await settle(3)
    expect(next.test.failure.value).toBeNull()
    expect(next.can('run').enabled).toBe(true)
    ui.target.value = makeTarget()
    await settle(3)
    expect(ui.contexts.one).toBe(old)
    expect(old.test.failure.value).toBeNull()
    expect(old.windows.scenario).toMatchObject({ open: true, minimized: true, geometry: { left: 123 } })
    expect(old.drafts['case:TC-1']).toEqual({ title: 'unsaved' })
  })

  it('rewrite-all keeps the previous stage and open drafts through transient empty/failed reads', async () => {
    await ui.render()
    const card = ui.contexts.one
    card.openWindow('scenario')
    card.openWindow('case', 'TC-1')
    card.drafts.case = 'draft'
    server.activity = { active: true, action_scope: 'edit', status: 'running', doc_ref: TS_DOC, run_id: 'ai-write' }
    await card.reload()
    await settle(3)
    expect(card.writing.value).toBe('rewrite-all')
    const previousStage = card.presentation.value.stage
    server.views.set(TS_DOC, tsDocument({ cases: [], latest_result: null, effective_result: null }))
    await card.test.reload()
    await settle(3)
    expect(card.presentation.value.stage).toBe(previousStage)
    expect(card.windows.case.open).toBe(true)
    expect(card.windows.scenario.open).toBe(true)
    expect(card.can('caseSave').reason).toBe('guard.writing')
    expect(card.canOpen('scenario')).toBe(true)
    expect(card.canOpen('case')).toBe(false)
    expect(await card.run()).toBe(false)
    expect(await card.saveCases(NO_PIN, () => [])).toBe(false)
    expect(await card.changeSetting('result_cause', 'human')).toBe(false)
    server.activity = { active: false }
    server.views.delete(TS_DOC) // the test read now fails
    await card.reload()
    await settle(3)
    expect(card.writing.value).toBeNull()
    expect(card.presentation.value.stage).toBe(previousStage)
    expect(card.drafts.case).toBe('draft')
  })

  it('initial writing blocks scenario/report entry; another document AI run is only a Flow guard', async () => {
    server.views.set(TS_DOC, tsDocument({ cases: [], latest_result: null, effective_result: null }))
    await ui.render()
    const card = ui.contexts.one
    server.activity = { active: true, action_scope: 'edit', status: 'running', doc_ref: OTHER_TS_DOC }
    await card.reload()
    await settle(3)
    expect(card.writing.value).toBeNull()
    expect(card.presentation.value.stage).toBe(1)
    server.activity = { active: true, action_scope: 'edit', status: 'running', doc_ref: TS_DOC }
    await card.reload()
    await settle(3)
    expect(card.writing.value).toBe('initial')
    expect(card.presentation.value.stage).toBe(2)
    expect(card.canOpen('scenario')).toBe(false)
    // Reading an existing report stays available while the scenario is written.
    expect(card.canOpen('report')).toBe(true)
  })

  it('the latest revision view and the revision a run goes on with keep cases, results and â¶ open; a past revision and an archived Flow stay locked', async () => {
    await ui.render()
    const card = ui.contexts.one
    const reasons = () => (['caseSave', 'caseAdd', 'caseDelete', 'run', 'rewriteAll', 'remark'] as const).map((op) => card.can(op).reason)
      .concat([card.can('resultEntry', 'TC-1').reason, card.can('rerunCase', 'TC-1').reason])
    const editable = reasons()
    expect(card.can('caseSave').reason).toBeNull()
    for (const view of [{ viewsLatest: true, editLock: null }, { viewsLatest: false, editLock: 'run' as const }]) {
      ui.target.value = { ...ui.target.value, readOnly: 'revision', ...view }
      await settle(3)
      expect(reasons()).toEqual(editable)
    }
    ui.target.value = { ...ui.target.value, readOnly: 'revision', viewsLatest: false, editLock: 'unknown' }
    await settle(3)
    for (const reason of reasons()) expect(reason).toBe('reason.read_only_revision')
    ui.target.value = { ...ui.target.value, readOnly: 'archived', viewsLatest: true, editLock: 'run' }
    await settle(3)
    for (const reason of reasons()) expect(reason).toBe('reason.read_only_archived')
  })

  it('direct commands enforce readonly, disposal and AI guards in order; an approval locks no edit; cancel still works', async () => {
    await ui.render()
    const card = ui.contexts.one
    // a past revision (not the Flow's latest, no run going on with it) stays locked
    ui.target.value = { ...ui.target.value, readOnly: 'revision', viewsLatest: false, editLock: null }
    await settle(3)
    expect(card.can('caseSave').reason).toBe('reason.read_only_revision')
    expect(await card.saveCases(NO_PIN, () => [])).toBe(false)
    expect(await card.run()).toBe(false)
    expect(card.canOpen('scenario')).toBe(true)
    ui.target.value = { ...ui.target.value, readOnly: null }
    server.disposed = true
    await card.reload()
    expect(card.can('run').reason).toBe('reason.disposed')
    expect(await card.enterResult({ case_id: 'TC-3', status: 'PASS' })).toBe(false)
    server.disposed = false
    server.activity = { active: true, action_scope: 'edit', status: 'running', doc_ref: OTHER_TS_DOC, mutation_locked: true }
    await card.reload()
    expect(card.can('caseDelete').reason).toBe('reason.ai_running')
    expect(card.can('caseSave').reason).toBe('reason.ai_running')
    expect(card.can('rewriteAll').reason).toBe('reason.ai_running')
    // an approved scenario (not editable) locks nothing; the server moves the approval back to working.
    server.activity = { active: false }
    server.editableFor = () => false
    await card.reload()
    expect(card.can('caseSave').reason).toBeNull()
    expect(card.can('caseDelete').reason).toBeNull()
    expect(card.can('caseAdd').reason).toBeNull()
    expect(card.can('rewriteAll').reason).toBeNull()
    expect(server.requests('POST', '/revisions')).toHaveLength(0)
    expect(server.requests('POST', '/runs')).toHaveLength(0)
    expect(server.requests('POST', '/test-results')).toHaveLength(0)
    server.views.get(TS_DOC)!.active_run = liveRun('run-live')
    server.disposed = true
    server.activity = { active: true, action_scope: 'edit', status: 'running', doc_ref: OTHER_TS_DOC }
    await card.reload()
    expect(await card.cancel()).toBe(true)
    expect(server.requests('POST', '/cancel')[0]!.path).toContain('/run-live/cancel')
  })

  it('keeps the case and remark windows of a card read through the scenario API open when its test view is read again', async () => {
    // the cases are the scenario API's: the TS document's own case list is empty, so hasScenario stays false
    server.views.set(TS_DOC, tsDocument({ cases: [], latest_result: null, effective_result: null }))
    testScenarioServer()
    await ui.render()
    await settle(3)
    const card = ui.contexts.one
    expect(card.presentation.value.hasScenario).toBe(false)
    expect(card.openWindow('case', 'TC-001')).toBe(true)
    expect(card.openWindow('remark', 'TC-001')).toBe(true)
    // coming back to the browser reads the card again: loading → ready
    const read = card.test.reload()
    expect(card.test.status.value).toBe('loading')
    await read
    await settle(3)
    expect(card.test.status.value).toBe('ready')
    expect(card.windows.case.open).toBe(true)
    expect(card.windows.case.caseId).toBe('TC-001')
    expect(card.windows.remark.open).toBe(true)
  })
})
