import { describe, expect, it } from 'vitest'
import { aiRowLabels, aiTabRaw, mountAiTab, openAiGear, typeAiDuration } from '@testkit/seed/features/designer/inspector/features/settings/aiTabServer'
import { settle } from '@testkit/time/settle'

const EXHAUSTED = '[data-test="inspector-run-settings-after_review_exhausted"]'
const ADVANCED = '[data-test="inspector-ai-advanced"]'

describe('SettingsTab AI gear settings', () => {
  it('opens the exhaustion setting from the review gear and writes only the chosen policy', async () => {
    const { wrapper, server } = await mountAiTab()
    expect(wrapper.find('[data-test="inspector-run-settings-advanced"]').exists()).toBe(false)
    await openAiGear(wrapper, 'review')
    const select = wrapper.get(EXHAUSTED)
    // The review is not used but the instruction review is, so the policy still applies.
    expect(select.attributes('disabled')).toBeUndefined()
    expect(select.findAll('option').map((option) => option.text())).toEqual(['승인 후 진행', '미통과로 중단'])
    await select.setValue('stop')
    await settle(2)
    expect(server.written()).toHaveLength(1)
    expect(server.written()[0]).toMatchObject({ field: 'after_review_exhausted', value: 'stop' })
    // What the choice does is the label's tooltip, not a line in the window.
    expect(wrapper.find('[data-test="exhaustion-hint"]').exists()).toBe(false)
    expect(wrapper.get(ADVANCED).findAll('p')).toHaveLength(0)
    expect(wrapper.get(`${ADVANCED} [data-label="검수 횟수 소진 시"] .inspector-control-label`).attributes('title')).toContain('멈춥니다')
  })

  it('turns the exhaustion setting off when both reviews are off', async () => {
    const raw = aiTabRaw()
    raw.fields.instruction_review_count!.value = 0
    const { wrapper } = await mountAiTab({ raw })
    await openAiGear(wrapper, 'review')
    expect(wrapper.get(EXHAUSTED).attributes('disabled')).toBeDefined()
  })

  it('opens only that AI advanced settings, one window at a time, and closes it on a second click, a press outside or Esc', async () => {
    const { wrapper, server } = await mountAiTab()
    expect(aiRowLabels(await openAiGear(wrapper, 'instruction'))).toEqual(['지시서 검수 AI', '지시서 검수 횟수'])
    expect(wrapper.get('[data-gear="instruction"]').attributes('aria-expanded')).toBe('true')
    expect(aiRowLabels(await openAiGear(wrapper, 'execution'))).toEqual(['재시작', '실행 제한 시간'])
    expect(wrapper.findAll(ADVANCED)).toHaveLength(1)
    expect(wrapper.get('[data-role="execution"]').classes()).toContain('is-gear-open')
    expect(aiRowLabels(await openAiGear(wrapper, 'review'))).toEqual(['검수 기준', '검수 횟수 소진 시'])
    await wrapper.get('[data-gear="review"]').trigger('click')
    await settle(2)
    expect(wrapper.find(ADVANCED).exists()).toBe(false)

    const pop = await openAiGear(wrapper, 'execution')
    pop.element.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await settle(2)
    expect(wrapper.find(ADVANCED).exists()).toBe(true)
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }))
    await settle(2)
    expect(wrapper.find(ADVANCED).exists()).toBe(false)

    await openAiGear(wrapper, 'execution')
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await settle(2)
    expect(wrapper.find(ADVANCED).exists()).toBe(false)
    expect(server.writes()).toHaveLength(0)
  })

  it('marks changed instruction options and card overrides but leaves copied times and counts unmarked', async () => {
    const raw = aiTabRaw()
    for (const name of ['restart', 'time_limit_sec', 'review_basis', 'after_review_exhausted']) raw.fields[name]!.default = raw.fields[name]!.value
    raw.fields.restart!.source = 'default'
    raw.fields.time_limit_sec!.source = 'default'
    raw.fields.instruction_review_ai!.default = 'gone'
    raw.fields.instruction_review_count!.default = 1
    const { wrapper, server } = await mountAiTab({ raw })
    expect(wrapper.get('[data-gear="execution"]').attributes('data-modified')).toBeUndefined()
    expect(wrapper.get('[data-gear="review"]').attributes('data-modified')).toBeUndefined()
    const instruction = wrapper.get('[data-gear="instruction"]')
    expect(instruction.attributes('data-modified')).toBe('true')
    expect(instruction.classes()).toContain('is-modified')
    expect(instruction.attributes('title')).toContain('기본값에서 바꾼 값이 있습니다')
    const pop = await openAiGear(wrapper, 'instruction')
    expect(pop.get('[data-field="instruction_review_count"]').attributes('data-modified')).toBe('true')
    expect(pop.get('[data-field="instruction_review_ai"]').attributes('data-modified')).toBeUndefined()
    await openAiGear(wrapper, 'execution')
    // One hour typed as 2 in the hour box is 7200 seconds.
    await typeAiDuration(wrapper, 'time_limit_sec', '2')
    expect(server.written().at(-1)).toMatchObject({ field: 'time_limit_sec', value: 7200 })
    expect(wrapper.get('[data-gear="execution"]').attributes('data-modified')).toBe('true')
    expect(wrapper.get('[data-test="inspector-run-settings-time_limit_sec"]').classes()).toContain('is-modified')
  })

  it('opens a card with every gear window closed', async () => {
    const { wrapper, target } = await mountAiTab()
    await openAiGear(wrapper, 'review')
    expect(wrapper.find(ADVANCED).exists()).toBe(true)
    await wrapper.setProps({ target: { ...target, nodeId: 'gn_2' } })
    await settle(2)
    expect(wrapper.find(ADVANCED).exists()).toBe(false)
  })

  it('keeps the window open after a value is picked in it, also when the same card comes back as a new target, and closes it on another panel', async () => {
    const { wrapper, server, target } = await mountAiTab()
    await openAiGear(wrapper, 'execution')
    await typeAiDuration(wrapper, 'time_limit_sec', '2')
    expect(server.written().at(-1)).toMatchObject({ field: 'time_limit_sec', value: 7200 })
    await wrapper.setProps({ target: { ...target } })
    await settle(2)
    expect(wrapper.find(`${ADVANCED}[data-for="execution"]`).exists()).toBe(true)
    await wrapper.setProps({ panel: 'settings' })
    await settle(2)
    await wrapper.setProps({ panel: 'ai' })
    await settle(2)
    expect(wrapper.find(ADVANCED).exists()).toBe(false)
  })
})
