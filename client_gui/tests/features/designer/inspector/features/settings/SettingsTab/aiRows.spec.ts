import { describe, expect, it } from 'vitest'
import { toSettingsNode } from '@/features/document/api/settings'
import { aiRowLabels, aiTabField, aiTabRaw, mountAiTab, openAiGear } from '@testkit/seed/features/designer/inspector/features/settings/aiTabServer'

const REVIEW_COUNT = '[data-test="inspector-run-settings-review_count"]'
const roleOf = (row: { attributes: (name: string) => string | undefined }) => row.attributes('data-role')
const selectOf = (scope: { get: (selector: string) => { element: Element } }, selector: string) => scope.get(selector).element as HTMLSelectElement

describe('SettingsTab AI rows', () => {
  it('draws the three role rows and the review count with the stored AIs, and no notice, warning or history', async () => {
    const { wrapper, server } = await mountAiTab()
    expect(wrapper.findAll('[data-role]').map(roleOf)).toEqual(['instruction', 'execution', 'review'])
    expect(aiRowLabels(wrapper)).toEqual(['지시 AI', '실행 AI', '검수 AI', '결과 검수'])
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

  it.each([false, true])('draws a test card as a work card: the same four rows and gears, no zones (scenario_pre_approval %s)', async (preApproval) => {
    const raw = aiTabRaw('test')
    raw.fields.verify_run_sec = aiTabField('verify_run_sec', 300, 300, null, false)
    raw.fields.verify_max_runs = aiTabField('verify_max_runs', 10, 10, [1, 2, 3, 5, 10], false)
    if (preApproval) raw.fields.scenario_pre_approval = { value: true, stored: true, default: false, choices: null }
    const { wrapper, server } = await mountAiTab({ kind: 'test', raw })
    expect(wrapper.find('[data-test="ai-acc"]').exists()).toBe(false)
    expect(wrapper.find('[data-zone]').exists()).toBe(false)
    expect(wrapper.findAll('[data-role]').map(roleOf)).toEqual(['instruction', 'execution', 'review'])
    expect(aiRowLabels(wrapper)).toEqual(['지시 AI', '실행 AI', '검수 AI', '결과 검수'])
    expect(wrapper.findAll('[data-test="inspector-ai-gear"]').map((gear) => gear.attributes('data-gear'))).toEqual(['instruction', 'execution', 'review'])
    expect(aiRowLabels(await openAiGear(wrapper, 'instruction'))).toEqual(['지시서 검수 AI', '지시서 검수 횟수'])
    // the review AI ⚙ is a work card's: the review basis and what follows an exhausted review count (off: no review)
    expect(aiRowLabels(await openAiGear(wrapper, 'review'))).toEqual(['검수 기준', '검수 횟수 소진 시'])
    expect(wrapper.get('[data-test="inspector-run-settings-after_review_exhausted"]').attributes('disabled')).toBeDefined()
    const execution = await openAiGear(wrapper, 'execution')
    expect(execution.get('.inspector-ai-pop-title span').text()).toBe('실행 AI · 고급')
    expect(aiRowLabels(execution)).toEqual(['재시작', '전체 시간', '셀프체크 1회'])
    expect(execution.find('[data-test="inspector-run-settings-verify_max_runs"]').exists()).toBe(false)
    expect(server.writes()).toHaveLength(0)
  })

  it.each([
    ['not used', 'not_used', 1, true],
    ['assigned with a review count of 0', 'assigned', 0, true],
    ['assigned with a review count of 1', 'assigned', 1, false],
  ] as const)('closes both review ⚙ settings of a test card as a work card does: review AI %s', async (_case, review, count, closed) => {
    const raw = aiTabRaw('test')
    raw.fields.review_count!.value = count
    raw.ai_roles!.roles.review = review === 'assigned'
      ? { selected: { kind: 'assigned', provider_id: 'a' }, state: 'assigned_ok', outcome: 'ai', display_name: 'None', provider_id: 'a', legacy_flag: false, source: 'card_explicit' }
      : { selected: { kind: 'not_used' }, state: 'not_used', outcome: 'no_review', legacy_flag: false, source: 'card_explicit' }
    const { wrapper, server } = await mountAiTab({ kind: 'test', raw })
    const gear = await openAiGear(wrapper, 'review')
    for (const field of ['review_basis', 'after_review_exhausted']) {
      expect(gear.get(`[data-test="inspector-run-settings-${field}"]`).attributes('disabled') !== undefined, field).toBe(closed)
    }
    expect(server.writes()).toHaveLength(0)
  })

  it('leaves a work plan card without an instruction AI, and a card that omits its instruction holds that AI and its review off with their values', async () => {
    const plan = await mountAiTab({ kind: 'plan' })
    expect(plan.wrapper.findAll('[data-role]').map(roleOf)).toEqual(['execution', 'review'])
    expect(plan.wrapper.findAll('[data-test="inspector-ai-gear"]').map((gear) => gear.attributes('data-gear'))).toEqual(['execution', 'review'])
    expect(aiRowLabels(await openAiGear(plan.wrapper, 'execution'))).toEqual(['재시작', '전체 시간'])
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
