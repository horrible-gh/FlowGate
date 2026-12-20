import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { windowsUi, type WindowsUi } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowHarness'
import { fullCases, setView, testCardWindowServer, type WindowServer } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardWindowServer'
import { makeTarget } from '@testkit/seed/features/designer/inspector/features/testSpec/testCardSessionHarness'
import { liveRun, TS_DOC } from '@testkit/seed/features/designer/inspector/features/testSpec/testSpecFixtures'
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

  it('a view read again with nothing new for the case reads no evidence; no pass line is drawn', async () => {
    server.evidence = { attachments: [], cases: { 'TC-1': { attempt: 1, pass_reason: 'output_evidence_required' } } }
    const w = await ui.render(['case']); await settle(3)
    const listings = server.requests('GET', '/test-spec/evidence').length
    expect(w.find('[data-test="case-pass-reason"]').exists()).toBe(false)
    await ui.session().reload(); await settle(3)
    await ui.session().reload(); await settle(3)
    expect(server.requests('GET', '/test-spec/evidence')).toHaveLength(listings)
    expect(w.find('[data-test="case-pass-reason"]').exists()).toBe(false)
  })

  it('has the work and review tabs: the work tab holds execution, then evidence and delete; the review tab holds the review result and remarks', async () => {
    const w = await ui.render(['case']); await settle(3)
    expect(w.findAll('[data-test="case-tabs"] button').map(b => b.text())).toEqual(['작업', '검수'])
    expect(w.get('[data-test="case-tab-work"]').attributes('aria-selected')).toBe('true')
    expect(w.get('[data-test="case-execution"]').findAll('button').map(b => b.text())).toEqual(['미실시', '실시', '불량', '안함'])
    const fields = w.findAll('.field > span:first-child').map(s => s.text())
    expect(fields.slice(fields.indexOf('실시'), fields.indexOf('실시') + 2)).toEqual(['실시', '증거'])
    expect(w.find('[data-test="case-delete"]').exists()).toBe(true)
    expect(w.find('[data-test="case-review"]').exists()).toBe(false)
    expect(w.find('[data-test="case-remarks"]').exists()).toBe(false)
    await w.get('[data-test="case-tab-review"]').trigger('click'); await settle(1)
    expect(w.get('[data-test="case-review"]').findAll('button').map(b => b.text())).toEqual(['미실시', '합격', '불합격'])
    expect(w.find('[data-test="case-remarks"]').exists()).toBe(true)
    expect(w.find('[data-test="case-execution"]').exists()).toBe(false)
    expect(w.find('[data-test="case-delete"]').exists()).toBe(false)
    expect(w.get('[data-test="case-tabs"]').text()).toBe('작업검수')
  })

  it('a review result of a case not carried out can only be fail, which asks a one-line reason and writes the case reviews', async () => {
    apiFake.on('POST /api/v1/documents/:doc/test-spec/case-reviews', apiFake.ok({ doc_id: TS_DOC, cases: [] }))
    const w = await ui.render(['case']); await settle(3)
    await w.get('[data-test="case-tab-review"]').trigger('click'); await settle(1)
    const option = (label: string) => w.get('[data-test="case-review"]').findAll('button').find(b => b.text() === label)!
    expect(option('미실시').attributes('disabled')).toBeDefined()
    expect(option('합격').attributes('disabled')).toBeDefined()
    expect(option('불합격').attributes('disabled')).toBeUndefined()
    await option('불합격').trigger('click'); await settle(1)
    expect(w.get('[data-test="case-review-submit"]').attributes('disabled')).toBeDefined()
    await w.get('[data-test="case-review-note"]').setValue('Wrong order')
    await w.get('[data-test="case-review-submit"]').trigger('click'); await settle(3)
    expect(server.requests('POST', '/case-reviews').map(r => r.body)).toEqual([{ results: [{ case_id: 'TC-1', result: 'fail', note: 'Wrong order' }] }])
    expect(w.find('[data-test="case-review-note"]').exists()).toBe(false)
    expect(w.find('[data-test="case-review-failure"]').exists()).toBe(false)
  })

  it('a case carried out can pass; the reviewer and time follow the review result, the finding as its tooltip', async () => {
    const reviews = [{ case_id: 'TC-1', execution: 'done', review_result: 'fail', review_note: 'Wrong order', reviewed_by: 'Kim', reviewed_at: '2026-10-11T10:00:00Z' }]
    apiFake.on('GET /api/v1/documents/:doc/test-spec/case-reviews', () => apiFake.ok({ doc_id: TS_DOC, cases: reviews }))
    apiFake.on('POST /api/v1/documents/:doc/test-spec/case-reviews', apiFake.ok({ doc_id: TS_DOC, cases: [] }))
    const w = await ui.render(['case']); await settle(3)
    expect(w.get('[data-test="case-execution"]').find('[aria-checked="true"]').text()).toBe('실시')
    await w.get('[data-test="case-tab-review"]').trigger('click'); await settle(1)
    const option = (label: string) => w.get('[data-test="case-review"]').findAll('button').find(b => b.text() === label)!
    expect(option('불합격').attributes('aria-checked')).toBe('true')
    const line = w.get('[data-test="case-review-line"]')
    expect(line.text()).toContain('Kim')
    expect(line.get('span').attributes('title')).toBe('Wrong order')
    expect(option('합격').attributes('disabled')).toBeUndefined()
    await option('합격').trigger('click'); await settle(3)
    expect(server.requests('POST', '/case-reviews').map(r => r.body)).toEqual([{ results: [{ case_id: 'TC-1', result: 'pass' }] }])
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

  it('shows an execution in flight on the pressed button and skipped on its record button; broken can be pressed', async () => {
    const w = await ui.render(['case']); await settle(3)
    const option = (label: string) => w.get('[data-test="case-execution"]').findAll('button').find(b => b.text() === label)!
    expect(option('불량').attributes('disabled')).toBeUndefined()
    const done = apiFake.hold()
    server.next('enter', done.reply)
    await option('실시').trigger('click'); await settle(3)
    expect(option('실시').attributes('aria-busy')).toBe('true')
    expect(option('실시').find('[data-test="inspector-segment-spinner"]').exists()).toBe(true)
    expect(option('안함').attributes('aria-busy')).toBeUndefined()
    expect(option('안함').attributes('disabled')).toBeDefined()
    done.release(apiFake.ok({ ok: true })); await settle(3)
    expect(server.requests('POST', '/test-results').at(-1)!.body).toMatchObject({ results: [{ case_id: 'TC-1', result: 'pass' }] })
    expect(w.find('[data-test="inspector-segment-spinner"]').exists()).toBe(false)
    expect(option('실시').attributes('aria-busy')).toBeUndefined()

    await option('안함').trigger('click'); await settle(1)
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

    // 미실시 drops a reason being written and records not run at once.
    await option('안함').trigger('click'); await settle(1)
    await option('미실시').trigger('click'); await settle(3)
    expect(w.find('[data-test="case-skip-reason"]').exists()).toBe(false)
    expect(server.requests('POST', '/test-results').at(-1)!.body).toMatchObject({ results: [{ case_id: 'TC-1', result: 'not_run' }] })
    expect(server.requests('POST', '/test-results')).toHaveLength(3)
  })

  it('draws the execution line only once there is something to say: who and the stale tag share it; a skip reason has its own line', async () => {
    const report = (fields: Record<string, unknown>) => ({ run_id: 'tr_2', cases: [{ case_id: 'TC-1', title: 'Sort', check: 'code', result: 'not_run', evidence: { total: 0 }, ...fields }] })
    setView(server, { scenario_report: report({}) })
    const w = await ui.render(['case']); await settle(3)
    const checked = () => w.get('[data-test="case-execution"]').get('[aria-checked="true"]').text()
    expect(checked()).toBe('미실시')
    expect(w.find('[data-test="case-result-line"]').exists()).toBe(false)

    setView(server, { scenario_report: report({ result: 'pass', result_by: { kind: 'human', name: 'Kim' }, result_at: '2026-10-11T10:00:00Z', stale: true }) })
    await ui.session().reload(); await settle(3)
    expect(checked()).toBe('실시')
    const line = () => w.get('[data-test="case-result-line"]')
    expect(line().get('[data-test="case-result-by"]').text()).toContain('Kim')
    expect(line().find('[data-test="case-result-stale"]').exists()).toBe(true)

    setView(server, { scenario_report: report({ result: 'skip', result_by: { kind: 'human', name: 'Kim' }, result_at: '2026-10-11T10:00:00Z', skip_reason: 'No device' }) })
    await ui.session().reload(); await settle(3)
    expect(checked()).toBe('안함')
    expect(line().find('[data-test="case-result-stale"]').exists()).toBe(false)
    expect(line().find('[data-test="case-skip-shown"]').exists()).toBe(false)
    expect(line().get('.result-line').attributes('title')).not.toContain('No device')
    expect(w.get('[data-test="case-skip-field"]').get('[data-test="case-skip-shown"]').text()).toBe('No device')
  })

  const RUN_ACTIVE = '실행이 진행 중입니다.'
  const tc1Run = () => liveRun('r-tc1', { selected_case_ids: ['TC-1'], created_at: '2026-10-11T10:00:00Z' })

  it('says a live run once, on the ▶ line of a code case; the result line does not repeat it', async () => {
    setView(server, { active_run: tc1Run() })
    const w = await ui.render(['case']); await settle(3)
    expect(w.get('[data-test="case-run-reason"]').text()).toBe(RUN_ACTIVE)
    expect(w.find('[data-test="case-result-reason"]').exists()).toBe(false)
    expect(w.text().split(RUN_ACTIVE)).toHaveLength(2)
  })

  it('a manual case has no ▶ line: the live run is said once, under the result', async () => {
    setView(server, { cases: [{ ...fullCases()[0], execution_mode: 'manual' }, fullCases()[1]], active_run: tc1Run() })
    const w = await ui.render(['case']); await settle(3)
    expect(w.find('[data-test="case-run-reason"]').exists()).toBe(false)
    expect(w.get('[data-test="case-result-reason"]').text()).toBe(RUN_ACTIVE)
    expect(w.text().split(RUN_ACTIVE)).toHaveLength(2)
  })
})
