import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import FlowRunMark from '@/components/flow/FlowRunMark.vue'
import FlowChatMark from '@/components/flow/FlowChatMark.vue'
import { mountApp } from '@testkit/mount/mountApp'

describe('FlowRunMark and FlowChatMark', () => {
  it.each(['running', 'paused', 'stopping'] as const)('names the %s run mark by its state in role, label and title', async (state) => {
    const { wrapper } = await mountApp(FlowRunMark, { props: { state } })

    const label = i18n.global.t(`gui.designer.center.tab_run.${state}`)
    expect(label).not.toContain('gui.')
    expect(wrapper.classes()).toEqual(['flow-run-mark', `is-${state}`])
    expect(wrapper.attributes('role')).toBe('img')
    expect(wrapper.attributes('aria-label')).toBe(label)
    expect(wrapper.attributes('title')).toBe(label)
  })

  it('drops only the title with tooltip=false', async () => {
    const run = (await mountApp(FlowRunMark, { props: { state: 'running', tooltip: false } })).wrapper
    expect(run.attributes('title')).toBeUndefined()
    expect(run.attributes('aria-label')).toBeTruthy()

    const chat = (await mountApp(FlowChatMark, { props: { tooltip: false } })).wrapper
    expect(chat.attributes('title')).toBeUndefined()
    expect(chat.attributes('aria-label')).toBe(i18n.global.t('gui.designer.center.tab_chat'))
  })

  it('draws the chat mark as the 14px bubble', async () => {
    const { wrapper } = await mountApp(FlowChatMark)

    expect(wrapper.classes()).toContain('flow-chat-mark')
    expect(wrapper.attributes('title')).toBe(i18n.global.t('gui.designer.center.tab_chat'))
    expect(wrapper.get('svg.chat-bubble-icon').attributes('width')).toBe('14')
  })
})
