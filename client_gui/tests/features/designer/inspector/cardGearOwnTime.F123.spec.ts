/**
 * flowgate.v02test.0123 F123-3 (fix) — the card ⚙ (실행 AI · 고급): a time setting the card keeps its own value for.
 * The `● 이 카드만` text beside the boxes did not fit the 360px window and was drawn over the unit box ([분 ▾]). Now:
 * - a yellow dot right after the item name (`이 카드만` on hover and for screen readers), as on 내 설정 › 카드 실행 시간;
 * - beside the boxes only [↺] (a set width), so [number][unit ▾][↺] fits the room the window leaves the controls.
 */
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { config, mount, flushPromises, type VueWrapper } from '@vue/test-utils'
const http = vi.hoisted(() => ({ get: vi.fn(), patch: vi.fn() }))
vi.mock('@shared/api', async original => ({ ...await original<typeof import('@shared/api')>(), getRequest: http.get, patchRequest: http.patch }))
import SettingsTab from '@/features/designer/inspector/features/settings/SettingsTab.vue'
import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import gearWindowSource from '@/features/designer/inspector/features/settings/useSettingsGearWindow.ts?raw'
import durationSource from '@/features/designer/inspector/parts/InspectorDurationInput.vue?raw'
import rowSource from '@/features/designer/inspector/parts/InspectorControlRow.vue?raw'
import { target } from '../../ai/rolesFixtures.0113'
import { prepareInspectorI18n } from './support/inspectorSupport'

const i18n = prepareInspectorI18n()
// the style file is read as it is on disk (a `.css?raw` import is not the file's text under this test setup)
const tabCss = readFileSync(resolve(__dirname, '../../../../src/features/designer/inspector/features/settings/settingsTab.css'), 'utf8')
let wrapper: VueWrapper<any> | null = null

const RUN = { instruction: 'use', instruction_ai: null, run_ai: null, review_ai: null, review_count: 1, restart: 3, review_basis: 'type', after_review_exhausted: 'continue', instruction_review_ai: null, instruction_review_count: 0, time_limit_sec: 14400, verify_max_runs: 10, verify_run_sec: 300 }
function settingsRaw(values: Record<string, unknown>): any {
  const all: Record<string, unknown> = { ...RUN, ...values }
  const choices = (name: string) => name.endsWith('count') || name === 'restart' ? [-1, 0, 1, 2, 3]
    : name === 'verify_max_runs' ? [1, 2, 3, 5, 10] : name === 'review_basis' ? ['type', 'last'] : name === 'after_review_exhausted' ? ['continue', 'stop']
      : name === 'instruction' ? ['use', 'omit'] : null
  const fields = Object.fromEntries(Object.entries(all).map(([name, value]) => [name, { value, stored: name in values ? value : null, default: (RUN as Record<string, unknown>)[name], choices: choices(name) }]))
  return { card_kind: 'run', settings_version: 3, locked: false, fields, ai_roles: { options_state: 'ok', options: [{ id: 'a', name: 'Claude' }], card_init_state: 'explicit', has_legacy_roles: false, preserved: {},
    roles: {
      instruction: { selected: { kind: 'not_used' }, state: 'not_used', outcome: 'none', legacy_flag: false, source: 'card_explicit' },
      execution: { selected: { kind: 'assigned', provider_id: 'a' }, state: 'assigned_ok', outcome: 'ai', display_name: 'Claude', provider_id: 'a', legacy_flag: false, source: 'card_explicit' },
      review: { selected: { kind: 'assigned', provider_id: 'a' }, state: 'assigned_ok', outcome: 'ai', display_name: 'Claude', provider_id: 'a', legacy_flag: false, source: 'card_explicit' },
    } } }
}

let raw: any
beforeEach(() => {
  vi.clearAllMocks(); i18n.global.locale.value = 'ko'
  http.get.mockImplementation(async (url: string) => {
    if (url.endsWith('/settings')) return { data: structuredClone(raw) }
    if (url.endsWith('/providers')) return { data: { providers: [{ id: 'a', name: 'Claude' }] } }
    if (url.endsWith('/ai-invocations')) return { data: { ok: true, available: false, invocations: [], next_cursor: null } }
    throw new Error('offline')
  })
  http.patch.mockImplementation(async (_url: string, body: any) => {
    raw.fields[body.field].value = body.value ?? RUN[body.field as keyof typeof RUN]
    raw.fields[body.field].stored = body.value
    raw.settings_version++
    return { data: structuredClone(raw) }
  })
})
afterEach(() => { wrapper?.unmount(); wrapper = null })
let configStubs: typeof config.global.stubs
beforeAll(() => { configStubs = config.global.stubs; config.global.stubs = { ...configStubs, teleport: true } })
afterAll(() => { config.global.stubs = configStubs })

async function gear(values: Record<string, unknown>) {
  raw = settingsRaw(values)
  wrapper = mount(SettingsTab, { props: { target: target('T'), panel: 'ai' }, global: { plugins: [i18n] } })
  await flushPromises()
  await wrapper.get('[data-gear="execution"]').trigger('click'); await flushPromises()
  return wrapper.get('[data-test="inspector-ai-advanced"][data-for="execution"]')
}
const row = (pop: { get: VueWrapper<any>['get'] }, label: string) => pop.get(`[data-test="inspector-control-row"][data-label="${label}"]`)
/** The control area's children, by class (the one Select-like root: its first class). */
const valueParts = (r: ReturnType<typeof row>) => Array.from(r.get('.inspector-control-value').element.children).map(el => (el as HTMLElement).classList[0])

describe('card ⚙ — the card’s own time value', () => {
  it('marks it with a dot after the item name; beside the boxes only [↺]; no `이 카드만` text among the controls', async () => {
    const pop = await gear({ verify_run_sec: 900 })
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
    // a row the card takes the default for draws neither
    const shared = row(pop, '실행 제한 시간')
    expect(shared.find('[data-test="inspector-duration-own"]').exists()).toBe(false)
    expect(valueParts(shared)).toEqual(['inspector-duration'])
  })

  it('[↺] clears the card’s value: the dot and [↺] go, the default shows again', async () => {
    const pop = await gear({ verify_run_sec: 900 })
    await row(pop, '검증 1회 시간').get('[data-test="inspector-duration-reset"]').trigger('click'); await flushPromises()
    expect(http.patch.mock.calls.map(call => [call[1].field, call[1].value])).toEqual([['verify_run_sec', null]])
    const after = row(wrapper!.get('[data-test="inspector-ai-advanced"]'), '검증 1회 시간')
    expect(after.find('[data-test="inspector-duration-own"]').exists()).toBe(false)
    expect(valueParts(after)).toEqual(['inspector-duration'])
  })
})

/** The first number before `px` of one property in one rule of a style text. */
function px(source: string, selector: string, property: string): number {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const rule = source.match(new RegExp(`(?:^|\\n)\\s*${escaped}\\s*\\{([^}]*)\\}`))
  expect(rule, selector).not.toBeNull()
  const value = rule![1].match(new RegExp(`(?:^|[;\\s])${property}:\\s*([^;]+);`))
  expect(value, `${selector} ${property}`).not.toBeNull()
  return Number(value![1].trim().split(/\s+/)[0].replace('px', ''))
}

describe('card ⚙ — [number][unit ▾][↺] fits the room the window leaves the controls (no overlap)', () => {
  it('360px window − its padding/border − the 112px name column − gap ≥ number + gap + unit + gap + [↺]', () => {
    const gearWidth = Number(gearWindowSource.match(/const GEAR_WIDTH = (\d+)/)![1])
    const padX = Number(tabCss.match(/\.inspector-ai-pop\s*\{[^}]*padding:\s*\d+px\s+(\d+)px;/)![1])
    const border = px(tabCss, '.inspector-ai-pop', 'border')
    const nameColumn = Number(rowSource.match(/grid-template-columns:\s*(\d+)px minmax/)![1])
    const rowGap = px(rowSource, '.inspector-control-row', 'gap')
    const room = gearWidth - 2 * padX - 2 * border - nameColumn - rowGap
    const amount = px(durationSource, '.inspector-duration-amount', 'width')
    const boxesGap = px(durationSource, '.inspector-duration-boxes', 'gap')
    const unit = px(durationSource, '.inspector-duration-unit', 'width')
    const valueGap = px(rowSource, '.inspector-control-value', 'gap')
    const reset = px(tabCss, '.inspector-duration-reset', 'width')
    expect(tabCss).toMatch(/\.inspector-duration-reset\s*\{[^}]*box-sizing:\s*border-box/)
    const needed = amount + boxesGap + unit + valueGap + reset
    expect({ room, needed }).toEqual({ room: 212, needed: 196 })
    expect(needed).toBeLessThanOrEqual(room)
    // the dot sits after the name, not among the controls: it costs the controls nothing
    expect(tabCss).not.toMatch(/\.inspector-duration-own::before/)
  })
})
