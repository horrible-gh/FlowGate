import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import AutoSettingRow from '@/features/settings/components/AutoSettingRow.vue'
import { useAutoSettings } from '@/features/settings/components/useAutoSettings'
import { SettingSaveError } from '@/features/settings/systemRuntimeApi'

// F113 — the auto-saving line the System › AI 실행 / 연결 · 로그 / 서버 시작 설정 screens are made of.
// No save button: a number or a text is committed when the field is left (or Enter), a selection
// at once, and a value that breaks a rule is never committed.

registerAppMessages(i18n)

const HOUR = 3600
const TIME = [{ id: 'sec', label: '초', factor: 1 }, { id: 'min', label: '분', factor: 60 }, { id: 'hour', label: '시간', factor: HOUR }]

function row(props: Record<string, unknown>) {
  return mount(AutoSettingRow, {
    props: { name: 'x', label: '동시 실행 수', kind: 'number', modelValue: 4, ...props },
    global: { plugins: [i18n] },
  })
}

describe('F113 auto-saving settings line', () => {
  beforeEach(() => {
    i18n.global.locale.value = 'ko'
  })

  it('commits a number when the field is left, not while typing', async () => {
    const w = row({ min: 1, max: 8, defaultValue: 4 })
    const input = w.get('[data-testid="setting-input"]')
    await input.setValue('6')
    expect(w.emitted('commit')).toBeUndefined()
    await input.trigger('blur')
    expect(w.emitted('commit')).toEqual([[6]])
  })

  it('shows the broken rule and commits nothing above the maximum', async () => {
    const w = row({ min: 1, max: 8 })
    const input = w.get('[data-testid="setting-input"]')
    await input.setValue('12')
    expect(w.get('[data-testid="setting-problem"]').text()).toBe('8 이하로 입력하세요')
    await input.trigger('blur')
    await input.setValue('abc')
    await input.trigger('blur')
    expect(w.get('[data-testid="setting-problem"]').text()).toBe('숫자만 입력하세요')
    expect(w.emitted('commit')).toBeUndefined()
  })

  it('offers ↺ only while the value differs from its default, and naming that default', async () => {
    const w = row({ modelValue: HOUR, defaultValue: 1800, units: TIME, min: 1, max: 86400 })
    expect((w.get('[data-testid="setting-input"]').element as HTMLInputElement).value).toBe('1')
    expect((w.get('[data-testid="setting-unit"]').element as HTMLSelectElement).value).toBe('hour')
    const reset = w.get('[data-testid="setting-reset"]')
    expect(reset.attributes('title')).toBe('기본값(30분)으로 되돌리기')
    await reset.trigger('click')
    expect(w.emitted('commit')).toEqual([[1800]])
    await w.setProps({ modelValue: 1800 })
    expect(w.find('[data-testid="setting-reset"]').exists()).toBe(false)
    expect((w.get('[data-testid="setting-unit"]').element as HTMLSelectElement).value).toBe('min')
  })

  it('offers ↺ on a text line whose default is empty, and on none without a default', async () => {
    const w = row({ kind: 'text', modelValue: 'https://flowgate.example.com', defaultValue: '' })
    const reset = w.get('[data-testid="setting-reset"]')
    expect(reset.attributes('title')).toBe('기본값(비움)으로 되돌리기')
    await reset.trigger('click')
    expect(w.emitted('commit')).toEqual([['']])
    await w.setProps({ modelValue: '' })
    expect(w.find('[data-testid="setting-reset"]').exists()).toBe(false)
    // the data folder has no default to go back to
    expect(row({ kind: 'text', modelValue: '/srv/flowgate' }).find('[data-testid="setting-reset"]').exists()).toBe(false)
  })

  it('stores a typed amount in its unit and limits it in that unit', async () => {
    const w = row({ modelValue: 60, units: TIME, min: 1, max: 86400 })
    await w.get('[data-testid="setting-unit"]').setValue('hour')
    expect(w.emitted('commit')).toEqual([[HOUR]])
    await w.get('[data-testid="setting-input"]').setValue('25')
    expect(w.get('[data-testid="setting-problem"]').text()).toBe('24 이하로 입력하세요')
  })

  it('commits a selection at once and a text only when its check passes', async () => {
    const select = row({ kind: 'select', modelValue: false, defaultValue: false, options: [{ value: true, label: '켬' }, { value: false, label: '끔' }] })
    await select.get('[data-testid="setting-input"]').setValue('true')
    expect(select.emitted('commit')).toEqual([[true]])

    const check = (text: string) => (text === '' || text.startsWith('https://') ? '' : '형식 오류')
    const text = row({ kind: 'text', modelValue: '', check })
    const input = text.get('[data-testid="setting-input"]')
    await input.setValue('flowgate.example.com/api')
    await input.trigger('blur')
    expect(text.emitted('commit')).toBeUndefined()
    expect(text.get('[data-testid="setting-problem"]').text()).toBe('형식 오류')
    await input.setValue('https://flowgate.example.com')
    await input.trigger('keydown', { key: 'Enter' })
    await input.trigger('blur')
    expect(text.emitted('commit')).toEqual([['https://flowgate.example.com']])
  })
})

describe('F113 auto-save indicator', () => {
  beforeEach(() => {
    i18n.global.locale.value = 'ko'
    vi.useFakeTimers()
  })

  it('reads 저장 중 → 저장됨 → 자동 저장, and puts a refusal on its line', async () => {
    const Host = { template: '<i />', setup: () => ({ auto: useAutoSettings() }) }
    const w = mount(Host, { global: { plugins: [i18n] } })
    const auto = (w.vm as unknown as { auto: ReturnType<typeof useAutoSettings> }).auto
    expect(auto.label.value).toBe('자동 저장')

    let finish: () => void = () => {}
    const saving = auto.save('port', () => new Promise<void>((done) => { finish = done }))
    expect(auto.label.value).toBe('저장 중…')
    finish()
    expect(await saving).toBe(true)
    expect(auto.label.value).toBe('저장됨')
    vi.advanceTimersByTime(1700)
    expect(auto.label.value).toBe('자동 저장')

    const refused = await auto.save('port', () => Promise.reject(new SettingSaveError('port_in_use', 'port', {}, 422)))
    await flushPromises()
    expect(refused).toBe(false)
    expect(auto.label.value).toBe('저장 안 됨')
    expect(auto.problems.value.port).toBe('이미 쓰이고 있는 포트입니다')
    vi.useRealTimers()
  })
})
