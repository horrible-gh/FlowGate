import { describe, expect, it } from 'vitest'
import InspectorRunSettings from '@/features/designer/inspector/parts/InspectorRunSettings.vue'
import { mountApp } from '@testkit/mount/mountApp'

const FIELDS = {
  run_ai: { value: 'p1', options: [{ value: 'p1', label: 'Claude Sonnet 5' }, { value: 'p2', label: 'Claude Opus 5' }] },
  review_ai: { value: 'p2', options: [{ value: 'p1', label: 'Claude Sonnet 5' }, { value: 'p2', label: 'Claude Opus 5' }] },
  review_count: { value: '2', options: [{ value: '1', label: '1회' }, { value: '2', label: '2회' }] },
}

const mountSettings = async (props: Record<string, unknown>) => (await mountApp(InspectorRunSettings, { props: { fields: FIELDS, ...props } })).wrapper

describe('InspectorRunSettings', () => {
  it('shows the four base fields and keeps a field that is not given there, disabled and empty', async () => {
    const w = await mountSettings({})
    expect(w.get('[data-test="inspector-block-title"]').text()).toBe('실행 설정')
    expect(w.findAll('[data-test="inspector-control-row"]').map((row) => row.attributes('data-label'))).toEqual(['실행 AI', '재시작', '검수 AI', '검수 횟수'])
    expect((w.get('[data-test="inspector-run-settings-run_ai"]').element as HTMLSelectElement).value).toBe('p1')
    const restart = w.get('[data-test="inspector-run-settings-restart"]')
    expect(restart.attributes('disabled')).toBeDefined()
    expect(restart.text()).toContain('—')
    expect(w.find('[data-test="inspector-run-settings-advanced-panel"]').exists()).toBe(false)
  })

  it('emits update:field on a change and opens the two advanced fields from the advanced button', async () => {
    const w = await mountSettings({ advancedOpen: false })
    await w.get('[data-test="inspector-run-settings-review_count"]').setValue('1')
    expect(w.emitted('update:field')).toEqual([['review_count', '1']])
    await w.get('[data-test="inspector-run-settings-advanced"]').trigger('click')
    expect(w.emitted('update:advancedOpen')).toEqual([[true]])
    await w.setProps({ advancedOpen: true })
    expect(w.get('[data-test="inspector-run-settings"]').attributes('data-advanced')).toBe('open')
    expect(w.findAll('[data-test="inspector-run-settings-advanced-panel"] [data-test="inspector-control-row"]').map((row) => row.attributes('data-label'))).toEqual([
      '실행 제한 시간',
      '검수 기준',
    ])
  })

  it('disables every field and the advanced button when locked', async () => {
    const w = await mountSettings({ locked: true })
    for (const select of w.findAll('select')) expect(select.attributes('disabled')).toBeDefined()
    expect(w.get('[data-test="inspector-run-settings-advanced"]').attributes('disabled')).toBeDefined()
    expect(w.get('[data-test="inspector-run-settings"]').classes()).toContain('is-locked')
  })
})
