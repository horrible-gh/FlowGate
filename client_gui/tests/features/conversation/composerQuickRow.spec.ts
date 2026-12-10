import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { apiFake } from '@testkit/network/apiFake'
import { forbidden } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { mountApp } from '@testkit/mount/mountApp'
import { serveComposerReplies } from '@testkit/seed/features/conversation/composerReplies'
import { DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import ConversationComposer from '@/features/conversation/ConversationComposer.vue'
import { draftUserId } from '@/features/conversation/drafts'
import type { QuickMessage } from '@/features/conversation/quickMessages/api'
import { buildOutgoingText, loadStickyIds } from '@/features/conversation/quickMessages/useQuickMessages'
import { quickBlock as block } from '@/features/conversation/quickMessages/quickMarkup'

// flowgate.v02test.0072 card 2: the quick message row above the chat input. Off = grey; on = red (계속, sticky) or
// blue (1회, once); a send carries the typed text + the on quick messages in row order; sticky survives F5 (browser
// storage per user and project); once turns off after an accepted send; a failed load hides the row and adds nothing.
const PROJECT = 'p'
const FLOW = 'p.m.0001'
const CHAT = 'p.m.0001.0002-CH'

const qm = (id: number, title: string, message: string, kind: 'sticky' | 'once', sortOrder = id): QuickMessage =>
  ({ id, title, message, kind, sortOrder })
const LIST = [qm(1, '근거', '근거를 붙여 주세요.', 'sticky'), qm(2, '짧게', '짧게 답해 주세요.', 'once'), qm(3, '표로', '표로 정리해 주세요.', 'once')]

async function mountComposer(props: Record<string, unknown> = {}): Promise<VueWrapper> {
  const { wrapper } = await mountApp(ConversationComposer, {
    props: {
      chatId: CHAT,
      projectId: PROJECT,
      groupId: FLOW,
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
      copyingMention: false,
      manualCopyText: null,
      onSend: vi.fn(async () => true),
      ...props,
    },
    stubs: { ComposerModelPicker: true, ComposerSourceModes: true, ComposerSettings: true, ComposerToolsMenu: true },
  })
  return wrapper
}

const buttons = (w: VueWrapper) => w.findAll('[data-test="conv-quick-btn"]')
const send = (w: VueWrapper) => w.get('[data-test="conv-send"]')
const type = async (w: VueWrapper, text: string) => { await w.get('[data-test="conv-input"]').setValue(text) }
const listRequests = () => apiFake.requests.filter((r) => r.method === 'GET' && r.path === `/api/v1/projects/${PROJECT}/messages`)
const rowReady = (w: VueWrapper, count = LIST.length) => waitUntil(() => buttons(w).length === count)

beforeEach(() => {
  serveComposerReplies(LIST)
})

describe('the row in the composer', () => {
  it('shows grey buttons (no kind shown) and turns them red (continue) / blue (once) when pressed, with the kind on hover', async () => {
    const w = await mountComposer()
    await rowReady(w)
    expect(apiFake.sequence()).toContain(`GET /api/v1/projects/${PROJECT}/messages`)
    const row = buttons(w)
    expect(row.map((b) => b.text())).toEqual(['근거', '짧게', '표로'])
    for (const b of row) {
      expect(b.attributes('data-state')).toBe('off')
      expect(b.classes()).not.toContain('is-on-sticky')
      expect(b.classes()).not.toContain('is-on-once')
    }
    expect(row[0].attributes('title')).toBe('[빨강 · 계속] 근거를 붙여 주세요.')
    expect(row[1].attributes('title')).toBe('[파랑 · 1회] 짧게 답해 주세요.')
    await row[0].trigger('click')
    await row[1].trigger('click')
    expect(buttons(w)[0].classes()).toContain('is-on-sticky')
    expect(buttons(w)[1].classes()).toContain('is-on-once')
    expect(buttons(w)[0].attributes('aria-pressed')).toBe('true')
  })

  it('sends the message + the on quick messages in row order; once turns off, sticky stays on', async () => {
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    await rowReady(w)
    await buttons(w)[2].trigger('click')
    await buttons(w)[0].trigger('click')
    await type(w, '요약해 줘')
    await w.get('[data-test="conv-composer"]').trigger('submit')
    await settle(3)
    expect(onSend).toHaveBeenCalledTimes(1)
    expect(onSend.mock.calls[0][0]).toBe(`요약해 줘\
\
${block(LIST[0])}\
\
${block(LIST[2])}`)
    expect((w.get('[data-test="conv-input"]').element as HTMLTextAreaElement).value).toBe('')
    expect(buttons(w)[0].attributes('data-state')).toBe('on')
    expect(buttons(w)[2].attributes('data-state')).toBe('off')
  })

  it('an empty input can be sent when a quick message is on', async () => {
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    await rowReady(w)
    expect(send(w).attributes('disabled')).toBeDefined()
    await buttons(w)[1].trigger('click')
    expect(send(w).attributes('disabled')).toBeUndefined()
    await w.get('[data-test="conv-input"]').trigger('keydown', { key: 'Enter' })
    await settle(3)
    expect(onSend.mock.calls[0][0]).toBe(block(LIST[1]))
    expect(buttons(w)[1].attributes('data-state')).toBe('off')
  })

  it('a send that fails keeps the once button on and the typed text in the input', async () => {
    const onSend = vi.fn(async () => false)
    const w = await mountComposer({ onSend })
    await rowReady(w)
    await buttons(w)[1].trigger('click')
    await type(w, '질문')
    await w.get('[data-test="conv-composer"]').trigger('submit')
    await settle(3)
    expect(onSend.mock.calls[0][0]).toBe(`질문\
\
${block(LIST[1])}`)
    expect(buttons(w)[1].attributes('data-state')).toBe('on')
    expect((w.get('[data-test="conv-input"]').element as HTMLTextAreaElement).value).toBe('질문')
  })

  it('keeps a sticky button on after a remount (F5)', async () => {
    const first = await mountComposer()
    await rowReady(first)
    await buttons(first)[0].trigger('click')
    first.unmount()
    const again = await mountComposer()
    await rowReady(again)
    expect(buttons(again)[0].attributes('data-state')).toBe('on')
    expect(loadStickyIds(draftUserId(), PROJECT)).toEqual([1])
  })

  it('Alt+1..9 in the input toggles the 1st..9th button', async () => {
    const w = await mountComposer()
    await rowReady(w)
    const input = w.get('[data-test="conv-input"]')
    await input.trigger('keydown', { key: '2', code: 'Digit2', altKey: true })
    expect(buttons(w)[1].attributes('data-state')).toBe('on')
    await input.trigger('keydown', { key: '2', code: 'Digit2', altKey: true })
    expect(buttons(w)[1].attributes('data-state')).toBe('off')
    await input.trigger('keydown', { key: '9', code: 'Digit9', altKey: true })
    expect(buttons(w).every((b) => b.attributes('data-state') === 'off')).toBe(true)
  })

  it('a failed load (or no read permission) hides the row and sends the text alone, keeping the stored sticky state', async () => {
    localStorage.setItem(`flowgate.user.${draftUserId()}.chat.quick-messages.${PROJECT}.sticky`, JSON.stringify([1]))
    serveComposerReplies(LIST, { list: forbidden() })
    const onSend = vi.fn(async () => true)
    const w = await mountComposer({ onSend })
    await waitUntil(() => listRequests().length > 0)
    await settle(3)
    expect(w.find('[data-test="conv-quick-row"]').exists()).toBe(false)
    await type(w, '그냥 메시지')
    await w.get('[data-test="conv-composer"]').trigger('submit')
    await settle(3)
    expect(onSend.mock.calls[0][0]).toBe('그냥 메시지')
    expect(loadStickyIds(draftUserId(), PROJECT)).toEqual([1])
  })

  it('shows the empty-list text when the project has none', async () => {
    serveComposerReplies([])
    const w = await mountComposer()
    await waitUntil(() => w.find('[data-test="conv-quick-empty"]').exists())
    expect(w.get('[data-test="conv-quick-row"]').exists()).toBe(true)
    expect(w.get('[data-test="conv-quick-empty"]').text()).toBe('등록된 퀵메시지가 없습니다')
  })
})
