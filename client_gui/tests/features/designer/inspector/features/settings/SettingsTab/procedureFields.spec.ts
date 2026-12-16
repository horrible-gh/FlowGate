import { defineComponent, h } from 'vue'
import { describe, expect, it } from 'vitest'
import SettingsTab from '@/features/designer/inspector/features/settings/SettingsTab.vue'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { target } from '@testkit/seed/features/ai/roleReplies'
import { mountAiTab, prepareAiTab } from '@testkit/seed/features/designer/inspector/features/settings/aiTabServer'
import { settle } from '@testkit/time/settle'

describe('SettingsTab procedure fields', () => {
  it.each(['run', 'test', 'plan'] as const)('a %s card draws its procedure fields only: no run settings, no AI rows and no write', async (kind) => {
    const { wrapper, server } = await mountAiTab({ kind, panel: 'settings' })
    expect(wrapper.get('[data-test="inspector-settings"]').attributes('data-kind')).toBe(kind)
    expect(wrapper.find('[data-test="inspector-run-settings"]').exists()).toBe(false)
    expect(wrapper.find('[data-role]').exists()).toBe(false)
    expect(wrapper.find('[data-test="settings-instruction"]').exists()).toBe(kind !== 'plan')
    expect(wrapper.find('[data-test="settings-result-check"]').exists()).toBe(kind === 'test')
    expect(wrapper.find('[data-test="settings-pre-instruction-switch"]').exists()).toBe(kind === 'plan')
    expect(server.writes()).toHaveLength(0)
  })

  it('moving between the two panels of a card writes nothing and never reads the account roles', async () => {
    const server = prepareAiTab()
    // The Frame draws one component per tab, so a panel change is a new tab component for the same card.
    const Host = defineComponent({
      props: { current: { type: Object, required: true }, panel: { type: String, required: true } },
      setup: (props) => () => h(SettingsTab, { target: props.current as InspectorTarget, panel: props.panel as 'ai' | 'settings', key: props.panel }),
    })
    const { wrapper } = await mountApp(Host, { props: { current: target(), panel: 'settings' }, stubs: { teleport: true } })
    await settle(2)
    expect(wrapper.find('[data-test="settings-instruction"]').exists()).toBe(true)
    await wrapper.setProps({ panel: 'ai' })
    await settle(2)
    expect(wrapper.find('[data-role]').exists()).toBe(true)
    await wrapper.setProps({ panel: 'settings' })
    await settle(2)
    expect(wrapper.find('[data-test="settings-instruction"]').exists()).toBe(true)
    expect(server.writes()).toHaveLength(0)
    expect(apiFake.requests.some((request) => request.path === '/api/v1/me/ai-roles')).toBe(false)
  })
})
