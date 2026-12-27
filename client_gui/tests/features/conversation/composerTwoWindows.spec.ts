import { afterEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import ConversationComposer from '@/features/conversation/ConversationComposer.vue'
import { draftKey } from '@/features/conversation/drafts'
import { mountApp } from '@testkit/mount/mountApp'
import { serveComposerReplies } from '@testkit/seed/features/conversation/composerReplies'
import { settle } from '@testkit/time/settle'

// Two windows on one chat share the stored draft of that chat, so each finds the other's text in the store.
const CHAT = 'p.m.0001.0002-CH-windows'
const stored = () => localStorage.getItem(draftKey(CHAT))

afterEach(() => localStorage.clear())

async function openWindow() {
  const answers: Array<(accepted: boolean) => void> = []
  const onSend = vi.fn(() => new Promise<boolean>((resolve) => { answers.push(resolve) }))
  const { wrapper } = await mountApp(ConversationComposer, {
    props: {
      chatId: CHAT,
      disabled: false,
      settings: DEFAULT_CHAT_SETTINGS,
      savingSettings: false,
      pendingSourceMode: null,
      providers: [],
      selectedProviderId: '',
      providersStatus: 'ready',
      hasProviders: false,
      sending: false,
      running: false,
      runStarting: false,
      cancelling: false,
      stopState: 'available',
      copyingMention: false,
      manualCopyText: null,
      onSend,
    },
    stubs: { ComposerModelPicker: true, ComposerSourceModes: true, ComposerSettings: true, ComposerToolsMenu: true },
  })
  const input = wrapper.get<HTMLTextAreaElement>('[data-test="conv-input"]')
  return {
    onSend,
    show: (chatId: string) => wrapper.setProps({ chatId }),
    type: (text: string) => input.setValue(text),
    text: () => input.element.value,
    async send() {
      await input.trigger('keydown', { key: 'Enter' })
      await settle(3)
    },
    async answer(accepted: boolean) {
      answers.shift()!(accepted)
      await settle(3)
    },
  }
}

async function twoWindows() {
  serveComposerReplies()
  return [await openWindow(), await openWindow()] as const
}

describe('two windows sending in one chat', () => {
  it.each([['different texts', 'from one', 'from two'], ['the same text', 'hello', 'hello']])(
    'both inputs are empty once the server accepted %s sent at the same time', async (_case, first, second) => {
      const [one, two] = await twoWindows()
      await one.type(first)
      await two.type(second)
      await one.send()
      await two.send()
      expect([one.onSend.mock.calls.length, two.onSend.mock.calls.length]).toEqual([1, 1])

      await one.answer(true)
      await two.answer(true)

      expect([one.text(), two.text()]).toEqual(['', ''])
      expect(stored()).toBeNull()
    })

  it('an accepted send leaves the text another window is writing in the store', async () => {
    const [one, two] = await twoWindows()
    await one.type('from one')
    await one.send()
    await two.type('still writing')

    await one.answer(true)

    expect([one.text(), two.text()]).toEqual(['', 'still writing'])
    expect(stored()).toBe('still writing')
  })

  it('an accepted send leaves the same text another window typed meanwhile in the store', async () => {
    const [one, two] = await twoWindows()
    await one.type('hello')
    await one.send()
    await two.type('hello')

    await one.answer(true)

    expect([one.text(), two.text()]).toEqual(['', 'hello'])
    expect(stored()).toBe('hello')
    expect((await openWindow()).text()).toBe('hello')
  })

  it.each([['other text', 'still writing'], ['the same text', 'hello']])(
    'a send leaves %s another window typed last before it in the store', async (_case, unsent) => {
      const [one, two] = await twoWindows()
      await one.type('hello')
      await two.type(unsent)

      await one.send()
      await one.answer(true)

      expect([one.text(), two.text()]).toEqual(['', unsent])
      expect(stored()).toBe(unsent)
    })

  it('a window that left the chat and came back during its send leaves the same text of another window', async () => {
    const [one, two] = await twoWindows()
    await one.type('hello')
    await one.send()
    await two.type('hello')
    await one.show(`${CHAT}-other`)
    await one.show(CHAT)

    await one.answer(true)

    expect([one.text(), two.text()]).toEqual(['', 'hello'])
    expect(stored()).toBe('hello')
  })

  it('a stored draft sent from a window opened later is not left to be sent again', async () => {
    const [one] = await twoWindows()
    await one.type('hello')
    const later = await openWindow()
    await later.send()
    await later.answer(true)

    expect(later.text()).toBe('')
    expect(stored()).toBeNull()
  })

  it('text typed while the send was under way stays', async () => {
    const [one, two] = await twoWindows()
    await one.type('from one')
    await one.send()
    await two.type('from two')
    await two.send()
    await one.type('from one, and more')

    await one.answer(true)
    await two.answer(true)

    expect([one.text(), two.text()]).toEqual(['from one, and more', ''])
    expect(stored()).toBe('from one, and more')
  })

  it('a send the server did not accept keeps its text', async () => {
    const [one, two] = await twoWindows()
    await one.type('from one')
    await two.type('from two')
    await one.send()
    await two.send()

    await one.answer(false)
    await two.answer(true)

    expect([one.text(), two.text()]).toEqual(['from one', ''])
  })
})
