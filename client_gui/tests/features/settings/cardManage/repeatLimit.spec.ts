import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { basePrefs, defaults, system } from '@testkit/seed/features/settings/cardManage'
import CardDefaultsPanel from '@/features/settings/cardManage/CardDefaultsPanel.vue'
import type { CardManageTab } from '@/features/settings/cardManage/cardManageWindow'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { httpError, notFound } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

function savedDefault(field: 'review_count' | 'review_count_test' | 'verify_max_runs', value: number) {
  return { ...defaults, values: { ...defaults.values, [field]: value }, effective: { ...system, [field]: value } }
}

async function mountPanel({ admin = false, prefs = apiFake.ok(basePrefs), tab = 'basic', cardDefaults = apiFake.ok(defaults) }: {
  admin?: boolean; prefs?: Reply; tab?: CardManageTab; cardDefaults?: Reply
} = {}) {
  setCurrentUserWithCaps({ username: admin ? 'admin' : 'member', email: null, isAdmin: admin })
  serveSeededUserRefresh()
  apiFake.on('GET /api/v1/me/ai-preferences', prefs)
  apiFake.on('GET /api/v1/me/card-run-defaults', cardDefaults)
  const { wrapper } = await mountApp(CardDefaultsPanel, { route: '/', props: { tab } })
  await settle(3)
  return wrapper
}

const row = '[data-field="repeat_count_max"]'
const value = (wrapper: Awaited<ReturnType<typeof mountPanel>>) => wrapper.get('[data-testid="card-count-repeat-value"]').text()
const patches = () => apiFake.requests.filter((request) => request.method === 'PATCH')

describe('my maximum repeat count in card management', () => {
  it.each([false, true])('shows the personal stepper and the system default for admin=%s', async (admin) => {
    const wrapper = await mountPanel({ admin })
    const repeat = wrapper.get(row)
    expect(repeat.get('strong').text()).toBe('재시작·검수 선택 상한')
    expect(repeat.findAll('[data-testid="card-count-repeat"]')).toHaveLength(1)
    expect(repeat.attributes('data-mine')).toBeUndefined()
    expect(repeat.get('[data-testid="card-run-reset-slot"]').attributes('aria-hidden')).toBe('true')
    expect(value(wrapper)).toBe('5')
    expect(repeat.find('[data-testid="card-run-reset"]').exists()).toBe(false)
    expect(apiFake.sequence()).not.toContain('GET /api/v1/system/settings')
  })

  it('steps my repeat limit within 1 ~ 30 (no system ceiling) and saves each change at once', async () => {
    apiFake.on('PATCH /api/v1/me/ai-preferences', (request) => {
      const update = request.body as { repeat_count_max?: number | null }
      return apiFake.ok({
        ...basePrefs, repeat_count_max: update.repeat_count_max ?? null, repeat_count_max_effective: update.repeat_count_max ?? 5,
      })
    })
    const wrapper = await mountPanel({ prefs: apiFake.ok({ ...basePrefs, repeat_count_max: 5, repeat_count_max_effective: 5 }) })
    await wrapper.get('[data-testid="card-count-repeat-increase"]').trigger('click')
    await settle(3)
    expect(patches().at(-1)?.body).toEqual({ repeat_count_max: 6 }) // above the default 5
    expect(value(wrapper)).toBe('6')
    expect(apiFake.sequence().filter((r) => r === 'GET /api/v1/me/card-run-defaults')).toHaveLength(2)
    expect((wrapper.get('[data-testid="card-count-repeat-increase"]').element as HTMLButtonElement).disabled).toBe(false)
    await wrapper.get('[data-testid="card-count-repeat-decrease"]').trigger('click')
    await settle(3)
    expect(patches().map(({ path, body }) => [path, body])).toEqual([
      ['/api/v1/me/ai-preferences', { repeat_count_max: 6 }],
      ['/api/v1/me/ai-preferences', { repeat_count_max: 5 }],
    ])
    expect(value(wrapper)).toBe('5')
  })

  it.each([[1, 'decrease'], [30, 'increase']] as const)('blocks the step beyond %i without saving', async (limit, action) => {
    const wrapper = await mountPanel({ prefs: apiFake.ok({ ...basePrefs, repeat_count_max: limit, repeat_count_max_effective: limit }) })
    const button = wrapper.get(`[data-testid="card-count-repeat-${action}"]`)
    expect((button.element as HTMLButtonElement).disabled).toBe(true)
    await button.trigger('click')
    await settle(3)
    expect(patches()).toHaveLength(0)
    expect(value(wrapper)).toBe(String(limit))
  })

  it('goes back to the system default (null) and hides the reset while no value of my own is set', async () => {
    apiFake.on('PATCH /api/v1/me/ai-preferences', apiFake.ok({ ...basePrefs, repeat_count_max: null, repeat_count_max_effective: 5 }))
    const wrapper = await mountPanel({ prefs: apiFake.ok({ ...basePrefs, repeat_count_max: 2, repeat_count_max_effective: 2 }) })
    const reset = wrapper.get(row).get('[data-testid="card-run-reset"]')
    expect(reset.attributes('aria-label')).toContain('재시작·검수 선택 상한')
    expect(wrapper.get(row).attributes('data-mine')).toBe('true')
    await reset.trigger('click')
    await settle(3)
    expect(patches().at(-1)?.body).toEqual({ repeat_count_max: null })
    expect(value(wrapper)).toBe('5')
    expect(wrapper.get(row).find('[data-testid="card-run-reset"]').exists()).toBe(false)
  })

  it('puts the previous repeat limit back when the save is refused', async () => {
    apiFake.on('PATCH /api/v1/me/ai-preferences', httpError(422, { ok: false, error: { code: 'repeat_count_out_of_range' } }))
    const wrapper = await mountPanel()
    await wrapper.get('[data-testid="card-count-repeat-decrease"]').trigger('click')
    await settle(3)
    expect(patches().map((request) => request.body)).toEqual([{ repeat_count_max: 4 }])
    expect(value(wrapper)).toBe('5')
    expect(document.body.textContent).toContain(String(i18n.global.t('gui.settings.self.errors.save_failed')))
  })

  it.each(['missing', 'malformed'])('keeps the count panel usable when personal preferences are %s', async (failure) => {
    const prefs = failure === 'missing' ? notFound('no route') : apiFake.ok({ settings: {} })
    const wrapper = await mountPanel({ prefs })
    expect(wrapper.get(row).text()).toContain(String(i18n.global.t('gui.settings.card_run.unavailable')))
    expect(wrapper.find('[data-testid="card-count-repeat"]').exists()).toBe(false)
    expect(wrapper.get('[data-testid="card-count-review_count"]').findAll('option')).toHaveLength(7)
    expect(patches()).toHaveLength(0)
  })
})

describe('my card defaults by tab', () => {
  const review = '[data-testid="card-count-review_count"]'
  const limit = '[data-testid="card-count-repeat-increase"]'
  const getDefaults = 'GET /api/v1/me/card-run-defaults'
  const patchDefaults = 'PATCH /api/v1/me/card-run-defaults'

  it.each([
    ['basic', ['review_count', 'repeat_count_max']],
    ['work', ['time_limit_sec', 'verify_max_runs', 'verify_run_sec', 'restart', 'after_review_exhausted_run']],
    ['test', ['code_case_timeout_sec', 'ai_judge_run_sec', 'review_count_test', 'after_review_exhausted_test']],
  ] as const)('opens %s with just its settings, in order, without writing', async (tab, fields) => {
    const wrapper = await mountPanel({ tab })
    expect(wrapper.findAll('.card-run-row').map((item) => item.attributes('data-field'))).toEqual(fields)
    expect(patches()).toHaveLength(0)
  })

  it('saves review until pass and resets it to the group default without changing the limit', async () => {
    apiFake.on(patchDefaults, apiFake.ok(savedDefault('review_count', -1)), apiFake.ok(defaults))
    const wrapper = await mountPanel()
    const select = wrapper.get(review)
    expect(select.findAll('option').map((option) => option.text())).toEqual(['통과할 때까지', '안 함', '1회', '2회', '3회', '4회', '5회'])
    expect((select.element as HTMLSelectElement).value).toBe('0')
    await select.setValue('-1')
    await settle(3)
    expect((select.element as HTMLSelectElement).value).toBe('-1')
    const resultReview = wrapper.get('[data-field="review_count"]')
    expect(resultReview.attributes('data-mine')).toBe('true')
    await resultReview.get('[data-testid="card-run-reset"]').trigger('click')
    await settle(3)
    expect(patches().map(({ path, body }) => [path, body])).toEqual([
      ['/api/v1/me/card-run-defaults', { review_count: -1 }],
      ['/api/v1/me/card-run-defaults', { review_count: null }],
    ])
    expect((select.element as HTMLSelectElement).value).toBe('0')
    expect(resultReview.attributes('data-mine')).toBeUndefined()
    expect(value(wrapper)).toBe('5')
  })

  it('test: result review shows just its name and the system 2 times, saves mine and resets it to null', async () => {
    apiFake.on(patchDefaults, apiFake.ok(savedDefault('review_count_test', 3)), apiFake.ok(defaults))
    const wrapper = await mountPanel({ tab: 'test' })
    const row = wrapper.get('[data-field="review_count_test"]')
    expect(row.get('.fgs-row-label').text()).toBe('결과 검수')
    const select = row.get('[data-testid="card-count-review_count_test"]')
    expect(select.findAll('option').map((option) => option.text())).toEqual(['통과할 때까지', '안 함', '1회', '2회', '3회', '4회', '5회'])
    expect((select.element as HTMLSelectElement).value).toBe('2')
    expect(row.attributes('data-mine')).toBeUndefined()
    await select.setValue('3')
    await settle(3)
    expect((select.element as HTMLSelectElement).value).toBe('3')
    expect(row.attributes('data-mine')).toBe('true')
    await row.get('[data-testid="card-run-reset"]').trigger('click')
    await settle(3)
    expect(patches().map(({ path, body }) => [path, body])).toEqual([
      ['/api/v1/me/card-run-defaults', { review_count_test: 3 }],
      ['/api/v1/me/card-run-defaults', { review_count_test: null }],
    ])
    expect((select.element as HTMLSelectElement).value).toBe('2')
    expect(row.attributes('data-mine')).toBeUndefined()
  })

  it.each([
    ['work', 'after_review_exhausted_run', 'continue', '승인 후 진행', 'stop'],
    ['test', 'after_review_exhausted_test', 'stop', '미통과로 중단', 'continue'],
  ] as const)('%s: when the review count is spent shows the system choice, saves mine and resets it to null', async (tab, field, systemValue, text, other) => {
    const mine = { ...defaults, values: { ...defaults.values, [field]: other }, effective: { ...system, [field]: other } }
    apiFake.on(patchDefaults, apiFake.ok(mine), apiFake.ok(defaults))
    const wrapper = await mountPanel({ tab })
    const row = wrapper.get(`[data-field="${field}"]`)
    expect(row.get('strong').text()).toBe('검수 횟수 소진 시')
    const select = row.get(`[data-testid="card-choice-${field}"]`)
    expect(select.findAll('option').map((option) => option.text())).toEqual(['승인 후 진행', '미통과로 중단'])
    expect((select.element as HTMLSelectElement).value).toBe(systemValue)
    expect(select.find('option:checked').text()).toBe(text)
    expect(row.attributes('data-mine')).toBeUndefined()
    await select.setValue(other)
    await settle(3)
    expect(row.attributes('data-mine')).toBe('true')
    await row.get('[data-testid="card-run-reset"]').trigger('click')
    await settle(3)
    expect(patches().map(({ path, body }) => [path, body])).toEqual([
      ['/api/v1/me/card-run-defaults', { [field]: other }],
      ['/api/v1/me/card-run-defaults', { [field]: null }],
    ])
    expect((select.element as HTMLSelectElement).value).toBe(systemValue)
    expect(row.attributes('data-mine')).toBeUndefined()
  })

  it('shows the review exhaustion row as unavailable when the server sends no such choice', async () => {
    const { after_review_exhausted_test: _t, after_review_exhausted_run: _r, ...older } = system
    const wrapper = await mountPanel({ tab: 'test', cardDefaults: apiFake.ok({ ...defaults, system: older, effective: older }) })
    const row = wrapper.get('[data-field="after_review_exhausted_test"]')
    expect(row.find('[data-testid="card-choice-unavailable"]').exists()).toBe(true)
    expect(wrapper.get('[data-field="code_case_timeout_sec"]').find('input').exists()).toBe(true)
    expect(patches()).toHaveLength(0)
  })

  it.each([
    ['basic', 'review_count'],
    ['work', 'verify_max_runs'],
    ['work', 'restart'],
  ] as const)('%s: keeps %s editable when the server sends no test result review count yet', async (tab, field) => {
    const { review_count_test: _s, ...older } = system
    const { review_count_test: _c, ...olderChoices } = defaults.choices
    const { review_count_test: _v, ...olderValues } = defaults.values
    apiFake.on(patchDefaults, apiFake.ok({ ...defaults, values: { ...olderValues, [field]: 2 }, system: older, effective: { ...older, [field]: 2 }, choices: olderChoices }))
    const wrapper = await mountPanel({ tab, cardDefaults: apiFake.ok({ ...defaults, values: olderValues, system: older, effective: older, choices: olderChoices }) })
    const row = wrapper.get(`[data-field="${field}"]`)
    expect(row.find('[data-testid="card-count-unavailable"]').exists()).toBe(false)
    const select = row.get(`[data-testid="card-count-${field}"]`)
    await select.setValue('2')
    await settle(3)
    expect(patches().map(({ body }) => body)).toEqual([{ [field]: 2 }])
    expect((select.element as HTMLSelectElement).value).toBe('2')
    expect(row.attributes('data-mine')).toBe('true')
  })

  it('test: shows only the result review as unavailable when the server sends no review_count_test', async () => {
    const { review_count_test: _s, ...older } = system
    const { review_count_test: _c, ...olderChoices } = defaults.choices
    const wrapper = await mountPanel({ tab: 'test', cardDefaults: apiFake.ok({ ...defaults, system: older, effective: older, choices: olderChoices }) })
    const row = wrapper.get('[data-field="review_count_test"]')
    expect(row.find('[data-testid="card-count-unavailable"]').exists()).toBe(true)
    expect(row.find('[data-testid="card-count-review_count_test"]').exists()).toBe(false)
    expect(row.find('[data-testid="card-run-reset"]').exists()).toBe(false)
    expect(wrapper.get('[data-field="ai_judge_run_sec"]').find('input').exists()).toBe(true)
    expect(wrapper.find('[data-testid="card-choice-after_review_exhausted_test"]').exists()).toBe(true)
    expect(patches()).toHaveLength(0)
  })

  it('rejects zero self-checks and saves a custom count once as a number', async () => {
    apiFake.on(patchDefaults, apiFake.ok(savedDefault('verify_max_runs', 7)))
    const wrapper = await mountPanel({ tab: 'work' })
    const select = wrapper.get('[data-testid="card-count-verify_max_runs"]')
    await select.setValue('__custom')
    const custom = wrapper.get('[data-testid="card-count-verify_max_runs-custom"]')
    await custom.setValue('0')
    await custom.trigger('keydown', { key: 'Enter' })
    expect(custom.attributes('aria-invalid')).toBe('true')
    expect(patches()).toHaveLength(0)
    await custom.setValue('7')
    await settle(3)
    expect(patches().map(({ body }) => body)).toEqual([{ verify_max_runs: 7 }])
    expect((select.element as HTMLSelectElement).value).toBe('7')
    expect(select.findAll('option').map((option) => option.attributes('value'))).toEqual(['1', '2', '3', '5', '7', '10', '__custom'])
  })

  it('restores the group value and clears the personal mark if saving review fails', async () => {
    apiFake.on(patchDefaults, httpError(422, { code: 'invalid_request' }))
    const wrapper = await mountPanel()
    await wrapper.get(review).setValue('2')
    await settle(3)
    expect(patches().map(({ body }) => body)).toEqual([{ review_count: 2 }])
    expect((wrapper.get(review).element as HTMLSelectElement).value).toBe('0')
    expect(wrapper.get('[data-field="review_count"]').attributes('data-mine')).toBeUndefined()
    expect(document.body.textContent).toContain(String(i18n.global.t('gui.settings.self.errors.save_failed')))
  })

  async function overlap(start: 'save' | 'read', finish: 'save' | 'read') {
    const wrapper = await mountPanel()
    const save = apiFake.hold()
    const read = apiFake.hold()
    const raised = [-1, 0, 1, 2, 3, 4, 5, 6]
    const choices = { ...defaults.choices, review_count: raised, restart: raised }
    const saved = savedDefault('review_count', 2)
    apiFake.on('PATCH /api/v1/me/ai-preferences', apiFake.ok({ ...basePrefs, repeat_count_max: 6, repeat_count_max_effective: 6 }))
    const writes = apiFake.on(patchDefaults, save.reply)
    const refresh = apiFake.on(getDefaults, read.reply, apiFake.ok({ ...saved, choices }))
    const changeLimit = async () => {
      await wrapper.get(limit).trigger('click')
      await settle(3)
      expect(refresh.requests).toHaveLength(1)
    }
    if (start === 'read') await changeLimit()
    await wrapper.get(review).setValue('2')
    await settle(3)
    expect(writes.requests).toHaveLength(1)
    if (start === 'save') await changeLimit()

    // Each response knows only about its own change. The final read sees both.
    const finishRead = () => read.release(apiFake.ok({ ...defaults, choices }))
    const finishSave = () => save.release(apiFake.ok(saved))
    const [first, last] = finish === 'read' ? [finishRead, finishSave] : [finishSave, finishRead]
    first()
    await settle(3)
    expect((wrapper.get(review).element as HTMLSelectElement).value).toBe('2')
    expect(refresh.requests).toHaveLength(1)
    last()
    await settle(3)
    return { wrapper, refresh, writes }
  }

  it.each([
    ['save', 'read'],
    ['read', 'save'],
    ['read', 'read'],
  ] as const)('keeps both edits when the %s starts first and the %s returns first', async (start, finish) => {
    const { wrapper, refresh, writes } = await overlap(start, finish)
    expect((wrapper.get(review).element as HTMLSelectElement).value).toBe('2')
    expect(wrapper.get(review).findAll('option').at(-1)?.text()).toBe('6회')
    expect(value(wrapper)).toBe('6')
    expect(refresh.requests).toHaveLength(2)
    expect(writes.requests.map(({ body }) => body)).toEqual([{ review_count: 2 }])
  })

  it.fails('product bug: a read started during a save overwrites the saved review count when it returns last', async () => {
    const { wrapper } = await overlap('save', 'save')
    expect((wrapper.get(review).element as HTMLSelectElement).value).toBe('2')
    expect(wrapper.get(review).findAll('option').at(-1)?.text()).toBe('6회')
    expect(value(wrapper)).toBe('6')
  })
})
