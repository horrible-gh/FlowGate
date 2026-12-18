import { DOMWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import SettingsTab from '@/features/designer/inspector/features/settings/SettingsTab.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { target as cardTarget } from '@testkit/seed/features/ai/roleReplies'
import {
  aiRowLabels, aiTabField, mountAiTab, openAiGear, prepareAiTab, settingsRaw, TEST_TIME, typeAiDuration,
} from '@testkit/seed/features/designer/inspector/features/settings/aiTabServer'
import { settle } from '@testkit/time/settle'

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
    expect(aiRowLabels(pop)).toEqual(['재시작', '전체 시간', '셀프체크 횟수', '셀프체크 1회'])
    const defaults = pop.get('[data-test="inspector-duration-defaults"]')
    expect(defaults.attributes('data-tab')).toBe('work')
    expect(defaults.text()).toBe('기본값 바꾸기')
    expect(pop.find('[data-test="inspector-count-defaults"]').exists()).toBe(false)
    expect(boxes(pop, 'time_limit_sec')).toEqual(['4', 'hour'])
    expect(boxes(pop, 'verify_run_sec')).toEqual(['1', 'minute'])
    expect(pop.get('[data-test="inspector-run-settings-time_limit_sec-unit"]').findAll('option').map((option) => option.text())).toEqual(['시간', '분', '초'])
    expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBeUndefined()
    expect(server.writes()).toHaveLength(0)
  })

  it('saves a self-check preset once and marks the execution gear after the save', async () => {
    const { wrapper: w, server } = await tab('run')
    const pop = await openAiGear(w, 'execution')
    const runs = pop.get('[data-test="inspector-run-settings-verify_max_runs"]')
    expect(runs.findAll('option').map((option) => option.text())).toEqual(['1회', '2회', '3회', '5회', '10회', '사용자 정의'])
    expect((runs.element as HTMLSelectElement).value).toBe('10')
    expect(runs.attributes('data-modified')).toBeUndefined()
    await runs.setValue('3')
    await settle(2)
    expect(sentOf(server.written())).toEqual([['verify_max_runs', 3]])
    expect(w.get('[data-test="inspector-run-settings-verify_max_runs"]').attributes('data-modified')).toBe('true')
    expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBe('true')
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

/** a test card's settings as the server sends them: a work card's, without the maximum verification count and the review criteria. */
function testRaw(values: Record<string, unknown> = {}) {
  const raw = settingsRaw('run', values)
  raw.card_kind = 'test'
  for (const name of ['verify_max_runs', 'review_basis', 'after_review_exhausted']) delete raw.fields[name]
  return raw
}
const testTab = (values: Record<string, unknown> = {}) => mountAiTab({ kind: 'test', raw: testRaw(values) })

describe('the test card: the work card gears, without the maximum verification count', () => {
  it('has the work card rows, and its execution gear holds restart, the time limit and the verify time', async () => {
    const { wrapper: w, server } = await testTab()
    expect(w.find('[data-test="ai-acc"]').exists()).toBe(false)
    expect(aiRowLabels(w)).toEqual(['지시 AI', '실행 AI', '검수 AI', '결과 검수'])
    expect(w.findAll('[data-test="inspector-ai-gear"]').map((item) => item.attributes('data-gear'))).toEqual(['instruction', 'execution'])
    const pop = await openAiGear(w, 'execution')
    const title = pop.get('.inspector-ai-pop-title')
    expect(title.get('span').text()).toBe('실행 AI · 고급')
    const defaults = title.get('[data-test="inspector-duration-defaults"]')
    expect(defaults.text()).toBe('기본값 바꾸기')
    expect(defaults.attributes('data-tab')).toBe('test')
    expect(title.find('[data-test="inspector-count-defaults"]').exists()).toBe(false)
    expect(aiRowLabels(pop)).toEqual(['재시작', '전체 시간', '셀프체크 1회'])
    expect(pop.find('[data-test="inspector-run-settings-verify_max_runs"]').exists()).toBe(false)
    expect(boxes(pop, 'time_limit_sec')).toEqual(['4', 'hour'])
    expect(boxes(pop, 'verify_run_sec')).toEqual(['1', 'minute'])
    expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBeUndefined()
    expect(server.writes()).toHaveLength(0)
  })

  it('shows none of the old test-only time fields', async () => {
    const raw = testRaw()
    for (const [name, value] of Object.entries(TEST_TIME)) raw.fields[name] = aiTabField(name, value, value, null, true)
    raw.fields.ai_judge_mode = aiTabField('ai_judge_mode', 'fixed', 'case_count', ['case_count', 'fixed'], true)
    raw.fields.ai_judge_runs = aiTabField('ai_judge_runs', 7, 5, [1, 2, 3, 5, 10], true)
    const { wrapper: w, server } = await mountAiTab({ kind: 'test', raw })
    const pop = await openAiGear(w, 'execution')
    expect(aiRowLabels(pop)).toEqual(['재시작', '전체 시간', '셀프체크 1회'])
    for (const field of ['auto_case_timeout_sec', 'ai_judge_run_sec', 'ai_judge_mode', 'ai_judge_runs']) expect(pop.find(`[data-field="${field}"]`).exists(), field).toBe(false)
    expect(server.writes()).toHaveLength(0)
  })

  it('sends a time setting in seconds (5 minutes → 300) and marks the gear', async () => {
    const { wrapper: w, server } = await testTab()
    await openAiGear(w, 'execution')
    await typeAiDuration(w, 'verify_run_sec', '5')
    expect(sentOf(server.written())).toEqual([['verify_run_sec', 300]])
    expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBe('true')
    await w.get('[data-test="inspector-run-settings-verify_run_sec-unit"]').setValue('second'); await settle(2)
    expect(sentOf(server.written()).at(-1)).toEqual(['verify_run_sec', 60])
  })

  it('the card own time limit has a reset that takes the default back', async () => {
    const { wrapper: w, server } = await testTab({ time_limit_sec: 5400 })
    const pop = await openAiGear(w, 'execution')
    expect(boxes(pop, 'time_limit_sec')).toEqual(['90', 'minute'])
    expect(w.get('[data-gear="execution"]').attributes('data-modified')).toBe('true')
    await pop.get('[data-test="inspector-control-row"][data-label="전체 시간"] [data-test="inspector-duration-reset"]').trigger('click'); await settle(2)
    expect(sentOf(server.written())).toEqual([['time_limit_sec', null]])
  })

  it('Esc in the time box of the open gear window puts the number back and keeps the window; Esc again closes it', async () => {
    const { wrapper: w, server } = await testTab()
    await openAiGear(w, 'execution')
    const box = w.get('[data-test="inspector-run-settings-verify_run_sec-amount"]').element as HTMLInputElement
    box.focus()
    box.value = '9'; box.dispatchEvent(new Event('input', { bubbles: true }))
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); await settle(2)
    expect(w.find('[data-test="inspector-ai-advanced"]').exists()).toBe(true)
    expect(box.value).toBe('1')
    expect(server.writes()).toHaveLength(0)
    box.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true })); await settle(2)
    expect(w.find('[data-test="inspector-ai-advanced"]').exists()).toBe(false)
    expect(server.writes()).toHaveLength(0)
  })

  it('the gear window is drawn under body, outside the Inspector; a press in it keeps it open, a press outside closes it', async () => {
    const server = prepareAiTab(testRaw())
    const { wrapper: w } = await mountApp(SettingsTab, { props: { target: cardTarget('TS'), panel: 'ai' }, stubs: { teleport: false } })
    await settle(2)
    await w.get('[data-gear="execution"]').trigger('click'); await settle(2)
    const pop = document.body.querySelector<HTMLElement>('[data-test="inspector-ai-advanced"][data-for="execution"]')
    expect(pop).not.toBeNull()
    expect(w.element.contains(pop)).toBe(false)
    expect(pop!.parentElement).toBe(document.body)
    const unit = pop!.querySelector<HTMLElement>('[data-test="inspector-run-settings-verify_run_sec-unit"]')!
    unit.dispatchEvent(new Event('pointerdown', { bubbles: true, cancelable: true })); await settle(2)
    pop!.dispatchEvent(new Event('pointerdown', { bubbles: true, cancelable: true })); await settle(2)
    expect(document.body.querySelector('[data-test="inspector-ai-advanced"]')).not.toBeNull()
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true, cancelable: true })); await settle(2)
    expect(document.body.querySelector('[data-test="inspector-ai-advanced"]')).toBeNull()
    expect(server.writes()).toHaveLength(0)
  })

  it('a click outside the open gear window takes the typed number before closing it: once, as 300 seconds', async () => {
    const { wrapper: w, server } = await testTab()
    const outside = document.createElement('button'); outside.textContent = 'outside'; document.body.appendChild(outside)
    try {
      await openAiGear(w, 'execution')
      const box = w.get('[data-test="inspector-run-settings-verify_run_sec-amount"]').element as HTMLInputElement
      box.focus(); box.value = '5'; box.dispatchEvent(new Event('input', { bubbles: true }))
      outside.dispatchEvent(new Event('pointerdown', { bubbles: true, cancelable: true })); await settle(2)
      expect(w.find('[data-test="inspector-ai-advanced"]').exists()).toBe(false)
      expect(sentOf(server.written())).toEqual([['verify_run_sec', 300]])
      outside.focus(); outside.dispatchEvent(new MouseEvent('click', { bubbles: true })); await settle(2)
      expect(sentOf(server.written())).toEqual([['verify_run_sec', 300]])
      expect(server.raw.fields.verify_run_sec!.value).toBe(300)
    } finally { outside.remove() }
  })

  it('draws no execution gear when the server has none of its settings for the card', async () => {
    const raw = testRaw()
    for (const name of ['restart', 'time_limit_sec', 'verify_run_sec']) delete raw.fields[name]
    const { wrapper: w } = await mountAiTab({ kind: 'test', raw })
    expect(w.find('[data-gear="execution"]').exists()).toBe(false)
  })
})
