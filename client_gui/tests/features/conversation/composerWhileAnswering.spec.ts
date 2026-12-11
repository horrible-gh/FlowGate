import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import ConversationComposer from '@/features/conversation/ConversationComposer.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { serveComposerReplies } from '@testkit/seed/features/conversation/composerReplies'
import { settle } from '@testkit/time/settle'

// The composer while the chat's AI answers: the send button turns into the stop button only while the text is empty.
async function mountComposer(onSend = vi.fn(async () => true)) {
  serveComposerReplies()
  const { wrapper } = await mountApp(ConversationComposer, {
    props: {
      chatId: 'p.m.0001.0002-CH-composer',
      disabled: false,
      settings: DEFAULT_CHAT_SETTINGS,
      savingSettings: false,
      pendingSourceMode: null,
      providers: [],
      selectedProviderId: '',
      providersStatus: 'ready',
      hasProviders: false,
      sending: false,
      running: true,
      runStarting: false,
      cancelling: false,
      stopState: 'available',
      copyingMention: false,
      manualCopyText: null,
      onSend,
    },
    stubs: { ComposerModelPicker: true, ComposerSourceModes: true, ComposerSettings: true, ComposerToolsMenu: true },
  })
  return { wrapper, onSend }
}

describe('the composer while the AI answers', () => {
  it('an empty input keeps the single stop button', async () => {
    const { wrapper } = await mountComposer()
    expect(wrapper.get('[data-test="conv-send"]').classes()).toContain('is-stop')
    expect(wrapper.find('[data-test="conv-stop"]').exists()).toBe(false)
  })

  it('typed text turns the button into send and puts the stop beside it; Enter sends', async () => {
    const { wrapper, onSend } = await mountComposer()
    const input = wrapper.get('[data-test="conv-input"]')
    expect(input.attributes('disabled')).toBeUndefined()
    await input.setValue('while you answer')
    const send = wrapper.get('[data-test="conv-send"]')
    expect(send.classes()).not.toContain('is-stop')
    expect(send.attributes('type')).toBe('submit')
    expect(send.attributes('aria-label')).toBe('전송')
    const stop = wrapper.get('[data-test="conv-stop"]')
    expect(stop.attributes('aria-label')).toBe('AI 호출 중지')
    await stop.trigger('click')
    expect(wrapper.emitted('stop')).toHaveLength(1)

    await input.trigger('keydown', { key: 'Enter' })
    await settle(6)
    expect(onSend).toHaveBeenCalledTimes(1)
    expect(onSend.mock.calls[0][0]).toBe('while you answer')
  })
})
