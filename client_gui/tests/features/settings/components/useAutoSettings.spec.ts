import { defineComponent, h } from 'vue'
import { describe, expect, it } from 'vitest'
import { useAutoSettings } from '@/features/settings/components/useAutoSettings'
import { SettingSaveError } from '@/features/settings/systemRuntimeApi'
import { mountApp } from '@testkit/mount/mountApp'
import { deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

// The auto-save indicator of the auto-saving system settings screens, and the refusal shown on a line.

describe('auto-save indicator', () => {
  it('reads saving, saved and the idle label, and puts a refusal on its line', async () => {
    const clock = fakeClock()
    let auto!: ReturnType<typeof useAutoSettings>
    const Host = defineComponent({
      setup() {
        auto = useAutoSettings()
        return () => h('div', [h('i', { 'data-testid': 'label' }, auto.label.value), h('b', { 'data-testid': 'port' }, auto.problems.value.port ?? '')])
      },
    })
    const { wrapper } = await mountApp(Host)
    const label = () => wrapper.get('[data-testid="label"]').text()
    expect(label()).toBe('자동 저장')

    const gate = deferred()
    const saving = auto.save('port', () => gate.promise)
    await settle()
    expect(label()).toBe('저장 중…')
    gate.resolve()
    expect(await saving).toBe(true)
    await settle()
    expect(label()).toBe('저장됨')
    await clock.advance(1700)
    await settle()
    expect(label()).toBe('자동 저장')

    const refused = await auto.save('port', () => Promise.reject(new SettingSaveError('port_in_use', 'port', {}, 422)))
    await settle()
    expect(refused).toBe(false)
    expect(label()).toBe('저장 안 됨')
    expect(auto.problems.value.port).toBe('이미 쓰이고 있는 포트입니다')
    expect(wrapper.get('[data-testid="port"]').text()).toBe('이미 쓰이고 있는 포트입니다')
  })
})
