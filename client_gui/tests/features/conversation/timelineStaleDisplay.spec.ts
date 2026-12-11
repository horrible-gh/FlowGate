import { describe, expect, it } from 'vitest'
import { ConversationPanel } from '@/features/conversation'
import type { ConversationSession } from '@/features/conversation/conversationSession'
import i18n from '@shared/i18n'
import { exposed } from '@testkit/mount/exposed'
import { mountApp } from '@testkit/mount/mountApp'
import { serveIdlePanelRoutes } from '@testkit/seed/features/conversation/panelMount'
import { conversationTurn, createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { settle } from '@testkit/time/settle'

// A reply saved after a newer turn arrived is shown as it is: the stale text is not hidden or annotated, while the
// attribution warning and the server placement of the run change card stay.
describe('stale display removal keeps attribution and server placement', () => {
  it.each(['ko', 'en', 'ja'] as const)('hides stale text and preserves metadata/attribution warning in %s', async (lang) => {
    const chatId = 'p.m.0001.0002-CH'
    for (const sourceRunId of ['r1', null]) {
      const reply = conversationTurn(3, 'ai', 'saved late answer', null, { sourceRunId, basedOnSeq: 1, staleSinceSeq: 2 })
      const run = { runId: 'r1', status: 'finished' as const, endReason: 'exited', outcome: 'complete',
        exitCode: null, succeeded: true, docRef: chatId, actionScope: 'chat' }
      const card = {
        kind: 'change' as const, id: 'r1', runId: 'r1', createdAt: null,
        files: [{ path: 'a/b.ts', status: 'M', insertions: 1, deletions: 0 }],
        filesChanged: 1, insertions: 1, deletions: 0, anchor: { seq: 3, position: 'after' as const, state: 'reply' as const },
      }
      const init = { chats: [{ id: chatId, title: 'fixture', updatedAt: null }],
        turns: { [chatId]: [conversationTurn(1, 'user', 'initial question'), conversationTurn(2, 'user', 'follow-up'), reply] },
        runDetails: { r1: run }, activities: { [chatId]: [card] } }
      const stored = JSON.stringify(init)
      const fake = createConversationSourceFake(init)
      serveIdlePanelRoutes()
      const { wrapper } = await mountApp(ConversationPanel, { props: { projectId: 'p', groupId: 'p.m.0001', source: fake.source }, locale: lang })
      try {
        await settle(2)
        const session = exposed<{ session: ConversationSession }>(wrapper).session
        const message = wrapper.get('[data-test="tl-message"][data-seq="3"]')
        expect(message.get('.tl-text').text()).toBe('saved late answer')
        expect(message.find('.tl-note').exists()).toBe(false)
        expect(wrapper.text()).not.toContain(String(i18n.global.t('gui.conversation.message.stale', { seq: 2 })))
        expect(session.state.turns.find((t) => t.seq === 3)).toMatchObject(reply)
        expect(session.state.activities.filter((a) => a.kind === 'status').map((a) => a.code))
          .toEqual(sourceRunId ? [] : ['run_attribution_unconfirmed'])
        if (!sourceRunId) expect(wrapper.text()).toContain(String(i18n.global.t('gui.conversation.status.run_attribution_unconfirmed')))
        expect(session.timeline.value.filter((item) => item.kind !== 'status').map((item) => item.key))
          .toEqual(['turn:1', 'turn:2', 'turn:3', 'change:r1'])
        expect(JSON.stringify(init)).toBe(stored)
      } finally {
        wrapper.unmount()
      }
    }
  })
})
