import { describe, expect, it } from 'vitest'
import { toSettingsNode } from '@/features/document/api/settings'
import { settle } from '@testkit/time/settle'
import { aiRowLabels, aiTabRaw, mountAiTab, openAiGear } from '@testkit/seed/features/designer/inspector/features/settings/aiTabServer'

const REVIEW_COUNT = '[data-test="inspector-run-settings-review_count"]'
const roleOf = (row: { attributes: (name: string) => string | undefined }) => row.attributes('data-role')
const selectOf = (scope: { get: (selector: string) => { element: Element } }, selector: string) => scope.get(selector).element as HTMLSelectElement

describe('SettingsTab AI rows', () => {
  it('draws the three role rows and the review count with the stored AIs, and no notice, warning or history', async () => {
    const { wrapper, server } = await mountAiTab()
    expect(wrapper.findAll('[data-role]').map(roleOf)).toEqual(['instruction', 'execution', 'review'])
    expect(aiRowLabels(wrapper)).toEqual(['지시 AI', '실행 AI', '검수 AI', '검수 횟수'])
    const unset = wrapper.get('[data-role="instruction"] select')
    expect(selectOf(wrapper, '[data-role="instruction"] select').value).toBe('')
    expect(unset.get('option[value=""]').text()).toBe('미설정')
    expect(wrapper.get('[data-role="execution"] select').findAll('option').map((option) => option.text())).toContain('사용하지 않음')
    expect(wrapper.text()).not.toContain('이전 설정')
    expect(wrapper.find('[data-test="ai-legacy"]').exists()).toBe(false)
    expect(wrapper.find('[role="img"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="ai-invocations"]').exists()).toBe(false)
    expect(selectOf(wrapper, '[data-role="execution"] select').value).toBe('assigned:gone')
    expect(wrapper.get('[data-role="execution"]').text()).toContain('Gone AI')
    expect(server.writes()).toHaveLength(0)
  })

  it('shows the saved review count and basis disabled while the review is not used, with one gear per role row and none on the count', async () => {
    const { wrapper, server } = await mountAiTab()
    const count = wrapper.get(REVIEW_COUNT)
    expect(count.attributes('disabled')).toBeDefined()
    expect(selectOf(wrapper, REVIEW_COUNT).value).toBe('0')
    expect(count.findAll('option').map((option) => option.text())).toEqual(['안 함', '1회', '2회', '3회'])
    expect(wrapper.find('[data-test="inspector-ai-advanced"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="inspector-ai-gear"]').map((gear) => gear.attributes('data-gear'))).toEqual(['instruction', 'execution', 'review'])
    expect(wrapper.find('[data-test="ai-review-count"] [data-test="inspector-run-settings-review_count"]').exists()).toBe(true)
    expect(wrapper.find('[data-test="ai-review-count"] [data-test="inspector-ai-gear"]').exists()).toBe(false)
    const review = await openAiGear(wrapper, 'review')
    expect(review.text()).toContain('검수 AI · 고급')
    const basis = review.get('[data-test="inspector-run-settings-review_basis"]')
    expect(basis.attributes('disabled')).toBeDefined()
    expect(selectOf(review, '[data-test="inspector-run-settings-review_basis"]').value).toBe('last')
    const instruction = await openAiGear(wrapper, 'instruction')
    expect(instruction.get('[data-field="instruction_review_ai"] option[value=""]').text()).toBe('카드 검수 역할 값')
    expect(selectOf(instruction, '[data-field="instruction_review_ai"]').value).toBe('gone')
    expect(wrapper.find('[data-test="settings-instruction"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="inspector-run-settings-run_ai"]').exists()).toBe(false)
    expect(server.writes()).toHaveLength(0)
  })

  it('offers the review counts up to the server maximum and never the until-it-passes value', async () => {
    const raw = aiTabRaw()
    for (const name of ['review_count', 'instruction_review_count']) raw.fields[name]!.choices = [-1, 0, 1, 2, 3, 4, 5]
    raw.fields.review_count!.value = 5
    const { wrapper, server } = await mountAiTab({ raw })
    const count = wrapper.get(REVIEW_COUNT)
    expect(count.findAll('option').map((option) => option.text())).toEqual(['안 함', '1회', '2회', '3회', '4회', '5회'])
    expect(selectOf(wrapper, REVIEW_COUNT).value).toBe('5')
    await openAiGear(wrapper, 'instruction')
    expect(wrapper.get('[data-field="instruction_review_count"]').findAll('option').map((option) => option.text())).toEqual(['안 함', '1회', '2회', '3회', '4회', '5회'])
    expect(server.writes()).toHaveLength(0)
  })

  it('keeps a stored until-it-passes count shown so that opening the card changes nothing', async () => {
    const raw = aiTabRaw()
    raw.fields.instruction_review_count!.value = -1
    const { wrapper, server } = await mountAiTab({ raw })
    await openAiGear(wrapper, 'instruction')
    const select = wrapper.get('[data-field="instruction_review_count"]')
    expect(select.findAll('option')).toHaveLength(5)
    expect(selectOf(wrapper, '[data-field="instruction_review_count"]').value).toBe('-1')
    expect(wrapper.get(REVIEW_COUNT).findAll('option')).toHaveLength(4)
    expect(server.writes()).toHaveLength(0)
  })

  it('locks the roles and the gear settings of a running card but keeps them shown, and leaves a waiting card editable', async () => {
    const raw = aiTabRaw()
    raw.locked = true
    const running = await mountAiTab({ raw })
    expect(running.wrapper.findAll('[data-role] select').length).toBeGreaterThan(0)
    expect(running.wrapper.findAll('[data-role] select').every((select) => select.attributes('disabled') !== undefined)).toBe(true)
    expect(running.wrapper.get('[data-gear="review"]').attributes('disabled')).toBeUndefined()
    await openAiGear(running.wrapper, 'review')
    expect(running.wrapper.get('[data-test="inspector-run-settings-after_review_exhausted"]').attributes('disabled')).toBeDefined()
    running.wrapper.unmount()

    const waiting = await mountAiTab()
    expect(waiting.wrapper.get('[data-role="execution"] select').attributes('disabled')).toBeUndefined()
    await openAiGear(waiting.wrapper, 'review')
    expect(waiting.wrapper.get('[data-test="inspector-run-settings-after_review_exhausted"]').attributes('disabled')).toBeUndefined()
  })

  it('without scenario_pre_approval draws a test card as Write instruction and one Write · Run zone that holds the run role rows', async () => {
    const { wrapper } = await mountAiTab({ kind: 'test' })
    const zone = (name: string) => wrapper.get(`[data-test="ai-acc"][data-zone="${name}"]`)
    expect(wrapper.findAll('[data-test="ai-acc"]').map((item) => item.attributes('data-zone'))).toEqual(['brief', 'write_run'])
    expect(zone('write_run').get('.inspector-ai-acc-name').text()).toBe('작성 · 실행')
    expect(wrapper.find('[data-zone="case_write"]').exists()).toBe(false)
    await zone('write_run').get('[data-test="ai-acc-head"]').trigger('click')
    await settle(2)
    expect(wrapper.findAll('[data-role]').map(roleOf)).toEqual(['execution', 'review'])
    expect(wrapper.find(REVIEW_COUNT).exists()).toBe(true)
  })

  it('with scenario_pre_approval draws a test card as three zones that open one at a time, with the gears only where the server gives settings for them', async () => {
    const raw = aiTabRaw('test')
    raw.fields.scenario_pre_approval = { value: true, stored: true, default: false, choices: null }
    const { wrapper } = await mountAiTab({ kind: 'test', raw })
    const zone = (name: string) => wrapper.get(`[data-test="ai-acc"][data-zone="${name}"]`)
    const open = async (name: string) => {
      await zone(name).get('[data-test="ai-acc-head"]').trigger('click')
      await settle(2)
    }
    expect(wrapper.findAll('[data-test="ai-acc"]').map((item) => item.attributes('data-zone'))).toEqual(['brief', 'case_write', 'test_run'])
    await open('brief')
    expect(wrapper.findAll('[data-role]').map(roleOf)).toEqual(['instruction'])
    expect(wrapper.findAll('[data-gear]').map((gear) => gear.attributes('data-gear'))).toEqual(['instruction'])
    await open('case_write')
    expect(wrapper.findAll('[data-role]').map(roleOf)).toEqual(['execution', 'review'])
    expect(wrapper.find('[data-gear]').exists()).toBe(false)
    await open('test_run')
    expect(wrapper.findAll('[data-role]').map(roleOf)).toEqual(['execution', 'review'])
    expect(wrapper.find(REVIEW_COUNT).exists()).toBe(true)
    expect(wrapper.find('[data-test="inspector-run-settings-advanced"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="inspector-ai-gear"]').exists()).toBe(false)
  })

  it('leaves a work plan card without an instruction AI, and a card that omits its instruction holds that AI and its review off with their values', async () => {
    const plan = await mountAiTab({ kind: 'plan' })
    expect(plan.wrapper.findAll('[data-role]').map(roleOf)).toEqual(['execution', 'review'])
    expect(plan.wrapper.findAll('[data-test="inspector-ai-gear"]').map((gear) => gear.attributes('data-gear'))).toEqual(['execution', 'review'])
    expect(aiRowLabels(await openAiGear(plan.wrapper, 'execution'))).toEqual(['재시작', '실행 제한 시간'])
    expect(aiRowLabels(await openAiGear(plan.wrapper, 'review'))).toEqual(['검수 기준', '검수 횟수 소진 시'])
    expect(plan.server.writes()).toHaveLength(0)
    plan.wrapper.unmount()

    const raw = aiTabRaw()
    raw.fields.instruction!.value = 'omit'
    raw.ai_roles!.roles.instruction!.selected = { kind: 'assigned', provider_id: 'a' }
    const { wrapper, server } = await mountAiTab({ raw })
    const held = wrapper.get('[data-role="instruction"]')
    expect(held.attributes('data-held')).toBe('true')
    expect(held.get('select').attributes('disabled')).toBeDefined()
    expect(selectOf(held, 'select').value).toBe('assigned:a')
    await openAiGear(wrapper, 'instruction')
    for (const field of ['instruction_review_ai', 'instruction_review_count']) {
      expect(wrapper.get(`[data-field="${field}"]`).attributes('disabled')).toBeDefined()
    }
    expect(selectOf(wrapper, '[data-field="instruction_review_count"]').value).toBe('2')
    expect(server.writes()).toHaveLength(0)
  })

  it.each([null, undefined])('an answer with AI roles %s keeps the older run fields and writes no role', async (block) => {
    const raw = aiTabRaw()
    if (block === undefined) delete raw.ai_roles
    else raw.ai_roles = block
    const { wrapper, server } = await mountAiTab({ raw })
    expect(wrapper.find('[data-test="inspector-run-settings"]').exists()).toBe(true)
    expect(wrapper.find('[data-role]').exists()).toBe(false)
    expect(wrapper.find('[data-test="inspector-run-settings-run_ai"]').exists()).toBe(true)
    expect(server.writes()).toHaveLength(0)
    const normalized = toSettingsNode(block === undefined ? { fields: {} } : { fields: {}, ai_roles: null })
    expect('aiRoles' in normalized).toBe(block !== undefined)
  })
})
