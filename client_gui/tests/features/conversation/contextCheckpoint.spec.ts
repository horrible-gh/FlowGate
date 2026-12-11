import { describe, expect, it } from 'vitest'
import { ConversationPanel } from '@/features/conversation'
import ConversationTimeline from '@/features/conversation/ConversationTimeline.vue'
import { createConversationSession } from '@/features/conversation/conversationSession'
import { buildTimeline } from '@/features/conversation/timeline'
import type { ChatDocSettings } from '@/features/conversation/types'
import { conversationTurn, createConversationSourceFake } from '@testkit/seed/features/conversation/conversationSourceFake'
import { servePanelRoutes } from '@testkit/seed/features/conversation/panelMount'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { A, B, SCOPE, argsOf, lastArgs, setupFlowConversation } from '@testkit/seed/features/conversation/chatDocSettingsFixture'

async function mountTimeline(
  props: Record<string, unknown>,
  turns = [conversationTurn(1, 'user', 'look', null), conversationTurn(2, 'ai', 'done', null), conversationTurn(3, 'user', 'next', null)],
) {
  const { wrapper } = await mountApp(ConversationTimeline, {
    props: { items: buildTimeline(turns, [], [], 0), status: 'ready', hasMoreBefore: false, loadingOlder: false, deciding: [], emptyText: '', chatId: A, ...props },
  })
  return wrapper
}

describe('context checkpoint', () => {
  it("loads, sets (from this message / from the next) and clears the open chat's checkpoint", async () => {
    const { session, calls } = await setupFlowConversation({ [A]: { checkpointSeq: 2, checkpointKind: 'include' } })
    expect([session.state.checkpointSeq, session.state.checkpointKind]).toEqual([2, 'include'])
    await session.setCheckpoint(3, 'exclude')
    expect(lastArgs(calls, 'saveChatDocSettings')).toEqual([A, { context_checkpoint_seq: 3, context_checkpoint_kind: 'exclude' }])
    expect([session.state.checkpointSeq, session.state.checkpointKind]).toEqual([3, 'exclude'])
    await session.setCheckpoint(3, 'include') // same message, other kind: saved too
    expect(lastArgs(calls, 'saveChatDocSettings')).toEqual([A, { context_checkpoint_seq: 3, context_checkpoint_kind: 'include' }])
    expect(session.state.checkpointKind).toBe('include')
    await session.selectChat(B)
    await settle()
    expect([session.state.checkpointSeq, session.state.checkpointKind]).toEqual([null, null]) // another chat, its own (none)
    await session.selectChat(A)
    await settle()
    expect([session.state.checkpointSeq, session.state.checkpointKind]).toEqual([3, 'include'])
    await session.setCheckpoint(null)
    expect(lastArgs(calls, 'saveChatDocSettings')).toEqual([A, { context_checkpoint_seq: null }])
    expect([session.state.checkpointSeq, session.state.checkpointKind]).toEqual([null, null])
  })

  it('a refused save keeps the old checkpoint and says so', async () => {
    const { session, once } = await setupFlowConversation({ [A]: { checkpointSeq: 2, checkpointKind: 'include' } })
    once('saveChatDocSettings', async () => { throw new Error('nope') })
    await session.setCheckpoint(3, 'exclude')
    expect([session.state.checkpointSeq, session.state.checkpointKind]).toEqual([2, 'include'])
    expect(session.state.notice?.code).toBe('checkpoint_failed')
  })

  it('each message has a more menu right of its copy button with from-this, from-next and clear items', async () => {
    const wrapper = await mountTimeline({ checkpointSeq: 2, checkpointKind: 'include', canCheckpoint: true })
    const menus = wrapper.findAll('[data-test="tl-more"]')
    expect(menus).toHaveLength(3)
    // Right of the copy button.
    expect(menus[0].element.closest('.tlm')?.previousElementSibling?.getAttribute('data-test')).toBe('tl-copy')
    expect(menus[1].classes()).toContain('is-on')
    // Message 3: no checkpoint here, so no clear item.
    await menus[2].trigger('click')
    expect(wrapper.find('[data-test="tl-checkpoint-clear"]').exists()).toBe(false)
    await wrapper.find('[data-test="tl-checkpoint-exclude"]').trigger('click')
    expect(wrapper.find('[data-test="tl-more-menu"]').exists()).toBe(false)
    // Message 2 (the checkpoint, include): the current kind is checked; clear is offered.
    await menus[1].trigger('click')
    expect(wrapper.find('[data-test="tl-checkpoint-include"]').attributes('aria-checked')).toBe('true')
    await wrapper.find('[data-test="tl-checkpoint-clear"]').trigger('click')
    await menus[1].trigger('click')
    await wrapper.find('[data-test="tl-checkpoint-include"]').trigger('click') // already include: nothing to save
    await menus[0].trigger('click')
    await wrapper.find('[data-test="tl-checkpoint-include"]').trigger('click')
    expect(wrapper.emitted('checkpoint')).toEqual([[3, 'exclude'], [null], [1, 'include']])
  })

  it('the line sits where sending starts: above the message (from this) or below it (from the next)', async () => {
    const include = await mountTimeline({ checkpointSeq: 2, checkpointKind: 'include', canCheckpoint: true })
    const above = include.find('[data-test="conv-checkpoint"]')
    expect(above.attributes('data-kind')).toBe('include')
    expect(above.element.nextElementSibling?.getAttribute('data-seq')).toBe('2')
    await above.find('button').trigger('click')
    expect(include.emitted('checkpoint')).toEqual([[null]])

    const exclude = await mountTimeline({ checkpointSeq: 2, checkpointKind: 'exclude', canCheckpoint: true })
    const below = exclude.find('[data-test="conv-checkpoint"]')
    expect(below.attributes('data-kind')).toBe('exclude')
    expect(below.element.previousElementSibling?.getAttribute('data-seq')).toBe('2')
    expect(below.element.nextElementSibling?.getAttribute('data-seq')).toBe('3')
  })

  it('the checkpoint line reads the same in both modes and dims the messages above it', async () => {
    const include = await mountTimeline({ checkpointSeq: 2, checkpointKind: 'include', canCheckpoint: true })
    expect(include.find('[data-test="conv-checkpoint"] span').text()).toBe('▼ 여기부터 전송됩니다')
    expect(include.findAll('[data-test="tl-message"]').map((m) => m.classes().includes('is-unsent'))).toEqual([true, false, false])
    const exclude = await mountTimeline({ checkpointSeq: 2, checkpointKind: 'exclude', canCheckpoint: true })
    expect(exclude.find('[data-test="conv-checkpoint"] span').text()).toBe('▼ 여기부터 전송됩니다')
    expect(exclude.findAll('[data-test="tl-message"]').map((m) => m.classes().includes('is-unsent'))).toEqual([true, true, false])
  })

  it('a checkpoint message that is not on screen draws no line anywhere', async () => {
    const turns = [conversationTurn(40, 'user', 'late', null), conversationTurn(41, 'ai', 'later', null)]
    const wrapper = await mountTimeline({ hasMoreBefore: true, checkpointSeq: 12, checkpointKind: 'include', canCheckpoint: true }, turns)
    expect(wrapper.find('[data-test="conv-checkpoint"]').exists()).toBe(false)
    expect(wrapper.findAll('.is-unsent')).toHaveLength(0) // every loaded message is after the checkpoint: all are sent
  })

  it('the menu items show where the line goes and mark the current kind on the right', async () => {
    const wrapper = await mountTimeline({ checkpointSeq: 2, checkpointKind: 'exclude', canCheckpoint: true })
    await wrapper.findAll('[data-test="tl-more"]')[1].trigger('click')
    const icon = (test: string) => wrapper.find(`[data-test="${test}"] .tlm-icon`).text()
    expect([icon('tl-checkpoint-include'), icon('tl-checkpoint-exclude'), icon('tl-checkpoint-clear')]).toEqual(['⤒', '⤓', '✕'])
    const exclude = wrapper.find('[data-test="tl-checkpoint-exclude"]')
    expect(exclude.element.lastElementChild?.textContent).toBe('✓')
    expect(wrapper.find('[data-test="tl-checkpoint-include"] .tlm-check').text()).toBe('')
  })

  it('without the checkpoint context setting there is no more menu and no line', async () => {
    const wrapper = await mountTimeline({ checkpointSeq: null, checkpointKind: null, canCheckpoint: false })
    expect(wrapper.find('[data-test="tl-more"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="conv-checkpoint"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="tl-copy"]')).toHaveLength(3) // the copy button is untouched
  })
})

describe('the checkpoint context setting in the panel', () => {
  async function mountPanel(stored: Record<string, ChatDocSettings>, contextMode: 'recent' | 'checkpoint') {
    const { calls, data, source } = await setupFlowConversation(stored)
    data.settings.contextMode = contextMode
    servePanelRoutes()
    const { wrapper } = await mountApp(ConversationPanel, { props: { projectId: 'p', groupId: 'p.m.0001', source } })
    await settle()
    return { wrapper, calls }
  }

  it('offers the checkpoint context setting, saves it at once and then shows the more menu and the line', async () => {
    const { wrapper, calls } = await mountPanel({ [A]: { checkpointSeq: 2, checkpointKind: 'exclude' } }, 'recent')
    // [recent]: the stored checkpoint is kept but not drawn, and no more menu.
    expect(wrapper.find('[data-test="tl-more"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="conv-checkpoint"]').exists()).toBe(false)

    await wrapper.find('[data-test="conv-settings-btn"]').trigger('click')
    const select = wrapper.find('[data-test="conv-setting-context"]')
    const options = select.findAll('option')
    expect(options.map((o) => o.attributes('value'))).toEqual(['5', '10', '15', 'custom', 'all', 'checkpoint', 'checkpoint_recent'])
    expect(options[options.length - 2].text()).toBe('체크포인트 사용')
    await select.setValue('checkpoint') // saved at once
    await settle()
    const patch = lastArgs(calls, 'saveChatSettings')![0] as Record<string, unknown>
    expect(patch.context_mode).toBe('checkpoint')
    expect('context_turns' in patch).toBe(false)

    expect(wrapper.findAll('[data-test="tl-more"]').length).toBeGreaterThan(0)
    const line = wrapper.find('[data-test="conv-checkpoint"]')
    expect(line.attributes('data-kind')).toBe('exclude')
    expect(line.text()).toContain('여기부터 전송됩니다')

    // Closing and reopening shows Use checkpoint selected.
    await wrapper.find('[data-test="conv-settings-btn"]').trigger('click')
    await wrapper.find('[data-test="conv-settings-btn"]').trigger('click')
    expect((wrapper.find('[data-test="conv-setting-context"]').element as HTMLSelectElement).value).toBe('checkpoint')
  })
})

describe('the checkpoint message is always loaded under the checkpoint context setting', () => {
  // A 120-message chat: opening it reads the newest 50 (71~120); loading older messages reads 30 more each time.
  const HEAD = 120
  const ALL = Array.from({ length: HEAD }, (_, i) => conversationTurn(i + 1, i % 2 ? 'ai' : 'user', `m${i + 1}`, null))

  async function setupLong(contextMode: 'recent' | 'checkpoint', checkpoint: ChatDocSettings | null) {
    const network = { down: false }
    const fake = createConversationSourceFake(
      {
        chats: [{ id: A, title: 'long', updatedAt: null }],
        turns: { [A]: [] },
        settings: { ...createConversationSourceFake().data.settings, contextMode },
      },
      {
        fetchTurns: async (_chatId: string, query: { afterSeq?: number; beforeSeq?: number; limit?: number }) => {
          if (network.down) throw new Error('offline')
          const list = query.beforeSeq != null
            ? ALL.filter((t) => t.seq < query.beforeSeq!).slice(-(query.limit ?? 30))
            : query.afterSeq != null
              ? ALL.filter((t) => t.seq > query.afterSeq!)
              : ALL.slice(-(query.limit ?? 50))
          const oldest = list[0]?.seq ?? 1
          return { turns: list.map((t) => ({ ...t })), participants: [], myReadSeq: null, headSeq: HEAD, nextAfterSeq: null, prevBeforeSeq: oldest > 1 ? oldest : null }
        },
        fetchChatDocSettings: async () => checkpoint ?? { checkpointSeq: null, checkpointKind: null },
        saveChatDocSettings: async () => checkpoint!,
      },
    )
    const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
    await session.setScope(SCOPE)
    await settle()
    const olderReads = () => argsOf(fake.calls, 'fetchTurns').map((args) => (args[1] as { beforeSeq?: number }).beforeSeq).filter((s) => s != null)
    return { session, once: fake.once, network, olderReads }
  }

  it('opening a chat whose checkpoint is older than the first page reads older pages until it is on screen', async () => {
    const { session, olderReads } = await setupLong('checkpoint', { checkpointSeq: 12, checkpointKind: 'include' })
    expect(session.state.turns[0].seq).toBe(11) // 41~70, then 11~40: #12 is loaded, no further page
    expect(olderReads()).toEqual([71, 61, 51, 41, 31, 21])
    expect(session.state.hasMoreBefore).toBe(true) // #1~#10 stay behind the load-older control
  })

  it('a checkpoint already on screen, none at all, or another context setting reads nothing more', async () => {
    for (const [mode, checkpoint] of [
      ['checkpoint', { checkpointSeq: 90, checkpointKind: 'exclude' }],
      ['checkpoint', null],
      ['recent', { checkpointSeq: 12, checkpointKind: 'include' }],
    ] as const) {
      const { session, olderReads } = await setupLong(mode, checkpoint)
      expect(session.state.turns[0].seq).toBe(71)
      expect(olderReads()).toEqual([])
    }
  })

  it('switching the context setting to checkpoint brings the stored checkpoint message on screen', async () => {
    const { session, olderReads } = await setupLong('recent', { checkpointSeq: 12, checkpointKind: 'exclude' })
    expect(session.state.turns[0].seq).toBe(71)
    expect(await session.saveSettings({ context_mode: 'checkpoint' })).toBe(true)
    await settle()
    expect(session.state.turns[0].seq).toBe(11)
    expect(olderReads()).toEqual([71, 61, 51, 41, 31, 21])
  })

  it('a failed older read stops there and keeps the load-older control', async () => {
    const { session, network, olderReads } = await setupLong('recent', { checkpointSeq: 12, checkpointKind: 'include' })
    network.down = true
    await session.saveSettings({ context_mode: 'checkpoint' })
    await settle()
    expect(olderReads()).toEqual([71]) // one try, no loop
    expect(session.state.turns[0].seq).toBe(71)
    expect(session.state.hasMoreBefore).toBe(true)
  })
})
