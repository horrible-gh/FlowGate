import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { CARD_RUN_RANGES, CARD_RUN_SYSTEM_DEFAULTS, CARD_RUN_COUNT_SYSTEM_DEFAULTS } from '@shared/myCardRunDefaults'
import CardCountPanel from '@/features/settings/cardManage/CardCountPanel.vue'
import { serveSeededUserRefresh, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { httpError, notFound } from '@testkit/network/httpErrors'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

const basePrefs = {
  title_provider: 'executor', title_provider_effective: 'executor',
  repeat_count_max: null, repeat_count_max_effective: 5, repeat_count_default: 5, repeat_count_min: 1, repeat_count_hard_max: 30,
}
const system = { ...CARD_RUN_SYSTEM_DEFAULTS, ...CARD_RUN_COUNT_SYSTEM_DEFAULTS }
const defaults = {
  system, effective: system, ranges: CARD_RUN_RANGES, values: Object.fromEntries(Object.keys(system).map((key) => [key, null])),
  choices: { restart: [-1, 0, 1, 2, 3, 4, 5], verify_max_runs: [1, 2, 3, 5, 10], ai_judge_runs: [1, 2, 3, 5, 10] },
  review_count: null,
}

async function mountPanel({ admin = false, prefs = apiFake.ok(basePrefs) }: { admin?: boolean; prefs?: Reply } = {}) {
  setCurrentUserWithCaps({ username: admin ? 'admin' : 'member', email: null, isAdmin: admin })
  serveSeededUserRefresh()
  apiFake.on('GET /api/v1/me/ai-preferences', prefs)
  apiFake.on('GET /api/v1/me/card-run-defaults', apiFake.ok(defaults))
  const { wrapper } = await mountApp(CardCountPanel, { route: '/' })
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
    expect(repeat.get('strong').text()).toBe('최대 반복 횟수')
    expect(repeat.findAll('[data-testid="card-count-repeat"]')).toHaveLength(1)
    expect(repeat.get('[data-testid="card-run-system"]').text()).toContain('5')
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
    expect(reset.attributes('aria-label')).toContain('최대 반복 횟수')
    expect(wrapper.get(row).find('[data-testid="card-run-dot"]').exists()).toBe(true)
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
    expect(wrapper.get('[data-testid="card-count-restart"]').findAll('option')).toHaveLength(7)
    expect(patches()).toHaveLength(0)
  })
})
