import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { apiFake, type Hold } from '@testkit/network/apiFake'
import { PROJECT_ACTIONS, grantProject, resetCapabilities, serveSeededUserRefresh, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { mountPanel } from '@testkit/seed/features/conversation/panelMount'
import type { ConversationSource } from '@/features/conversation/conversationSource'

// the chat input is a card edit entry point. Posting, editing and deleting a message are the
// server's `project.document.update` (documents/routers/conversation_turns.py), so a person that answer refuses sees the
// input, send and the message menus off, with the server's sentence, and a stale click sends nothing.
const A = 'p.m.0001.0002-CH'
const CAPABILITIES = 'GET /api/v1/projects/:id/capabilities'
const VIEWER = { 'project.document.update': { reason: 'role_limit', minimum_role: 'role_developer' } }

beforeEach(() => {
  setCurrentUser({ username: 'tester', email: null, isAdmin: false })
  serveSeededUserRefresh()
})
afterEach(() => {
  setCurrentUser(null)
  resetCapabilities()
})

/** The panel for a person with `role`: its block is the store's answer and the server's answer; `held` keeps the answer back. */
async function mountAs(role: string, refused: Record<string, { reason: string; minimum_role?: string }> = {}, held?: Hold) {
  const turns = {
    [A]: [
      conversationTurn(1, 'user', '조사해 줘', null, { participantKey: 'u:me', messageVersion: 1 }),
      conversationTurn(2, 'ai', '확인했습니다'),
    ],
  }
  return mountPanel({ chats: [{ id: A, title: '조사', updatedAt: '2026-10-06T08:00:00Z' }], turns }, {}, {
    listProviders: async () => ({ providers: [{ id: 'opus', name: 'Opus' }], defaultProviderId: 'opus' }),
    // The page names which participant is the signed-in person: only their own messages have the edit / delete menu.
    fetchTurns: (async (chatId: string) => ({
      turns: turns[chatId as keyof typeof turns].map((t) => ({ ...t })),
      participants: [], myReadSeq: null, headSeq: 2, nextAfterSeq: null, prevBeforeSeq: null, myParticipantKey: 'u:me',
    })) as ConversationSource['fetchTurns'],
  }, () => {
    if (held) {
      apiFake.on(CAPABILITIES, held.reply)
      return
    }
    grantProject('p', role, refused)
    apiFake.on(CAPABILITIES, apiFake.ok({ capabilities: wireBlock(PROJECT_ACTIONS, role, refused) }))
  })
}

const callsOf = (panel: Awaited<ReturnType<typeof mountAs>>, method: string) => panel.calls.filter((call) => call.method === method)

describe('chat input vs project.document.update', () => {
  it('a viewer: input and send are off, one line gives the server\'s reason, nothing is sent', async () => {
    const panel = await mountAs('role_viewer', VIEWER)
    const input = panel.find('conv-input')
    expect((input.element as HTMLTextAreaElement).disabled).toBe(true)
    expect((panel.find('conv-send').element as HTMLButtonElement).disabled).toBe(true)
    const note = panel.find('conv-permission-note')
    expect(note.exists()).toBe(true)
    expect(note.text()).toContain('보기 전용')
    expect(note.text()).toContain('개발자')
    // A stale click on send reaches nothing.
    await panel.find('conv-send').trigger('click')
    await settle(3)
    expect(callsOf(panel, 'postTurn')).toHaveLength(0)
    expect(callsOf(panel, 'startChatRun')).toHaveLength(0)
  })

  it('the edit / delete menu of the person\'s own message is off for a viewer and on for a developer', async () => {
    const developer = await mountAs('role_developer')
    expect(developer.find('tl-more').exists()).toBe(true)
    developer.wrapper.unmount()
    const viewer = await mountAs('role_viewer', VIEWER)
    expect(viewer.find('tl-more').exists()).toBe(false)
  })

  it('a developer: input and send work, a message is posted, and there is no note', async () => {
    const panel = await mountAs('role_developer')
    expect((panel.find('conv-input').element as HTMLTextAreaElement).disabled).toBe(false)
    expect(panel.find('conv-permission-note').exists()).toBe(false)
    await panel.find('conv-input').setValue('안녕')
    expect((panel.find('conv-send').element as HTMLButtonElement).disabled).toBe(false)
    await panel.find('conv-send').trigger('click')
    await settle(3)
    expect(callsOf(panel, 'postTurn')).toHaveLength(1)
  })

  it('no answer yet changes nothing; a later "no" turns the input off and a later "yes" turns it on', async () => {
    const held = apiFake.hold()
    const panel = await mountAs('role_developer', {}, held)
    expect((panel.find('conv-input').element as HTMLTextAreaElement).disabled).toBe(false)
    grantProject('p', 'role_viewer', VIEWER)
    await settle(2)
    expect((panel.find('conv-input').element as HTMLTextAreaElement).disabled).toBe(true)
    grantProject('p', 'role_developer')
    await settle(2)
    expect((panel.find('conv-input').element as HTMLTextAreaElement).disabled).toBe(false)
    expect(panel.find('conv-permission-note').exists()).toBe(false)
  })
})
