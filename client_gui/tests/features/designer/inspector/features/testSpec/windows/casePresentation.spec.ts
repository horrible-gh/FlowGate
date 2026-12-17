import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { fullCases, setView, testCardWindowServer, type WindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { makeTarget } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardSessionHarness'
import { TS_DOC } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

installInspectorFeatureMessages()

let server: WindowServer
let ui: WindowsUi
beforeEach(() => {
  fakeClock()
  server = testCardWindowServer()
  ui = windowsUi()
})
afterEach(() => ui.dispose())

describe('case window presentation', () => {
  it('shows a single read-only revision badge and its reason without repeating the message', async () => {
    ui.target.value = { ...makeTarget(), readOnly: 'revision', viewsLatest: false }
    const w = await ui.render(['case'])
    expect(w.findAll('[data-test="case-readonly"]')).toHaveLength(1)
    const badge = w.get('[data-test="case-readonly"]')
    expect(badge.text()).toContain('읽기 전용')
    expect(badge.attributes('title')).toBe('확정 리비전을 보고 있어 바꿀 수 없습니다')
    expect(w.text()).not.toContain('읽기 전용입니다')
    expect(w.text()).not.toContain('draft 보기에서')
    expect(w.find('[data-test="case-result-reason"]').exists()).toBe(false)
    expect(w.find('[data-test="case-run-reason"]').exists()).toBe(false)
  })

  it.each([['the latest revision', { viewsLatest: true, editLock: null }], ['the revision a run goes on with', { viewsLatest: false, editLock: 'run' as const }]])(
    'has no read-only badge in a revision view of %s; saving, the result and â¶ are not refused for the view', async (_label, view) => {
      ui.target.value = { ...makeTarget(), readOnly: 'revision', ...view }
      const w = await ui.render(['case'])
      expect(w.find('[data-test="case-readonly"]').exists()).toBe(false)
      expect(w.text()).not.toContain('ì½ê¸° ì ì©')
      expect(w.text()).not.toContain('íì  ë¦¬ë¹ì ì ë³´ê³  ìì´')
    },
  )

  it('has no read-only badge in an editable view', async () => {
    const w = await ui.render(['case'])
    expect(w.find('[data-test="case-readonly"]').exists()).toBe(false)
  })

  it('says an AI run holding the write lock once: the badge and its tooltip; ▶ keeps it as its tooltip, no line repeats it', async () => {
    server.activity = { active: true, action_scope: 'review', status: 'running', doc_ref: TS_DOC, mutation_locked: true }
    const w = await ui.render(['case']); await settle(3)
    const AI = 'AI 실행 중이라 테스트를 실행할 수 없습니다.'
    expect(w.findAll('[data-test="case-readonly"]')).toHaveLength(1)
    expect(w.get('[data-test="case-readonly"]').attributes('title')).toBe(AI)
    expect(w.get('[data-test="case-run"]').attributes('title')).toBe(AI)
    expect(w.text()).not.toContain(AI)
    expect(w.find('[data-test="case-run-reason"]').exists()).toBe(false)
    expect(w.find('[data-test="case-result-reason"]').exists()).toBe(false)
  })

  it('a chat answer (no write lock) locks nothing: no badge, ▶ is on', async () => {
    server.activity = { active: true, action_scope: 'chat', status: 'running', doc_ref: null, mutation_locked: false }
    const w = await ui.render(['case']); await settle(3)
    expect(w.find('[data-test="case-readonly"]').exists()).toBe(false)
    expect(w.get('[data-test="case-run"]').attributes('disabled')).toBeUndefined()
    expect(w.text()).not.toContain('AI 실행 중')
  })

  it('a view read again with nothing new for the case reads no evidence and keeps the pass reason (never "checking")', async () => {
    server.evidence = { attachments: [], cases: { 'TC-1': { attempt: 1, pass_reason: 'output_evidence_required' } } }
    const w = await ui.render(['case']); await settle(3)
    const listings = server.requests('GET', '/test-spec/evidence').length
    expect(w.get('[data-test="case-pass-reason"]').attributes('data-reason')).toBe('output_evidence_required')
    await ui.session().reload(); await settle(3)
    await ui.session().reload(); await settle(3)
    expect(server.requests('GET', '/test-spec/evidence')).toHaveLength(listings)
    expect(w.get('[data-test="case-pass-reason"]').attributes('data-reason')).toBe('output_evidence_required')
  })

  it.each([['automated', '코드 실행'], ['ai', 'AI 확인'], ['manual', '사람 확인']] as const)(
    'shows the stored check as it is: %s', async (mode, label) => {
      setView(server, { cases: [{ ...fullCases()[0], execution_mode: mode }, fullCases()[1]] })
      const w = await ui.render(['case'])
      const buttons = w.get('[data-test="case-mode"]').findAll('button')
      expect(buttons.map(b => b.text())).toEqual(['코드 실행', 'AI 확인', '사람 확인'])
      expect(buttons.find(b => b.attributes('aria-checked') === 'true')!.text()).toBe(label)
    },
  )

  it('shows the time limit explanation as a tooltip instead of a permanent line', async () => {
    const w = await ui.render(['case'])
    expect(w.find('[data-test="case-timeout-hint"]').exists()).toBe(false)
    expect(w.get('[data-test="case-timeout-field"]').attributes('title')).toContain('1분~30분')
  })

  it('shows a result in flight on the pressed result button, and a skip on its record button', async () => {
    const w = await ui.render(['case']); await settle(3)
    const option = (label: string) => w.get('[data-test="case-result"]').findAll('button').find(b => b.text() === label)!
    const pass = apiFake.hold()
    server.next('enter', pass.reply)
    await option('합격').trigger('click'); await settle(3)
    expect(option('합격').attributes('aria-busy')).toBe('true')
    expect(option('합격').find('[data-test="inspector-segment-spinner"]').exists()).toBe(true)
    expect(option('불합격').attributes('aria-busy')).toBeUndefined()
    expect(option('불합격').attributes('disabled')).toBeDefined()
    pass.release(apiFake.ok({ ok: true })); await settle(3)
    expect(server.requests('POST', '/test-results').at(-1)!.body).toMatchObject({ results: [{ case_id: 'TC-1', result: 'pass' }] })
    expect(w.find('[data-test="inspector-segment-spinner"]').exists()).toBe(false)
    expect(option('합격').attributes('aria-busy')).toBeUndefined()

    await option('스킵').trigger('click'); await settle(1)
    await w.get('[data-test="case-skip-reason"]').setValue('No device')
    const skip = apiFake.hold()
    server.next('enter', skip.reply)
    await w.get('[data-test="case-skip-submit"]').trigger('click'); await settle(3)
    expect(w.get('[data-test="case-skip-submit"]').attributes('aria-busy')).toBe('true')
    expect(w.get('[data-test="case-skip-submit"]').classes()).toContain('is-loading')
    expect(w.find('[data-test="inspector-segment-spinner"]').exists()).toBe(false)
    skip.release(apiFake.ok({ ok: true })); await settle(3)
    expect(server.requests('POST', '/test-results').at(-1)!.body).toMatchObject({ results: [{ case_id: 'TC-1', result: 'skip', skip_reason: 'No device' }] })
    expect(w.find('[data-test="case-skip-submit"]').exists()).toBe(false)
  })

  it('keeps the result field\'s lines when a result is recorded, goes stale or is skipped: who, the tag and the reason share one line', async () => {
    const report = (fields: Record<string, unknown>) => ({ run_id: 'tr_2', cases: [{ case_id: 'TC-1', title: 'Sort', check: 'code', result: 'not_run', evidence: { total: 0 }, ...fields }] })
    setView(server, { scenario_report: report({}) })
    const w = await ui.render(['case']); await settle(3)
    const lines = () => Array.from(w.get('[data-test="case-result"]').element.parentElement!.children).map(child => child.className)
    const before = lines()
    expect(w.findAll('[data-test="case-result-line"]')).toHaveLength(1)
    expect(w.find('[data-test="case-result-by"]').exists()).toBe(false)

    setView(server, { scenario_report: report({ result: 'pass', result_by: { kind: 'human', name: 'Kim' }, result_at: '2026-10-11T10:00:00Z', stale: true }) })
    await ui.session().reload(); await settle(3)
    expect(lines()).toEqual(before)
    const line = () => w.get('[data-test="case-result-line"]')
    expect(line().get('[data-test="case-result-by"]').text()).toContain('Kim')
    expect(line().find('[data-test="case-result-stale"]').exists()).toBe(true)

    setView(server, { scenario_report: report({ result: 'skip', result_by: { kind: 'human', name: 'Kim' }, result_at: '2026-10-11T10:00:00Z', skip_reason: 'No device' }) })
    await ui.session().reload(); await settle(3)
    expect(lines()).toEqual(before)
    expect(line().find('[data-test="case-result-stale"]').exists()).toBe(false)
    expect(line().get('[data-test="case-skip-shown"]').text()).toContain('No device')
    expect(line().get('.result-line').attributes('title')).toContain('No device')
  })
})
