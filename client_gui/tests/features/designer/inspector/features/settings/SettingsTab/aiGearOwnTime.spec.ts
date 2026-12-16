import type { DOMWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { aiTabOwnTimeRaw, mountAiTab, openAiGear } from '@testkit/seed/features/designer/inspector/features/settings/aiTabServer'
import { settle } from '@testkit/time/settle'

const row = (pop: DOMWrapper<Element>, label: string) => pop.get(`[data-test="inspector-control-row"][data-label="${label}"]`)

/** The class that starts the class list of each control in a row's control area. */
const valueParts = (item: DOMWrapper<Element>) =>
  Array.from(item.get('.inspector-control-value').element.children).map((element) => (element as HTMLElement).classList[0])

describe('SettingsTab gear own time value', () => {
  it('marks a time the card keeps for itself with a dot after the name and a reset beside the boxes, and draws neither for a default', async () => {
    const { wrapper } = await mountAiTab({ raw: aiTabOwnTimeRaw({ verify_run_sec: 900 }) })
    const pop = await openAiGear(wrapper, 'execution')
    const own = row(pop, '검증 1회 시간')
    const dot = own.get('.inspector-control-label [data-test="inspector-duration-own"]')
    expect(dot.text()).toBe('')
    expect(dot.attributes('title')).toBe('이 카드만')
    expect(dot.attributes('aria-label')).toBe('이 카드만')
    expect(dot.attributes('role')).toBe('img')
    expect(own.get('.inspector-control-label').text()).toBe('검증 1회 시간')
    expect(own.find('.inspector-control-value [data-test="inspector-duration-own"]').exists()).toBe(false)
    expect(own.get('.inspector-control-value').text()).not.toContain('이 카드만')
    expect(valueParts(own)).toEqual(['inspector-duration', 'inspector-duration-reset'])
    // A row the card takes the default for draws neither.
    const shared = row(pop, '실행 제한 시간')
    expect(shared.find('[data-test="inspector-duration-own"]').exists()).toBe(false)
    expect(valueParts(shared)).toEqual(['inspector-duration'])
  })

  it('uses the source even when an override equals the default and a copied time differs from it', async () => {
    const raw = aiTabOwnTimeRaw({ verify_run_sec: 300 })
    raw.fields.time_limit_sec!.default = 7200
    const { wrapper, server } = await mountAiTab({ raw })
    const pop = await openAiGear(wrapper, 'execution')
    expect(row(pop, '검증 1회 시간').get('[data-test="inspector-duration-own"]').attributes('data-field')).toBe('verify_run_sec')
    const copied = row(pop, '실행 제한 시간')
    expect(copied.get('[data-test="inspector-run-settings-time_limit_sec"]').attributes('data-value')).toBe('14400')
    expect(copied.find('[data-test="inspector-duration-own"]').exists()).toBe(false)
    expect(copied.find('[data-test="inspector-duration-reset"]').exists()).toBe(false)
    expect(server.writes()).toHaveLength(0)
  })

  it('clears the card value with the reset: the dot and the reset go and the default shows again', async () => {
    const { wrapper, server } = await mountAiTab({ raw: aiTabOwnTimeRaw({ verify_run_sec: 900 }) })
    const pop = await openAiGear(wrapper, 'execution')
    await row(pop, '검증 1회 시간').get('[data-test="inspector-duration-reset"]').trigger('click')
    await settle(2)
    expect(server.written().map((body) => [body.field, body.value])).toEqual([['verify_run_sec', null]])
    const after = row(wrapper.get('[data-test="inspector-ai-advanced"]'), '검증 1회 시간')
    expect(server.raw.fields.verify_run_sec).toMatchObject({ value: 300, stored: true, source: 'default' })
    expect(after.get('[data-test="inspector-run-settings-verify_run_sec"]').attributes('data-value')).toBe('300')
    expect(after.find('[data-test="inspector-duration-own"]').exists()).toBe(false)
    expect(valueParts(after)).toEqual(['inspector-duration'])
  })
})
