import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import MeCardRunSettingsView from '@/features/settings/views/MeCardRunSettingsView.vue'
import { apiFake } from '@testkit/network/apiFake'
import { lastBody, settingsPageRoutes } from '@testkit/seed/features/settings/settingsReplies'

// The card run time settings: the boxes of every row stand in one column. The row is right-aligned and the
// reset button shows only on a row with my value; a row without it keeps the reset button's room empty.

registerAppMessages(i18n)

const FIELDS = ['time_limit_sec', 'verify_run_sec', 'ai_judge_run_sec', 'code_case_timeout_sec'] as const
const SYSTEM = { time_limit_sec: 14400, verify_run_sec: 300, ai_judge_run_sec: 300, code_case_timeout_sec: 300 }
const RANGES = { time_limit_sec: [1800, 14400], verify_run_sec: [60, 1800], ai_judge_run_sec: [60, 1800], code_case_timeout_sec: [60, 1800] }
const DEFAULTS = '/api/v1/me/card-run-defaults'
let values: Record<string, number | null>

const body = () => ({
  values: { ...values },
  system: SYSTEM,
  effective: Object.fromEntries(FIELDS.map((f) => [f, values[f] ?? SYSTEM[f]])),
  ranges: RANGES,
})

async function view() {
  const router = createRouter({
    history: createMemoryHistory('/app'),
    routes: [{ path: '/:rest(.*)*', component: { template: '<div />' } }, ...settingsPageRoutes()],
  })
  await router.push('/settings')
  const w = mount(MeCardRunSettingsView, {
    global: { plugins: [i18n, router], stubs: { SettingsShell: { template: '<div><slot /></div>' }, SettingsSubnav: true, SettingsIcon: true } },
    attachTo: document.body,
  })
  await flushPromises()
  return w
}

/** The amount and unit share one duration control, followed by a reset or its placeholder. */
const parts = (w: Awaited<ReturnType<typeof view>>) => w.findAll('.card-run-row').map((row) => {
  const field = row.attributes('data-field')
  const controls = row.get('.fgs-row-ctrl')
  const duration = controls.get(`[data-test="card-run-${field}"]`)
  expect(duration.get(`[data-test="card-run-${field}-amount"]`).element.tagName).toBe('INPUT')
  expect(duration.get(`[data-test="card-run-${field}-unit"]`).element.tagName).toBe('SELECT')
  return [field, ...Array.from(controls.element.children, (child) => child.classList[0])]
})

beforeEach(() => {
  i18n.global.locale.value = 'ko'
  values = { time_limit_sec: null, verify_run_sec: 600, ai_judge_run_sec: null, code_case_timeout_sec: null }
  apiFake.on('GET /api/v1/*', apiFake.ok({ settings: {} }))
  apiFake.on('PATCH /api/v1/*', apiFake.ok({ settings: {} }))
  apiFake.on(`GET ${DEFAULTS}`, () => apiFake.ok(body()))
  apiFake.on(`PATCH ${DEFAULTS}`, (request) => {
    Object.assign(values, request.body as object)
    return apiFake.ok(body())
  })
})

describe('the card run time settings: every row keeps the reset button room', () => {
  it('keeps a reset button or its placeholder after every duration input', async () => {
    const w = await view()
    expect(parts(w)).toEqual([
      ['time_limit_sec', 'inspector-duration', 'card-run-reset-slot'],
      ['verify_run_sec', 'inspector-duration', 'card-run-reset'],
      ['ai_judge_run_sec', 'inspector-duration', 'card-run-reset-slot'],
      ['code_case_timeout_sec', 'inspector-duration', 'card-run-reset-slot'],
    ])
    // the empty room is not a control: no button, hidden from screen readers
    const slot = w.get('[data-field="time_limit_sec"] [data-testid="card-run-reset-slot"]')
    expect(slot.element.tagName).toBe('SPAN')
    expect(slot.attributes('aria-hidden')).toBe('true')
    expect(w.findAll('[data-testid="card-run-reset"]')).toHaveLength(1)
  })

  it('swaps the reset and placeholder when clearing or saving a time', async () => {
    const w = await view()
    await w.get('[data-field="verify_run_sec"] [data-testid="card-run-reset"]').trigger('click')
    await flushPromises()
    expect(lastBody('PATCH', DEFAULTS)).toEqual({ verify_run_sec: null })
    expect(parts(w)).toEqual(FIELDS.map((field) => [field, 'inspector-duration', 'card-run-reset-slot']))
    const amount = w.get('[data-test="card-run-ai_judge_run_sec-amount"]')
    await amount.setValue('10')
    await amount.trigger('focusout')
    await flushPromises()
    expect(lastBody('PATCH', DEFAULTS)).toEqual({ ai_judge_run_sec: 600 })
    expect(parts(w)).toEqual([
      ['time_limit_sec', 'inspector-duration', 'card-run-reset-slot'],
      ['verify_run_sec', 'inspector-duration', 'card-run-reset-slot'],
      ['ai_judge_run_sec', 'inspector-duration', 'card-run-reset'],
      ['code_case_timeout_sec', 'inspector-duration', 'card-run-reset-slot'],
    ])
  })
})
