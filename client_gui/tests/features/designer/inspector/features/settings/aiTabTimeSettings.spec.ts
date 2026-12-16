import { DOMWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import SettingsTab from '@/features/designer/inspector/features/settings/SettingsTab.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { target as cardTarget } from '@testkit/seed/features/ai/roleReplies'
import {
  aiRowLabels, aiTabField, mountAiTab, openAiGear, prepareAiTab, typeAiDuration, type AiTabRaw,
} from '@testkit/seed/features/designer/inspector/features/settings/aiTabServer'
import { settle } from '@testkit/time/settle'

const TEST_TIME = { auto_case_timeout_sec: 120, ai_judge_mode: 'case_count', ai_judge_run_sec: 120, ai_judge_runs: 5 }
const RUN_TIME = { time_limit_sec: 14400, verify_max_runs: 10, verify_run_sec: 60 }

/** The card settings the server holds: the given values are stored; every other setting keeps its default. */
function settingsRaw(kind: 'run' | 'test', values: Record<string, unknown> = {}): AiTabRaw {
  const base: Record<string, unknown> = kind === 'test'
    ? { instruction: 'use', run_ai: null, review_ai: null, review_count: 1, case_review_count: 1, result_cause: 'ai', follow_scope: 'summary', ...TEST_TIME }
    : { instruction: 'use', instruction_ai: null, run_ai: null, review_ai: null, review_count: 1, restart: 3, review_basis: 'type', after_review_exhausted: 'continue', instruction_review_ai: null, instruction_review_count: 0, ...RUN_TIME }
  const defaults: Record<string, unknown> = { ...base }
  const all = { ...base, ...values }
  const choices = (name: string) => name.endsWith('count') || name === 'restart' ? [-1, 0, 1, 2, 3]
    : name === 'ai_judge_mode' ? ['case_count', 'fixed'] : name === 'ai_judge_runs' || name === 'verify_max_runs' ? [1, 2, 3, 5, 10]
      : name === 'review_basis' ? ['type', 'last'] : name === 'after_review_exhausted' ? ['continue', 'stop'] : name === 'instruction' ? ['use', 'omit']
        : name === 'result_cause' ? ['ai', 'human'] : name === 'follow_scope' ? ['summary', 'full'] : null
  const fields = Object.fromEntries(Object.entries(all).map(([name, value]) => [
    name, aiTabField(name, value, defaults[name], choices(name), name in values),
  ]))
  return {
    card_kind: kind,
    settings_version: 3,
    locked: false,
    fields,
    ai_roles: {
      options_state: 'ok',
      options: [{ id: 'a', name: 'Claude' }],
      card_init_state: 'explicit',
      has_legacy_roles: false,
      preserved: {},
      roles: {
        ...(kind === 'run' ? { instruction: { selected: { kind: 'not_used' }, state: 'not_used', outcome: 'none', legacy_flag: false, source: 'card_explicit' } } : {}),
        execution: { selected: { kind: 'assigned', provider_id: 'a' }, state: 'assigned_ok', outcome: 'ai', display_name: 'Claude', provider_id: 'a', legacy_flag: false, source: 'card_explicit' },
        review: { selected: { kind: 'assigned', provider_id: 'a' }, state: 'assigned_ok', outcome: 'ai', display_name: 'Claude', provider_id: 'a', legacy_flag: false, source: 'card_explicit' },
      },
    },
  }
}

const tab = (kind: 'run' | 'test', values: Record<string, unknown> = {}) => mountAiTab({ kind, raw: settingsRaw(kind, values) })
const boxes = (w: { get: (selector: string) => { element: Element } }, field: string) => {
  const amount = w.get(`[data-test="inspector-run-settings-${field}-amount"]`).element as HTMLInputElement
  const unit = w.get(`[data-test="inspector-run-settings-${field}-unit"]`).element as HTMLSelectElement
  return [amount.value, unit.value]
}
const sentOf = (written: Array<{ field: string; value: unknown }>) => written.map((body) => [body.field, body.value])

describe('every run card: the AI gear shows its two time settings as [number][unit]', () => {
  it('shows the time limit as [4][hour] and the verify time as [1][minute], in the largest unit that divides them', async () => {
    const { wrapper: w, server } = await tab('run')
    const pop = await openAiGear(w, 'execution')
    expect(aiRowLabels(pop)).toEqual(['재시작', '실행 제한 시간', '검증 최대 횟수', '검증 1회 시간'])
    expect(pop.get('[data-test="inspector-duration-defaults"]').attributes('data-tab')).toBe('run')
    expect(pop.get('[data-test="inspector-count-defaults"]').attributes('data-tab')).toBe('counts')
    expect(boxes(pop, 'time_limit_sec')).toEqual(['4', 'hour'])
    expect(boxes(pop, 'verify_run_sec')).toEqual(['1', 'minute'])
    expect(pop.get('[data-test="inspector-run-settings-time_limit_sec-unit"]').findAll('option').map((option) => option.text())).toEqual(['시간', '분', '초'])
    expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBeUndefined()
    expect(server.writes()).toHaveLength(0)
  })

  it('sends number times unit as seconds; an out-of-range value is moved to the edge and said so', async () => {
    const { wrapper: w, server } = await mountAiTab({ kind: 'run', raw: settingsRaw('run'), realTeleport: true })
    await w.get('[data-gear="execution"]').trigger('click')
    await settle(2)
    const pop = new DOMWrapper(document.body.querySelector<HTMLElement>('[data-test="inspector-ai-advanced"]')!)
    await pop.get('[data-test="inspector-run-settings-time_limit_sec-unit"]').setValue('minute'); await settle(2)
    // [4][minute] = 240 seconds is below 30 minutes: moved to the lowest value and said so
    expect(sentOf(server.written()).at(-1)).toEqual(['time_limit_sec', 1800])
    expect(pop.get('[data-test="inspector-run-settings-time_limit_sec-note"]').text()).toBe('최소값 30분에 맞췄습니다')
    expect(boxes(pop, 'time_limit_sec')).toEqual(['30', 'minute'])
    await typeAiDuration(pop, 'time_limit_sec', '90')
    expect(sentOf(server.written()).at(-1)).toEqual(['time_limit_sec', 5400])
    expect(pop.find('[data-test="inspector-run-settings-time_limit_sec-note"]').exists()).toBe(false)
    expect(boxes(pop, 'time_limit_sec')).toEqual(['90', 'minute'])
    expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBe('true')
    await typeAiDuration(pop, 'verify_run_sec', '45')
    expect(sentOf(server.written()).at(-1)).toEqual(['verify_run_sec', 1800])
    expect(pop.get('[data-test="inspector-run-settings-verify_run_sec-note"]').text()).toBe('최대값 30분에 맞췄습니다')
  })

  it('does not send a number that is not a whole number, and shows the value again', async () => {
    const { wrapper: w, server } = await tab('run')
    await openAiGear(w, 'execution')
    await typeAiDuration(w, 'time_limit_sec', '2.5')
    expect(server.writes()).toHaveLength(0)
    expect(boxes(w, 'time_limit_sec')).toEqual(['4', 'hour'])
  })
})

describe('the test card: one gear beside the test run work AI', () => {
  it('without scenario_pre_approval the AI tab has one Write · Run zone (Work AI · Review AI · Review count) and its Work AI has the gear', async () => {
    const { wrapper: w } = await tab('test')
    expect(w.findAll('[data-test="ai-acc"]').map((zone) => zone.attributes('data-zone'))).toEqual(['brief', 'write_run'])
    expect(w.get('[data-zone="write_run"] .inspector-ai-acc-name').text()).toBe('작성 · 실행')
    expect(w.find('[data-zone="case_write"]').exists()).toBe(false)
    expect(aiRowLabels(w)).toEqual(['작업 AI', '검수 AI', '검수 횟수'])
    expect(w.findAll('[data-test="inspector-ai-gear"]').map((item) => item.attributes('data-gear'))).toEqual(['execution'])
    const pop = await openAiGear(w, 'execution')
    const title = pop.get('.inspector-ai-pop-title')
    expect(title.get('span').text()).toBe('테스트 실행 시간 설정')
    const defaults = title.get('[data-test="inspector-duration-defaults"]')
    expect(defaults.text()).toBe('기본값 바꾸기')
    expect(defaults.attributes('data-tab')).toBe('run')
    expect(title.find('[data-test="inspector-count-defaults"]').exists()).toBe(false)
    // the window's rows do not count to the tab's: the tab's own rows are the same with it open
    expect(aiRowLabels(w).filter((label) => !aiRowLabels(pop).includes(label))).toEqual(['작업 AI', '검수 AI', '검수 횟수'])
  })

  it('with scenario_pre_approval the AI tab keeps case writing and test run; only the test run work AI has the gear', async () => {
    const { wrapper: w } = await tab('test', { scenario_pre_approval: true })
    expect(w.findAll('[data-test="ai-acc"]').map((zone) => zone.attributes('data-zone'))).toEqual(['brief', 'case_write', 'test_run'])
    await w.get('[data-zone="case_write"] [data-test="ai-acc-head"]').trigger('click'); await settle(2)
    expect(aiRowLabels(w)).toEqual(['작업 AI', '검수 AI', '검수 횟수'])
    expect(w.find('[data-test="inspector-ai-gear"]').exists()).toBe(false)
    await w.get('[data-zone="test_run"] [data-test="ai-acc-head"]').trigger('click'); await settle(2)
    expect(aiRowLabels(w)).toEqual(['작업 AI', '검수 AI', '검수 횟수'])
    expect(w.findAll('[data-test="inspector-ai-gear"]').map((item) => item.attributes('data-gear'))).toEqual(['execution'])
  })

  it('case count is the default judge mode, with no runs row and a time box of [2][minute]', async () => {
    const { wrapper: w, server } = await tab('test')
    const pop = await openAiGear(w, 'execution')
    expect(aiRowLabels(pop)).toEqual(['코드 실행시간', 'AI 판정', '직접확인 시간'])
    expect(boxes(pop, 'auto_case_timeout_sec')).toEqual(['2', 'minute'])
    const mode = pop.get('[data-test="inspector-run-settings-ai_judge_mode"]')
    expect(mode.findAll('[data-test="inspector-segment-option"]').map((option) => [option.text(), option.attributes('aria-checked')])).toEqual([['케이스 수', 'true'], ['고정', 'false']])
    expect(boxes(pop, 'ai_judge_run_sec')).toEqual(['2', 'minute'])
    expect(pop.find('[data-test="inspector-run-settings-ai_judge_runs"]').exists()).toBe(false)
    expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBeUndefined()
    expect(server.writes()).toHaveLength(0)
  })

  it('fixed mode shows the runs row, marks the gear, and keeps the count when back to case count', async () => {
    const { wrapper: w, server } = await tab('test')
    await openAiGear(w, 'execution')
    await w.get('[data-test="inspector-run-settings-ai_judge_mode"] [data-value="fixed"]').trigger('click'); await settle(2)
    expect(sentOf(server.written())).toEqual([['ai_judge_mode', 'fixed']])
    const pop = w.get('[data-test="inspector-ai-advanced"]')
    expect(aiRowLabels(pop)).toEqual(['코드 실행시간', 'AI 판정', '직접확인 시간', '횟수'])
    const runs = pop.get('[data-test="inspector-run-settings-ai_judge_runs"]')
    expect(runs.findAll('option').map((option) => option.text())).toEqual(['1회', '2회', '3회', '5회', '10회', '사용자 정의'])
    expect((runs.element as HTMLSelectElement).value).toBe('5')
    expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBe('true')
    await runs.setValue('3'); await settle(2)
    expect(sentOf(server.written()).at(-1)).toEqual(['ai_judge_runs', 3])
    await w.get('[data-test="inspector-run-settings-ai_judge_mode"] [data-value="case_count"]').trigger('click'); await settle(2)
    expect(sentOf(server.written()).at(-1)).toEqual(['ai_judge_mode', 'case_count'])
    expect(w.find('[data-test="inspector-run-settings-ai_judge_runs"]').exists()).toBe(false)
    expect(server.raw.fields.ai_judge_runs!.value).toBe(3)
    expect(sentOf(server.written()).map(([field]) => field)).not.toContain('ai_judge_runs_reset')
  })

  it('sends a time setting in seconds (5 minutes → 300) and marks the gear', async () => {
    const { wrapper: w, server } = await tab('test')
    await openAiGear(w, 'execution')
    await typeAiDuration(w, 'ai_judge_run_sec', '5')
    expect(sentOf(server.written())).toEqual([['ai_judge_run_sec', 300]])
    expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBe('true')
    await w.get('[data-test="inspector-run-settings-ai_judge_run_sec-unit"]').setValue('second'); await settle(2)
    expect(sentOf(server.written()).at(-1)).toEqual(['ai_judge_run_sec', 60])
  })

  it('the code run time is its own [number][unit] row: saved in seconds, and its reset takes the default back', async () => {
    const { wrapper: w, server } = await tab('test')
    await openAiGear(w, 'execution')
    await typeAiDuration(w, 'auto_case_timeout_sec', '3')
    expect(sentOf(server.written())).toEqual([['auto_case_timeout_sec', 180]])
    expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBe('true')
    const stored = await tab('test', { auto_case_timeout_sec: 600 })
    const pop = await openAiGear(stored.wrapper, 'execution')
    expect(boxes(pop, 'auto_case_timeout_sec')).toEqual(['10', 'minute'])
    await pop.get('[data-test="inspector-control-row"][data-label="코드 실행시간"] [data-test="inspector-duration-reset"]').trigger('click'); await settle(2)
    expect(sentOf(stored.server.written())).toEqual([['auto_case_timeout_sec', null]])
  })

  it('a stored fixed mode opens with the runs row; a stored 150 seconds shows [150][second]', async () => {
    const { wrapper: w, server } = await tab('test', { ai_judge_mode: 'fixed', ai_judge_runs: 7, ai_judge_run_sec: 150 })
    const pop = await openAiGear(w, 'execution')
    expect(aiRowLabels(pop)).toEqual(['코드 실행시간', 'AI 판정', '직접확인 시간', '횟수'])
    expect((pop.get('[data-test="inspector-run-settings-ai_judge_runs"]').element as HTMLSelectElement).value).toBe('7')
    expect(boxes(pop, 'ai_judge_run_sec')).toEqual(['150', 'second'])
    expect(server.writes()).toHaveLength(0)
  })

  it('uses the contract default 5 for the runs when the server sends no default, and marks nothing', async () => {
    const raw = settingsRaw('test', { ai_judge_mode: 'fixed' })
    raw.fields.ai_judge_mode!.default = 'fixed'
    delete raw.fields.ai_judge_runs!.default
    const { wrapper: w, server } = await mountAiTab({ kind: 'test', raw })
    const pop = await openAiGear(w, 'execution')
    expect(aiRowLabels(pop)).toEqual(['코드 실행시간', 'AI 판정', '직접확인 시간', '횟수'])
    expect(pop.get('[data-test="inspector-run-settings-ai_judge_runs"]').attributes('data-modified')).toBeUndefined()
    expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBeUndefined()
    expect((pop.get('[data-test="inspector-run-settings-ai_judge_runs"]').element as HTMLSelectElement).value).toBe('5')
    // A count chosen on this card is marked after the save.
    await pop.get('[data-test="inspector-run-settings-ai_judge_runs"]').setValue('3'); await settle(2)
    expect(w.get('[data-test="inspector-run-settings-ai_judge_runs"]').attributes('data-modified')).toBe('true')
    expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBe('true')
    expect(server.writes()).toHaveLength(1)
  })

  it('Esc in the time box of the open gear window puts the number back and keeps the window; Esc again closes it', async () => {
    const { wrapper: w, server } = await tab('test')
    await openAiGear(w, 'execution')
    const box = w.get('[data-test="inspector-run-settings-ai_judge_run_sec-amount"]').element as HTMLInputElement
    box.focus()
    box.value = '9'; box.dispatchEvent(new Event('input', { bubbles: true }))
    // a real key press: it bubbles from the box up to the document, where the window's Esc handler listens
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); await settle(2)
    expect(w.find('[data-test="inspector-ai-advanced"]').exists()).toBe(true)
    expect(box.value).toBe('2')
    expect(server.writes()).toHaveLength(0)
    // nothing typed now: Esc goes on to the document and closes the window
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); await settle(2)
    expect(w.find('[data-test="inspector-ai-advanced"]').exists()).toBe(false)
    expect(server.writes()).toHaveLength(0)
  })

  it('Esc in the unit box after Tab from a typed number puts the number back; Esc again closes the window', async () => {
    const { wrapper: w, server } = await tab('test')
    await openAiGear(w, 'execution')
    const box = w.get('[data-test="inspector-run-settings-ai_judge_run_sec-amount"]').element as HTMLInputElement
    const unit = w.get('[data-test="inspector-run-settings-ai_judge_run_sec-unit"]').element as HTMLSelectElement
    box.focus(); box.value = '9'; box.dispatchEvent(new Event('input', { bubbles: true }))
    // Tab: the browser moves the focus to the unit box; nothing is taken
    unit.focus(); await settle(2)
    expect(document.activeElement).toBe(unit)
    expect(box.value).toBe('9')
    expect(server.writes()).toHaveLength(0)
    // a real Esc on the unit box bubbles up to the document, where the window's Esc handler listens
    unit.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); await settle(2)
    expect(w.find('[data-test="inspector-ai-advanced"]').exists()).toBe(true)
    expect(box.value).toBe('2')
    expect(unit.value).toBe('minute')
    expect(server.writes()).toHaveLength(0)
    unit.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); await settle(2)
    expect(w.find('[data-test="inspector-ai-advanced"]').exists()).toBe(false)
    expect(server.writes()).toHaveLength(0)
  })

  it('the gear window is drawn under body, outside the Inspector; a press in it keeps it open, a press outside closes it', async () => {
    const server = prepareAiTab(settingsRaw('test'))
    const { wrapper: w } = await mountApp(SettingsTab, { props: { target: cardTarget('TS'), panel: 'ai' }, stubs: { teleport: false } })
    await settle(2)
    await w.get('[data-gear="execution"]').trigger('click'); await settle(2)
    const pop = document.body.querySelector<HTMLElement>('[data-test="inspector-ai-advanced"][data-for="execution"]')
    expect(pop).not.toBeNull()
    expect(w.element.contains(pop)).toBe(false)
    expect(pop!.parentElement).toBe(document.body)
    const unit = pop!.querySelector<HTMLElement>('[data-test="inspector-run-settings-ai_judge_run_sec-unit"]')!
    unit.dispatchEvent(new Event('pointerdown', { bubbles: true, cancelable: true })); await settle(2)
    pop!.dispatchEvent(new Event('pointerdown', { bubbles: true, cancelable: true })); await settle(2)
    expect(document.body.querySelector('[data-test="inspector-ai-advanced"]')).not.toBeNull()
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true, cancelable: true })); await settle(2)
    expect(document.body.querySelector('[data-test="inspector-ai-advanced"]')).toBeNull()
    expect(server.writes()).toHaveLength(0)
  })

  it('a click outside the open gear window takes the typed number before closing it: once, as 300 seconds', async () => {
    const { wrapper: w, server } = await tab('test')
    const outside = document.createElement('button'); outside.textContent = 'outside'; document.body.appendChild(outside)
    try {
      await openAiGear(w, 'execution')
      const box = w.get('[data-test="inspector-run-settings-ai_judge_run_sec-amount"]').element as HTMLInputElement
      box.focus(); box.value = '5'; box.dispatchEvent(new Event('input', { bubbles: true }))
      // the click's pointerdown reaches the document's capture handler first, which closes the window (no focus moved yet)
      outside.dispatchEvent(new Event('pointerdown', { bubbles: true, cancelable: true })); await settle(2)
      expect(w.find('[data-test="inspector-ai-advanced"]').exists()).toBe(false)
      expect(sentOf(server.written())).toEqual([['ai_judge_run_sec', 300]])
      // then the browser moves the focus and clicks: nothing more is sent
      outside.focus(); outside.dispatchEvent(new MouseEvent('click', { bubbles: true })); await settle(2)
      expect(sentOf(server.written())).toEqual([['ai_judge_run_sec', 300]])
      expect(server.raw.fields.ai_judge_run_sec!.value).toBe(300)
      expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBe('true')
    } finally { outside.remove() }
  })

  it('a number typed then the unit box and a press outside: taken once in the shown unit; closing by the gear takes it too', async () => {
    const { wrapper: w, server } = await tab('test')
    await openAiGear(w, 'execution')
    let box = w.get('[data-test="inspector-run-settings-ai_judge_run_sec-amount"]').element as HTMLInputElement
    box.focus(); box.value = '3'; box.dispatchEvent(new Event('input', { bubbles: true }))
    ;(w.get('[data-test="inspector-run-settings-ai_judge_run_sec-unit"]').element as HTMLSelectElement).focus()
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true, cancelable: true })); await settle(2)
    expect(w.find('[data-test="inspector-ai-advanced"]').exists()).toBe(false)
    expect(sentOf(server.written())).toEqual([['ai_judge_run_sec', 180]])
    // reopen, type, close with the gear itself (the window's own toggle)
    await openAiGear(w, 'execution')
    box = w.get('[data-test="inspector-run-settings-ai_judge_run_sec-amount"]').element as HTMLInputElement
    box.focus(); box.value = '4'; box.dispatchEvent(new Event('input', { bubbles: true }))
    const gearButton = w.get('[data-gear="execution"]').element as HTMLElement
    gearButton.dispatchEvent(new Event('pointerdown', { bubbles: true, cancelable: true }))
    gearButton.dispatchEvent(new MouseEvent('click', { bubbles: true })); await settle(2)
    expect(w.find('[data-test="inspector-ai-advanced"]').exists()).toBe(false)
    expect(sentOf(server.written())).toEqual([['ai_judge_run_sec', 180], ['ai_judge_run_sec', 240]])
  })

  it('draws no gear when the server has no time settings for the card yet', async () => {
    const raw = settingsRaw('test')
    for (const name of Object.keys(TEST_TIME)) delete raw.fields[name]
    const { wrapper: w } = await mountAiTab({ kind: 'test', raw })
    expect(w.find('[data-test="inspector-ai-gear"]').exists()).toBe(false)
  })
})
