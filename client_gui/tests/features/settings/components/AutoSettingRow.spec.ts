import { describe, expect, it } from 'vitest'
import AutoSettingRow from '@/features/settings/components/AutoSettingRow.vue'
import { mountApp } from '@testkit/mount/mountApp'

// The auto-saving line the system settings screens are made of. No save button: a number or a text is committed when
// the field is left (or Enter), a selection at once, and a value that breaks a rule is never committed.

const HOUR = 3600
const TIME = [{ id: 'sec', label: '초', factor: 1 }, { id: 'min', label: '분', factor: 60 }, { id: 'hour', label: '시간', factor: HOUR }]

async function row(props: Record<string, unknown>) {
  const { wrapper } = await mountApp(AutoSettingRow, {
    props: { name: 'x', label: '동시 실행 수', kind: 'number', modelValue: 4, ...props },
  })
  return wrapper
}

describe('auto-saving settings line', () => {
  it('commits a number when the field is left, not while typing', async () => {
    const w = await row({ min: 1, max: 8, defaultValue: 4 })
    const input = w.get('[data-testid="setting-input"]')
    await input.setValue('6')
    expect(w.emitted('commit')).toBeUndefined()
    await input.trigger('blur')
    expect(w.emitted('commit')).toEqual([[6]])
  })

  it('shows the broken rule and commits nothing above the maximum', async () => {
    const w = await row({ min: 1, max: 8 })
    const input = w.get('[data-testid="setting-input"]')
    await input.setValue('12')
    expect(w.get('[data-testid="setting-problem"]').text()).toBe('8 이하로 입력하세요')
    await input.trigger('blur')
    await input.setValue('abc')
    await input.trigger('blur')
    expect(w.get('[data-testid="setting-problem"]').text()).toBe('숫자만 입력하세요')
    expect(w.emitted('commit')).toBeUndefined()
  })

  it('offers the reset button only while the value differs from its default, and naming that default', async () => {
    const w = await row({ modelValue: HOUR, defaultValue: 1800, units: TIME, min: 1, max: 86400 })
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

  it('offers the reset button on a text line whose default is empty, and on none without a default', async () => {
    const w = await row({ kind: 'text', modelValue: 'https://flowgate.example.com', defaultValue: '' })
    const reset = w.get('[data-testid="setting-reset"]')
    expect(reset.attributes('title')).toBe('기본값(비움)으로 되돌리기')
    await reset.trigger('click')
    expect(w.emitted('commit')).toEqual([['']])
    await w.setProps({ modelValue: '' })
    expect(w.find('[data-testid="setting-reset"]').exists()).toBe(false)
    // the data folder has no default to go back to
    expect((await row({ kind: 'text', modelValue: '/srv/flowgate' })).find('[data-testid="setting-reset"]').exists()).toBe(false)
  })

  it('stores a typed amount in its unit and limits it in that unit', async () => {
    const w = await row({ modelValue: 60, units: TIME, min: 1, max: 86400 })
    await w.get('[data-testid="setting-unit"]').setValue('hour')
    expect(w.emitted('commit')).toEqual([[HOUR]])
    await w.get('[data-testid="setting-input"]').setValue('25')
    expect(w.get('[data-testid="setting-problem"]').text()).toBe('24 이하로 입력하세요')
  })

  it('commits a selection at once and a text only when its check passes', async () => {
    const select = await row({ kind: 'select', modelValue: false, defaultValue: false, options: [{ value: true, label: '켬' }, { value: false, label: '끔' }] })
    await select.get('[data-testid="setting-input"]').setValue('true')
    expect(select.emitted('commit')).toEqual([[true]])

    const check = (text: string) => (text === '' || text.startsWith('https://') ? '' : '형식 오류')
    const text = await row({ kind: 'text', modelValue: '', check })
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
