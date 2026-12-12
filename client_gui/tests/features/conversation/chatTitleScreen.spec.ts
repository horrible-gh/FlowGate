import { describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { ConversationPanel } from '@/features/conversation'
import { mountApp } from '@testkit/mount/mountApp'
import { servePanelRoutes } from '@testkit/seed/features/conversation/panelMount'
import { type ConversationFakeData, conversationTurn, createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { settle } from '@testkit/time/settle'

const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0003-CH'
type Fake = ReturnType<typeof createConversationSourceFake>

function fixture(): Fake {
  const init: Partial<ConversationFakeData> = {
    chats: [
      { id: A, title: 'New chat', updatedAt: null, autoTitle: { state: 'owed', provisionalTitle: 'New chat' } },
      { id: B, title: 'Other chat', updatedAt: null },
    ],
    turns: {
      [A]: [
        conversationTurn(1, 'user', 'synthetic title input', null, { sourceRunId: null }),
        conversationTurn(2, 'ai', 'saved reply', null, { sourceRunId: 'r1' }),
      ],
    },
    activities: {
      [A]: [{
        kind: 'command', id: 'isolated-command', runId: 'r1', createdAt: null, command: 'fixture only', state: 'succeeded', exitCode: 0,
        anchor: { seq: 2, position: 'before', state: 'reply' },
      }],
    },
  }
  return createConversationSourceFake(init)
}

const snapshot = (fake: Fake) => JSON.stringify({ turns: fake.data.turns, activities: fake.data.activities })
const countOf = (fake: Fake, method: string) => fake.calls.filter((call) => call.method === method).length

async function openPanel(fake: Fake): Promise<VueWrapper> {
  servePanelRoutes()
  return (await mountApp(ConversationPanel, { props: { projectId: 'p', groupId: 'p.m.0001', source: fake.source } })).wrapper
}

async function pickChat(wrapper: VueWrapper, id: string) {
  await wrapper.get('[data-test=conv-list-btn]').trigger('click')
  await settle()
  await wrapper.get(`[data-chat-id="${id}"]`).trigger('click')
  await settle()
}

async function listRow(wrapper: VueWrapper, id: string) {
  await wrapper.get('[data-test=conv-list-btn]').trigger('click')
  await settle()
  const row = wrapper.get(`[data-chat-id="${id}"] .conv-list-name`)
  const text = row.text()
  const selected = wrapper.get(`[data-chat-id="${id}"]`).attributes('aria-selected')
  await wrapper.get('[data-test=conv-list-btn]').trigger('click')
  await settle()
  return { text, selected }
}

async function renameActive(wrapper: VueWrapper, title: string) {
  const input = wrapper.get('[data-test=conv-title-input]')
  await input.setValue(title)
  await input.trigger('blur')
  await settle()
}

describe('chat title on the real panel', () => {
  it('stored title, list, header and new-session remount agree without changing turns/commands', async () => {
    const fake = fixture()
    const before = snapshot(fake)
    let wrapper = await openPanel(fake)
    await settle(2)
    const title = fake.data.chats[0].title
    expect(title).toBe('AI: synthetic title input')
    expect((wrapper.get('[data-test=conv-title-input]').element as HTMLInputElement).value).toBe(title)
    expect((await listRow(wrapper, A)).text).toBe(title)
    await pickChat(wrapper, B)
    await pickChat(wrapper, A)
    expect((wrapper.get('[data-test=conv-title-input]').element as HTMLInputElement).value).toBe(title)
    wrapper.unmount()
    wrapper = await openPanel(fake)
    await settle(2)
    expect((wrapper.get('[data-test=conv-title-input]').element as HTMLInputElement).value).toBe(title)
    expect((await listRow(wrapper, A)).text).toBe(title)
    expect(countOf(fake, 'autoTitleChat')).toBe(1)
    expect(countOf(fake, 'postTurn')).toBe(0)
    expect(countOf(fake, 'startChatRun')).toBe(0)
    expect(snapshot(fake)).toBe(before)
  })

  it('late title updates its list row while another chat stays active', async () => {
    const fake = fixture()
    let finish!: () => void
    fake.once('autoTitleChat', () => new Promise((resolve) => {
      finish = () => resolve({ id: A, title: 'AI: synthetic title input', updatedAt: null })
    }))
    const wrapper = await openPanel(fake)
    await settle(2)
    await pickChat(wrapper, B)
    finish(); await settle(2)
    expect((wrapper.get('[data-test=conv-title-input]').element as HTMLInputElement).value).toBe('Other chat')
    expect((await listRow(wrapper, A)).text).toBe('AI: synthetic title input')
    expect((await listRow(wrapper, B)).selected).toBe('true')
  })

  it('manual rename after server success but before response remains in header/list', async () => {
    const fake = fixture()
    let finish!: () => void
    fake.once('autoTitleChat', async () => {
      fake.data.chats[0].autoTitle = { state: 'done', provisionalTitle: 'New chat' }
      fake.data.chats[0].title = 'AI: synthetic title input'
      return new Promise((resolve) => {
        finish = () => resolve({ id: A, title: 'AI: synthetic title input', updatedAt: null })
      })
    })
    const wrapper = await openPanel(fake)
    await settle(2)
    await renameActive(wrapper, 'Manual winner')
    await renameActive(wrapper, 'New chat')
    finish(); await settle(2)
    expect(fake.data.chats[0].autoTitle?.state).toBe('manual')
    expect((wrapper.get('[data-test=conv-title-input]').element as HTMLInputElement).value).toBe('New chat')
    expect((await listRow(wrapper, A)).text).toBe('New chat')
  })
})
