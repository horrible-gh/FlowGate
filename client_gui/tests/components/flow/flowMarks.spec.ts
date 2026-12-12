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
    const mark = wrapper.get('.flow-run-mark')
    expect(mark.classes()).toEqual(['flow-run-mark', `is-${state}`])
    expect(mark.attributes('role')).toBe('img')
    expect(mark.attributes('aria-label')).toBe(label)
    expect(mark.attributes('title')).toBe(label)
  })

  it('drops only the title with tooltip=false', async () => {
    const run = (await mountApp(FlowRunMark, { props: { state: 'running', tooltip: false } })).wrapper.get('.flow-run-mark')
    expect(run.attributes('title')).toBeUndefined()
    expect(run.attributes('aria-label')).toBeTruthy()

    const chat = (await mountApp(FlowChatMark, { props: { tooltip: false } })).wrapper.get('.flow-chat-mark')
    expect(chat.attributes('title')).toBeUndefined()
    expect(chat.attributes('aria-label')).toBe(i18n.global.t('gui.designer.center.tab_chat'))
  })

  it('draws the chat mark as the 14px bubble', async () => {
    const { wrapper } = await mountApp(FlowChatMark)

    const mark = wrapper.get('.flow-chat-mark')
    expect(mark.classes()).toContain('flow-chat-mark')
    expect(mark.attributes('title')).toBe(i18n.global.t('gui.designer.center.tab_chat'))
    expect(mark.get('svg.chat-bubble-icon').attributes('width')).toBe('14')
  })
})
