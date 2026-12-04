/**
 * flowgate.v02test.0123 F123-3 (fix) — 설정 › 내 설정 › 카드 실행 시간: the boxes of every row stand in one column.
 * The row is right-aligned and [↺] shows only on a row with my value; a row without it keeps [↺]'s room empty
 * (`card-run-reset-slot`, the same width), so changing a value no longer moves that row's boxes 34px to the left.
 */
import { mount, flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { getRequest, patchRequest } from '@shared/api'
import MeCardRunSettingsView from '@/features/settings/views/MeCardRunSettingsView.vue'
import viewSource from '@/features/settings/views/MeCardRunSettingsView.vue?raw'
vi.mock('@/features/settings/components/meNav', () => ({ useMeNav: () => [] }))
vi.mock('@shared/api', async (original) => ({ ...await original<typeof import('@shared/api')>(), getRequest: vi.fn(), patchRequest: vi.fn() }))
registerAppMessages(i18n)

const FIELDS = ['time_limit_sec', 'verify_run_sec', 'ai_judge_run_sec', 'code_case_timeout_sec'] as const
const SYSTEM = { time_limit_sec: 14400, verify_run_sec: 300, ai_judge_run_sec: 300, code_case_timeout_sec: 300 }
const RANGES = { time_limit_sec: [1800, 14400], verify_run_sec: [60, 1800], ai_judge_run_sec: [60, 1800], code_case_timeout_sec: [60, 1800] }
let values: Record<string, number | null>
const body = () => ({
  values: { ...values },
  system: SYSTEM,
  effective: Object.fromEntries(FIELDS.map((f) => [f, values[f] ?? SYSTEM[f]])),
  ranges: RANGES,
})

beforeEach(() => {
  vi.clearAllMocks(); i18n.global.locale.value = 'ko'
  values = { time_limit_sec: null, verify_run_sec: 600, ai_judge_run_sec: null, code_case_timeout_sec: null }
  vi.mocked(getRequest).mockImplementation(async () => ({ data: body() }) as never)
  vi.mocked(patchRequest).mockImplementation(async (_path, update) => { Object.assign(values, update as object); return { data: body() } as never })
})
async function view() {
  const w = mount(MeCardRunSettingsView, { global: { plugins: [i18n], stubs: { SettingsShell: { template: '<div><slot /></div>' }, SettingsSubnav: true, SettingsIcon: true } }, attachTo: document.body })
  await flushPromises(); return w
}
/** The parts of each row's control area, in order (the class of each child). */
const parts = (w: Awaited<ReturnType<typeof view>>) => w.findAll('.card-run-row').map((row) => [
  row.attributes('data-field'),
  row.get('.fgs-row-ctrl').element.children.length,
  (row.get('.fgs-row-ctrl').element.lastElementChild as HTMLElement).className,
])

describe('내 설정 › 카드 실행 시간 — every row keeps [↺]’s room', () => {
  it('a row with my value ends in [↺], a row without it in an empty room of the same width; every row has the same parts', async () => {
    const w = await view()
    expect(parts(w)).toEqual([
      ['time_limit_sec', 3, 'card-run-reset-slot'],
      ['verify_run_sec', 3, 'card-run-reset'],
      ['ai_judge_run_sec', 3, 'card-run-reset-slot'],
      ['code_case_timeout_sec', 3, 'card-run-reset-slot'],
    ])
    // the empty room is not a control: no button, hidden from screen readers
    const slot = w.get('[data-field="time_limit_sec"] [data-testid="card-run-reset-slot"]')
    expect(slot.element.tagName).toBe('SPAN')
    expect(slot.attributes('aria-hidden')).toBe('true')
    expect(w.findAll('[data-testid="card-run-reset"]')).toHaveLength(1)
    w.unmount()
  })

  it('[↺] puts the empty room back; a value changed puts [↺] in its place — the parts stay the same', async () => {
    const w = await view()
    await w.get('[data-field="verify_run_sec"] [data-testid="card-run-reset"]').trigger('click'); await flushPromises()
    expect(vi.mocked(patchRequest).mock.calls.at(-1)?.[1]).toEqual({ verify_run_sec: null })
    expect(parts(w).map(([, n, last]) => [n, last])).toEqual(Array(4).fill([3, 'card-run-reset-slot']))
    const amount = w.get('[data-test="card-run-ai_judge_run_sec-amount"]')
    await amount.setValue('10'); await amount.trigger('focusout'); await flushPromises()
    expect(vi.mocked(patchRequest).mock.calls.at(-1)?.[1]).toEqual({ ai_judge_run_sec: 600 })
    expect(parts(w).map(([field, n, last]) => [field, n, last])).toEqual([
      ['time_limit_sec', 3, 'card-run-reset-slot'],
      ['verify_run_sec', 3, 'card-run-reset-slot'],
      ['ai_judge_run_sec', 3, 'card-run-reset'],
      ['code_case_timeout_sec', 3, 'card-run-reset-slot'],
    ])
    w.unmount()
  })

  it('[↺] and its empty room take one fixed width (the style says so for both)', () => {
    const rule = viewSource.match(/\.card-run-reset,\s*\.card-run-reset-slot\s*\{([^}]*)\}/)
    expect(rule).not.toBeNull()
    expect(rule![1]).toMatch(/box-sizing:\s*border-box/)
    expect(rule![1]).toMatch(/flex:\s*0 0 26px/)
    expect(rule![1]).toMatch(/width:\s*26px/)
    // no later rule gives [↺] its own side padding (that would make it wider than its room)
    const reset = viewSource.match(/\.card-run-reset\s*\{([^}]*)\}/)
    expect(reset![1]).toMatch(/padding:\s*3px 0;/)
  })
})
