// The case window's authoring: adding and saving a case (its hidden fields, its time limit from the card), the mode and
// failure-policy choices and their defaults, deletion, the first case of an empty scenario, the run and 실시 buttons of
// an approved scenario, and the remark window's ✓ Resolve.
import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { toTestSpecView } from '@/features/document'
import { caseDraft, mergeCase } from '@/features/designer/inspector/features/testSpec/windows/scenarioWindowModel'
import { settle } from '@testkit/time/settle'
import { httpError } from '@testkit/network/httpErrors'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { fullCases, fullCasePayloads, savedWith, setView, testCardWindowServer, type WindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { TS_DOC } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import { fakeClock } from '@testkit/time/fakeClock'

installInspectorFeatureMessages()

let server: WindowServer
let ui: WindowsUi

beforeEach(() => {
  fakeClock()
  server = testCardWindowServer()
  ui = windowsUi()
})
afterEach(() => ui.dispose())

const segmentOn = (w: VueWrapper, name: string) => w.get(`[data-test="${name}"]`).findAll('button').find((b) => b.attributes('aria-checked') === 'true')!.text()
const pick = (w: VueWrapper, name: string, label: string) => w.get(`[data-test="${name}"]`).findAll('button').find((b) => b.text() === label)!.trigger('click')

/** The text drafts are opened in their own modeless windows, then saved together by the case. */
async function fillText(w: VueWrapper, field: string, value: string) {
  if (!w.find('[data-test="case-' + field + '"]').exists()) {
    await w.get('[data-test="case-edit-' + field + '"]').trigger('click')
    await settle(2)
  }
  await w.get('[data-test="case-' + field + '"]').setValue(value)
}

/** The fields of a new case: its title, content, procedure, expected result and command. */
async function fillNewCase(w: VueWrapper) {
  await w.get('[data-test="case-title"]').setValue('New case')
  await fillText(w, 'content', 'R new')
  await fillText(w, 'procedure', 'Inspect')
  await fillText(w, 'expected', 'Visible')
  await fillText(w, 'command', 'node --test tests/new.test.mjs')
}

describe('a new case is saved with its hidden fields and its time limit', () => {
  it('adds a complete case, preserving existing hidden fields and reopening the saved case', async () => {
    const w = await ui.render(['case'])
    ui.session().closeWindow('case'); ui.session().openWindow('case', '__new__'); await settle(3)
    await fillNewCase(w)
    await w.get('[data-test="case-save"]').trigger('click'); await settle(3)
    const body = server.saved('spec')[0]
    expect(body.cases.slice(0, 2)).toEqual(fullCasePayloads())
    expect(body.cases[2]).toMatchObject({ case_id: 'TC-3', title: 'New case', content: 'R new', procedure: 'Inspect', expected: 'Visible', check_points: null, check: 'code',
      automation_ref: null, run_command: 'node --test tests/new.test.mjs' })
    expect(ui.session().windows.case.open).toBe(false)
    ui.session().openWindow('case', 'TC-3'); await settle(3)
    expect(w.get('[data-test="case-title"]').element).toHaveProperty('value', 'New case')
  })

  it('a new code case starts at the card time per verification and is saved without a limit of its own', async () => {
    // my own code case time (card-run-defaults) is not what a new case takes any more: the card's ⚙ verify_run_sec is.
    server.myTimeout = 900
    server.stored.set('gn_a', { ...server.stored.get('gn_a'), verify_run_sec: 600 })
    const w = await ui.render(['case'])
    ui.session().closeWindow('case'); ui.session().openWindow('case', '__new__'); await settle(3)
    expect(ui.session().drafts['t2:case:__new__']).toMatchObject({ timeout_sec: 600, timeoutShown: 600 })
    await fillNewCase(w)
    expect(w.get('[data-test="case-save"]').attributes('disabled')).toBeUndefined()
    await w.get('[data-test="case-save"]').trigger('click'); await settle(3)
    const added = (server.saved('spec')[0].cases as Record<string, unknown>[]).find((item) => item.case_id === 'TC-3')!
    expect(added).toMatchObject({ case_id: 'TC-3', check: 'code' })
    expect('timeout_sec' in added).toBe(false)
  })

  it('a new code case changed from the card value is saved with its own limit', async () => {
    server.stored.set('gn_a', { ...server.stored.get('gn_a'), verify_run_sec: 600 })
    const w = await ui.render(['case'])
    ui.session().closeWindow('case'); ui.session().openWindow('case', '__new__'); await settle(3)
    await fillNewCase(w)
    const draft = ui.session().drafts['t2:case:__new__'] as { timeout_sec: number }
    draft.timeout_sec = 1200; await settle(1)
    await w.get('[data-test="case-save"]').trigger('click'); await settle(3)
    expect(server.saved('spec')[0].cases).toEqual(expect.arrayContaining([expect.objectContaining({ case_id: 'TC-3', timeout_sec: 1200 })]))
  })
})

describe('verification modes and the case save contract', () => {
  it('keeps Save disabled while the case is unchanged, so a save never raises the revision for nothing', async () => {
    const w = await ui.render(['case'], 'TC-2'); await settle(3)
    const save = () => w.get('[data-test="case-save"]')
    expect(save().attributes('disabled')).toBeDefined()
    expect(save().attributes('title')).toBeFalsy()
    await save().trigger('click'); await settle(3)
    expect(server.saved('spec')).toHaveLength(0)
    // a change turns it on; changing it back (direct check → run code → direct check) turns it off again: the checker stays.
    await pick(w, 'case-mode', '코드 실행'); await settle(2)
    expect(save().attributes('disabled')).toBeUndefined()
    await pick(w, 'case-mode', '직접 확인'); await settle(2)
    expect(save().attributes('disabled')).toBeDefined()
    await save().trigger('click'); await settle(3)
    expect(server.saved('spec')).toHaveLength(0)
  })

  it('selects, saves and reopens run code', async () => {
    const w = await ui.render(['case'], 'TC-2'); await settle(3)
    expect(segmentOn(w, 'case-mode')).toBe('직접 확인')
    await pick(w, 'case-mode', '코드 실행'); await settle(2)
    expect(segmentOn(w, 'case-mode')).toBe('코드 실행')
    expect(w.find('[data-test="case-edit-command"]').exists()).toBe(true)
    await fillText(w, 'command', 'node --test tests/manual.test.mjs')
    await w.get('[data-test="case-save"]').trigger('click'); await settle(3)
    const body = server.saved('spec')[0]
    expect(body.cases[0]).toEqual(fullCasePayloads()[0])
    expect(body.cases[1]).toMatchObject({ case_id: 'TC-2', check: 'code', checker: null, required: false, automation_ref: null,
      run_command: 'node --test tests/manual.test.mjs' })
    expect(ui.session().windows.case.open).toBe(false)
    ui.session().openWindow('case', 'TC-2'); await settle(3)
    expect(segmentOn(w, 'case-mode')).toBe('코드 실행')
  })

  it('selects, saves and reopens direct check on a code case: its checker becomes ai', async () => {
    const w = await ui.render(['case'], 'TC-1'); await settle(3)
    expect(segmentOn(w, 'case-mode')).toBe('코드 실행')
    await pick(w, 'case-mode', '직접 확인'); await settle(2)
    expect(w.find('[data-test="case-edit-command"]').exists()).toBe(false)
    expect(w.find('[data-test="case-ai-hint"]').exists()).toBe(false)
    await w.get('[data-test="case-save"]').trigger('click'); await settle(3)
    const body = server.saved('spec')[0]
    expect(body.cases[0]).toMatchObject({ case_id: 'TC-1', check: 'manual', checker: 'ai' })
    expect(body.cases[1]).toEqual(fullCasePayloads()[1])
    ui.session().openWindow('case', 'TC-1'); await settle(3)
    expect(segmentOn(w, 'case-mode')).toBe('직접 확인')
  })

  it.each(['ai', 'human'] as const)('retains the saved %s checker when a direct-check case is edited', async (checker) => {
    setView(server, { cases: [fullCases()[0], { ...fullCases()[1], execution_mode: checker === 'ai' ? 'ai' : 'manual', check: 'manual', checker }] })
    const w = await ui.render(['case'], 'TC-2')
    expect(segmentOn(w, 'case-mode')).toBe('직접 확인')
    await w.get('[data-test="case-title"]').setValue('Checked')
    await w.get('[data-test="case-save"]').trigger('click'); await settle(3)
    expect(server.saved('spec')[0].cases[1]).toMatchObject({ case_id: 'TC-2', title: 'Checked', check: 'manual', checker, required: false })
    expect(server.saved('spec')[0].cases[0]).toEqual(fullCasePayloads()[0])
    ui.session().openWindow('case', 'TC-2'); await settle(3)
    expect(segmentOn(w, 'case-mode')).toBe('직접 확인')
  })

  it('starts a new code case and saves the new schema defaults', async () => {
    const w = await ui.render(['case'])
    ui.session().closeWindow('case'); ui.session().openWindow('case', '__new__'); await settle(3)
    expect(segmentOn(w, 'case-mode')).toBe('코드 실행')
    expect(w.find('[data-test="case-required"]').exists()).toBe(false)
    expect(w.find('[data-test="case-edit-command"]').exists()).toBe(true)
    await fillNewCase(w)
    await w.get('[data-test="case-save"]').trigger('click'); await settle(3)
    const body = server.saved('spec')[0]
    expect(body.cases.slice(0, 2)).toEqual(fullCasePayloads())
    expect(body.cases[2]).toMatchObject({ case_id: 'TC-3', check: 'code', checker: null, required: true, category: null, automation_ref: null })
  })

  it('opens a stored case on its own check rather than the new-case default', async () => {
    const w = await ui.render(['case'])
    expect(segmentOn(w, 'case-mode')).toBe('코드 실행')
    ui.session().openWindow('case', 'TC-2'); await settle(3)
    expect(segmentOn(w, 'case-mode')).toBe('직접 확인')
    expect(w.find('[data-test="case-edit-command"]').exists()).toBe(false)
    expect(w.find('[data-test="case-required"]').exists()).toBe(false)
  })

  it('adds a new case without changing the hidden required flags of an all-optional scenario', async () => {
    setView(server, { cases: fullCases().map((c) => ({ ...c, required: false })) })
    const w = await ui.render(['case'])
    ui.session().closeWindow('case'); ui.session().openWindow('case', '__new__'); await settle(3)
    await fillNewCase(w)
    expect(w.get('[data-test="case-save"]').attributes('disabled')).toBeUndefined()
    await w.get('[data-test="case-save"]').trigger('click'); await settle(3)
    expect(server.saved('spec')[0].cases.slice(0, 2)).toEqual(fullCasePayloads().map(c => ({ ...c, required: false })))
    expect(server.saved('spec')[0].cases[2]).toMatchObject({ case_id: 'TC-3', check: 'code', required: true })
  })

  it('preserves both legacy required flags while editing and reopening a saved case', async () => {
    const w = await ui.render(['case'])
    await w.get('[data-test="case-title"]').setValue('Updated title')
    expect(w.find('[data-test="case-required"]').exists()).toBe(false)
    await w.get('[data-test="case-save"]').trigger('click'); await settle(3)
    expect(server.saved('spec')[0].cases).toEqual([{ ...fullCasePayloads()[0], title: 'Updated title' }, fullCasePayloads()[1]])
    ui.session().openWindow('case', 'TC-1'); await settle(3)
    expect(w.get('[data-test="case-title"]').element).toHaveProperty('value', 'Updated title')
  })

  it('deletes the only required case without changing remaining optional cases', async () => {
    const w = await ui.render(['case'])
    await w.get('[data-test="case-delete"]').trigger('click')
    expect(w.get('[data-test="case-delete-submit"]').attributes('disabled')).toBeUndefined()
    await w.get('[data-test="case-delete-submit"]').trigger('click'); await settle(3)
    expect(server.saved('spec').at(-1)).toMatchObject({ title: 'Keep H1' })
    expect(server.saved('spec').at(-1)!.cases).toEqual([fullCasePayloads()[1]])
  })

  it('deletes the last case and returns to an authorable empty scenario', async () => {
    setView(server, { cases: [fullCases()[0]] })
    server.next('spec', savedWith(server, { cases: [], errors: [{ code: 'no_cases', message: 'No case' }] }))
    const w = await ui.render(['case'])
    await w.get('[data-test="case-delete"]').trigger('click')
    await w.get('[data-test="case-delete-submit"]').trigger('click'); await settle(3)
    expect(server.saved('spec').at(-1)!.cases).toEqual([])
    expect(ui.session().cases.value).toHaveLength(0); expect(ui.session().formatErrors.value).toHaveLength(0)
    expect(ui.session().can('caseAdd').enabled).toBe(true)
    expect(ui.session().openWindow('case', '__new__')).toBe(true)
  })

  it('retains null hidden fields that the current case contract does not require', () => {
    setView(server, { cases: [{ ...fullCases()[0], category: null, check_points: null }, fullCases()[1]] })
    const cases = toTestSpecView(server.views.get(TS_DOC)!).details!.cases
    const draft = caseDraft(cases[0], cases, 'Keep H1')
    draft.title = 'Edited'
    const payload = mergeCase(cases, draft)
    expect(payload[0]).toMatchObject({ title: 'Edited', category: null, check_points: null })
    expect(payload[1]).toEqual(fullCasePayloads()[1])
  })
})

describe('the first case, the edit after approval, the run and the remark resolution', () => {
  it('saves the first case of an empty scenario whose only title is the document title (8a: no Content changed)', async () => {
    // The empty scenario has no H1: the view shows the document title, the structured pin has none.
    setView(server, { title: null, doc_title: '첫 시나리오', intro: null, cases: [], errors: [], latest_result: null, effective_result: null, run_history: [], last_execution: null })
    const w = await ui.render(['case'])
    ui.session().closeWindow('case'); expect(ui.session().openWindow('case', '__new__')).toBe(true); await settle(3)
    expect(w.find('[data-test="case-conflict"]').exists()).toBe(false)
    await w.get('[data-test="case-title"]').setValue('First')
    await fillText(w, 'procedure', 'Run it')
    await fillText(w, 'expected', 'Works')
    await fillText(w, 'command', 'node --test tests/first.test.mjs')
    expect(w.get('[data-test="case-save"]').attributes('disabled')).toBeUndefined()
    await w.get('[data-test="case-save"]').trigger('click'); await settle(3)
    expect(server.saved('spec')).toHaveLength(1)
    const body = server.saved('spec')[0]
    expect(body.cases).toHaveLength(1)
    expect(body.cases[0]).toMatchObject({ case_id: 'TC-1', title: 'First', procedure: 'Run it', expected: 'Works', run_command: 'node --test tests/first.test.mjs' })
    expect(body.title).toBe('첫 시나리오')
    expect(w.find('[data-test="case-conflict"]').exists()).toBe(false)
    expect(ui.session().windows.case.open).toBe(false)
    expect(ui.session().cases.value.map((c) => c.caseId)).toEqual(['TC-1'])
  })

  it('deletes a case of an approved (not editable) scenario', async () => {
    server.editableFor = () => false
    const w = await ui.render(['case'])
    expect(ui.session().can('caseSave').enabled).toBe(true)
    expect(w.get('[data-test="case-delete"]').attributes('disabled')).toBeUndefined()
    await w.get('[data-test="case-delete"]').trigger('click')
    await w.get('[data-test="case-delete-submit"]').trigger('click'); await settle(3)
    expect(server.saved('spec').at(-1)!.cases).toEqual([fullCasePayloads()[1]])
    expect(ui.session().windows.case.open).toBe(false)
    expect(ui.session().cases.value.map((c) => c.caseId)).toEqual(['TC-2'])
  })

  it('edits and saves a case of an approved (not editable) scenario', async () => {
    server.editableFor = () => false
    const w = await ui.render(['case'])
    await w.get('[data-test="case-title"]').setValue('Edited after approval')
    expect(w.get('[data-test="case-save"]').attributes('disabled')).toBeUndefined()
    await w.get('[data-test="case-save"]').trigger('click'); await settle(3)
    expect(server.saved('spec')[0].cases).toEqual(expect.arrayContaining([expect.objectContaining({ case_id: 'TC-1', title: 'Edited after approval' })]))
  })

  it('▶ Run runs the saved case through the existing case run and reads the card again (result and log box)', async () => {
    const w = await ui.render(['case'])
    const run = w.get('[data-test="case-run"]')
    expect(run.attributes('disabled')).toBeUndefined()
    const reads = server.requests('GET', '/test-document').length
    await run.trigger('click'); await settle(3)
    expect(server.requests('POST', '/cases/TC-1/run')).toHaveLength(1)
    expect(server.requests('GET', '/test-document').length).toBeGreaterThan(reads)
    expect(w.find('[data-test="case-run-failure"]').exists()).toBe(false)
  })

  it('a refused ▶ Run shows why in the case window; a changed command is saved before it can run', async () => {
    server.next('retry', httpError(409, { error: 'run_in_progress' }))
    const w = await ui.render(['case'])
    await w.get('[data-test="case-run"]').trigger('click'); await settle(3)
    expect(w.find('[data-test="case-run-failure"]').exists()).toBe(true)
    await fillText(w, 'command', 'node --test tests/changed.test.mjs')
    expect(w.get('[data-test="case-run"]').attributes('disabled')).toBeDefined()
    expect(w.find('[data-test="case-run-reason"]').exists()).toBe(true)
  })

  it('a new case has no ▶ Run', async () => {
    const w = await ui.render(['case'])
    ui.session().closeWindow('case'); ui.session().openWindow('case', '__new__'); await settle(3)
    expect(w.find('[data-test="case-run"]').exists()).toBe(false)
  })

  it('✓ Resolve resolves an open remark; the resolver comes before an older AI answer, an AI resolution shows its answer', async () => {
    server.remarks = [
      { remark_id: 'r1', case_id: 'TC-1', text: 'Check the edge', phase: 'case_write', state: 'open', author: { kind: 'ai', name: 'Reviewer' }, ai_reply: 'Old AI answer', created_at: '2026-11-26T01:00:00Z' },
      { remark_id: 'r2', case_id: 'TC-1', text: 'Typo', phase: 'case_write', state: 'resolved', author: { kind: 'human', name: 'Lee' }, ai_reply: 'Fixed by AI', created_at: '2026-11-26T00:00:00Z' },
    ]
    const w = await ui.render(['remark'])
    expect(w.findAll('[data-test="remark-open"]')).toHaveLength(1)
    expect(w.get('[data-remark="r2"] [data-test="remark-resolved-reply"]').text()).toContain('Fixed by AI')
    await w.get('[data-test="remark-resolve"]').trigger('click'); await settle(3)
    expect(server.requests('PATCH', '/remarks/r1').map((request) => request.body)).toEqual([{ state: 'resolved' }])
    expect(w.find('[data-test="remark-open"]').exists()).toBe(false)
    const reply = w.get('[data-remark="r1"] [data-test="remark-resolved-reply"]').text()
    expect(reply).toContain('Kim'); expect(reply).not.toContain('Old AI answer')
  })
})

describe('the case execution without a working folder', () => {
  it.each(['exit_zero_required', 'output_evidence_required'])('records an execution by hand while the evidence says %s; no pass line is drawn', async (passReason) => {
    setView(server, { run_available: false })
    server.evidence = { attachments: [], cases: { 'TC-1': { attempt: 1, pass_reason: passReason } } }
    const w = await ui.render(['case']); await settle(3)
    const buttons = w.get('[data-test="case-execution"]').findAll('button')
    expect(buttons.map((button) => [button.text(), button.attributes('disabled') !== undefined])).toEqual([['미실시', false], ['실시', false], ['불량', false], ['안함', false]])
    expect(w.find('[data-test="case-pass-reason"]').exists()).toBe(false)
    await buttons.find((button) => button.text() === '실시')!.trigger('click'); await settle(3)
    expect(server.requests('POST', '/test-results').at(-1)!.body).toMatchObject({ doc_id: TS_DOC, results: [{ case_id: 'TC-1', result: 'pass' }] })
    expect(w.get('[data-test="case-run"]').attributes('disabled')).toBeDefined()
  })
})

describe('broken execution and the delete confirmation of the case window', () => {
  it('records broken at once as the stored BLOCKED verdict with no reason; skipped keeps its one-line reason', async () => {
    const w = await ui.render(['case']); await settle(3)
    const option = (label: string) => w.get('[data-test="case-execution"]').findAll('button').find((button) => button.text() === label)!
    await option('불량').trigger('click'); await settle(3)
    expect(w.find('[data-test="case-skip-reason"]').exists()).toBe(false)
    expect(server.requests('POST', '/test-results').at(-1)!.body).toEqual({ doc_id: TS_DOC, results: [{ case_id: 'TC-1', status: 'BLOCKED' }] })
    await option('안함').trigger('click'); await settle(1)
    await w.get('[data-test="case-skip-reason"]').setValue('No device')
    await w.get('[data-test="case-skip-submit"]').trigger('click'); await settle(3)
    expect(server.requests('POST', '/test-results').at(-1)!.body).toEqual({ doc_id: TS_DOC, results: [{ case_id: 'TC-1', result: 'skip', skip_reason: 'No device' }] })
  })

  it('keeps the delete confirmation on the work tab: the review tab closes it and it cannot be submitted there', async () => {
    const w = await ui.render(['case']); await settle(3)
    await w.get('[data-test="case-delete"]').trigger('click'); await settle(1)
    expect(w.find('[data-test="case-delete-confirm"]').exists()).toBe(true)
    await w.get('[data-test="case-tab-review"]').trigger('click'); await settle(1)
    expect(w.find('[data-test="case-delete-confirm"]').exists()).toBe(false)
    expect(w.find('[data-test="case-delete-submit"]').exists()).toBe(false)
    await w.get('[data-test="case-tab-work"]').trigger('click'); await settle(1)
    expect(w.find('[data-test="case-delete-confirm"]').exists()).toBe(false)
    expect(server.saved('spec')).toHaveLength(0)
  })
})
