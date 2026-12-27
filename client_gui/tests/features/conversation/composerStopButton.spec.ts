import { describe, expect, it } from 'vitest'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import ConversationComposer from '@/features/conversation/ConversationComposer.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { serveComposerReplies } from '@testkit/seed/features/conversation/composerReplies'

const A = 'p.m.0001.0002-CH'

function mountComposer(stopState: 'none' | 'available' | 'requested') {
  serveComposerReplies()
  return mountApp(ConversationComposer, {
    props: {
      chatId: A,
      disabled: false,
      settings: DEFAULT_CHAT_SETTINGS,
      savingSettings: false,
      pendingSourceMode: null,
      providers: [],
      selectedProviderId: '',
      providersStatus: 'ready',
      hasProviders: false,
      sending: stopState !== 'none',
      running: false,
      runStarting: false,
      cancelling: false,
      stopState,
      copyingMention: false,
      manualCopyText: null,
      onSend: async () => true,
    },
    stubs: { ComposerModelPicker: true, ComposerSourceModes: true, ComposerSettings: true, ComposerToolsMenu: true },
  })
}

describe('composer stop button', () => {
  it('a stop that can be pressed stays the red ■', async () => {
    const { wrapper } = await mountComposer('available')
    const button = wrapper.get('[data-test="conv-send"]')
    expect(button.classes()).toContain('is-stop')
    expect(button.classes()).not.toContain('is-stopping')
    expect(button.text()).toBe('■')
    expect(button.attributes('disabled')).toBeUndefined()
    expect(button.attributes('aria-label')).toBe('AI 호출 중지')
  })

  it('a click that stops never submits the form, a click that sends does', async () => {
    const click = (button: Element) => button.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }))
    const stopping = await mountComposer('available')
    expect(click(stopping.wrapper.get('[data-test="conv-send"]').element)).toBe(false)
    expect(stopping.wrapper.emitted('stop')).toHaveLength(1)

    const sending = await mountComposer('none')
    expect(click(sending.wrapper.get('[data-test="conv-send"]').element)).toBe(true)
    expect(sending.wrapper.emitted('stop')).toBeUndefined()
  })

  it('a stop under way is a ring, not ■, and cannot be pressed again', async () => {
    const { wrapper } = await mountComposer('requested')
    const button = wrapper.get('[data-test="conv-send"]')
    expect(button.classes()).toContain('is-stopping')
    expect(button.text()).not.toContain('■')
    expect(wrapper.find('[data-test="conv-send-stopping"] .conv-send-ring').exists()).toBe(true)
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.attributes('aria-label')).toBe('중지하는 중')
    expect(button.attributes('title')).toBe('중지하는 중')
  })

  it('no stop: the send button (➤) without either class', async () => {
    const { wrapper } = await mountComposer('none')
    const button = wrapper.get('[data-test="conv-send"]')
    expect(button.classes()).not.toContain('is-stop')
    expect(button.classes()).not.toContain('is-stopping')
    expect(button.text()).toBe('➤')
    expect(wrapper.find('[data-test="conv-send-stopping"]').exists()).toBe(false)
  })
})
