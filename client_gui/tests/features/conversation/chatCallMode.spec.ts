import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { ConversationRequestError, DEFAULT_CHAT_SETTINGS } from '@/features/conversation/api'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { AiRunState, ChatSettings, ConversationScope, SourceAccessMode } from '@/features/conversation/types'
import {
  conversationRequestError,
  conversationTurn,
  createConversationSourceFake,
  type ConversationCall,
  type ConversationFakeData,
} from '@testkit/seed/features/conversation/conversationSourceFake'
import { deferred } from '@testkit/time/deferred'

// Every /ai-invoke/start carries the mode the screen shows (client_source_access_mode), decided in one place: a mode
// save the user pressed is waited for, a mode not confirmed is read again first (else read_only). Pressing the mode
// already shown saves it again, and a settings read sent meanwhile never drops the save.
const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0004-CH'
beforeEach(() => localStorage.clear())

const CHATS = [
  { id: A, title: 'Auth bug', updatedAt: '2026-10-06T08:00:00Z' },
  { id: B, title: 'Git conflict', updatedAt: '2026-10-05T08:00:00Z' },
]
const TURNS = () => ({ [A]: [conversationTurn(1, 'user', 'look')], [B]: [conversationTurn(1, 'user', 'other chat')] })

const argsOf = (calls: ConversationCall[], name: string) => calls.filter((c) => c.method === name).map((c) => c.args)
const countOf = (calls: ConversationCall[], name: string) => argsOf(calls, name).length

/**
 * A source over chats A and B whose settings reads fail while `failReads(true)` holds (a read answers like the server
 * otherwise). `chatModes` is the mode of one chat where it differs from the Flow's.
 */
function makeSource(mode: SourceAccessMode, init: Partial<ConversationFakeData> = {}) {
  let readsFail = false
  let data: ConversationFakeData | null = null
  const chatModes: Record<string, SourceAccessMode> = {}
  const fake = createConversationSourceFake({
    chats: CHATS.map((c) => ({ ...c })),
    turns: TURNS(),
    settings: { ...DEFAULT_CHAT_SETTINGS, sendAction: 'invoke_ai', sourceAccessMode: mode },
    ...init,
  }, {
    fetchChatSettings: async (scope, chatId) => {
      if (readsFail) throw conversationRequestError(503, 'down')
      const sourceAccessMode = chatModes[chatId ?? ''] ?? data!.settings.sourceAccessMode
      return { ...data!.settings, sourceAccessMode, sourceAccessScope: scope ?? null }
    },
  })
  data = fake.data
  return { ...fake, chatModes, failReads: (on: boolean) => { readsFail = on } }
}

async function setup(mode: SourceAccessMode) {
  const fake = makeSource(mode)
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  await session.setScope(SCOPE)
  await flushPromises()
  return { ...fake, session }
}

type Rig = ReturnType<typeof makeSource>

/** The next mode save waits for `open()`; the server then stores it. */
function holdModeSave(fake: Rig) {
  const gate = deferred()
  fake.once('saveChatSettings', async (patch: Record<string, unknown>, scope?: ConversationScope) => {
    await gate.promise
    fake.data.settings.sourceAccessMode = patch.source_access_mode as ChatSettings['sourceAccessMode']
    return { ...fake.data.settings, sourceAccessScope: scope ?? null }
  })
  return () => gate.resolve()
}

/** The next postTurn waits for `release()`. */
function holdPost(fake: Rig) {
  const gate = deferred()
  fake.once('postTurn', async (_chatId: string, input: { body: string }) => {
    await gate.promise
    return { turn: conversationTurn(3, 'user', input.body), headSeq: 3 }
  })
  return () => gate.resolve()
}

/** The mode the last /start carried. */
const modeOf = (fake: Rig) => argsOf(fake.calls, 'startChatRun').at(-1)?.[4]
const starts = (fake: Rig) => argsOf(fake.calls, 'startChatRun')
const reads = (fake: Rig) => countOf(fake.calls, 'fetchChatSettings')

describe('the call carries the mode shown', () => {
  it('sends the mode of the button, the same the run line shows', async () => {
    const fake = await setup('edit_once')
    let shown: string | null | undefined
    fake.once('startChatRun', async () => {
      shown = fake.session.state.runDisplay?.access
      return 'run-1'
    })
    await fake.session.invokeAi()
    expect(modeOf(fake)).toBe('edit_once')
    expect(shown).toBe('read_write')
  })

  it('saves read again when read is already shown', async () => {
    const fake = await setup('read_only')
    await fake.session.setSourceMode('read_only')
    expect(argsOf(fake.calls, 'saveChatSettings').at(-1)).toEqual([{ source_access_mode: 'read_only' }, SCOPE, A])
    expect(fake.session.state.pendingSourceMode).toBeNull()
  })

  it('a press made while a mode save is out carries the saved mode', async () => {
    const fake = await setup('edit')
    const open = holdModeSave(fake)
    void fake.session.setSourceMode('read_only')
    const pressing = fake.session.invokeAi()
    await flushPromises()
    expect(starts(fake)).toHaveLength(0)
    open()
    await pressing
    expect(modeOf(fake)).toBe('read_only')
  })

  it('a message sent during a read save whose chat was left carries read_only', async () => {
    const fake = await setup('edit')
    const open = holdModeSave(fake)
    void fake.session.setSourceMode('read_only')
    const release = holdPost(fake)
    const sending = fake.session.send('a')
    await fake.session.selectChat(B)
    release()
    expect(await sending).toBe(true)
    await flushPromises()
    expect(starts(fake)).toHaveLength(0)
    open()
    await flushPromises()
    expect(starts(fake)).toHaveLength(1)
    expect(starts(fake)[0]![0]).toBe(A)
    expect(modeOf(fake)).toBe('read_only')
  })

  it('a message whose chat was left for another one of the Flow carries the mode of its own chat', async () => {
    const fake = await setup('read_only')
    fake.chatModes[A] = 'edit_once'
    await fake.session.refreshSourceMode()
    const release = holdPost(fake)
    const sending = fake.session.send('a')
    await fake.session.selectChat(B)
    await fake.session.refreshSourceMode()
    expect(fake.session.state.settings.sourceAccessMode).toBe('read_only')
    release()
    expect(await sending).toBe(true)
    await flushPromises()
    expect(starts(fake)).toHaveLength(1)
    expect(starts(fake)[0]![0]).toBe(A)
    expect(modeOf(fake)).toBe('edit_once')
    expect(fake.session.state.settings.sourceAccessMode).toBe('read_only')
  })

  describe('read is shown because a card holds the Flow', () => {
    /** The screen read the mode while a card ran; what the server answers from now on is set by the test. */
    async function setupHeld() {
      const fake = makeSource('read_only')
      fake.data.settings.sourceAccessHeldByCard = true
      const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
      await session.setScope(SCOPE)
      await flushPromises()
      const cardStops = (mode: SourceAccessMode) => Object.assign(fake.data.settings, { sourceAccessMode: mode, sourceAccessHeldByCard: false })
      return { ...fake, session, cardStops }
    }

    it.each(['edit', 'edit_once'] as const)('a message sent before the screen heard that the card stopped carries %s, and the button shows it', async (mode) => {
      const fake = await setupHeld()
      fake.cardStops(mode)
      let button: SourceAccessMode | undefined
      fake.once('startChatRun', async () => {
        button = fake.session.state.settings.sourceAccessMode
        return 'run-1'
      })
      expect(await fake.session.send('fix it')).toBe(true)
      await flushPromises()
      expect(starts(fake)).toHaveLength(1)
      expect(modeOf(fake)).toBe(mode)
      expect(button).toBe(mode)
    })

    it('a message whose chat was left meanwhile carries it too', async () => {
      const fake = await setupHeld()
      const release = holdPost(fake)
      const sending = fake.session.send('fix it')
      fake.chatModes[A] = 'edit_once'
      await fake.session.selectChat(B)
      release()
      expect(await sending).toBe(true)
      await flushPromises()
      expect(starts(fake)[0]![0]).toBe(A)
      expect(modeOf(fake)).toBe('edit_once')
    })

    it('a card still running: the call reads, and no button is locked while it asks', async () => {
      const fake = await setupHeld()
      const answer = deferred()
      fake.once('fetchChatSettings', async (scope?: ConversationScope) => {
        await answer.promise
        return { ...fake.data.settings, sourceAccessScope: scope ?? null }
      })
      const pressing = fake.session.invokeAi()
      await flushPromises()
      expect(starts(fake)).toHaveLength(0)
      expect(fake.session.state.pendingSourceMode).toBeNull()
      answer.resolve()
      await pressing
      expect(modeOf(fake)).toBe('read_only')
    })

    it('the eye pressed while it asks decides', async () => {
      const fake = await setupHeld()
      const answer = deferred()
      fake.once('fetchChatSettings', async (scope?: ConversationScope) => {
        await answer.promise
        return { ...fake.data.settings, sourceAccessMode: 'edit', sourceAccessHeldByCard: false, sourceAccessScope: scope ?? null }
      })
      const pressing = fake.session.invokeAi()
      await flushPromises()
      fake.cardStops('read_only')
      await fake.session.setSourceMode('read_only')
      answer.resolve()
      await pressing
      expect(modeOf(fake)).toBe('read_only')
      expect(fake.session.state.settings.sourceAccessMode).toBe('read_only')
    })
  })

  it('read the user chose is not asked again: the call carries the read shown', async () => {
    const fake = await setup('read_only')
    fake.data.settings.sourceAccessMode = 'edit'
    let readsAtCall = 0
    const before = reads(fake)
    fake.once('startChatRun', async () => {
      readsAtCall = reads(fake)
      return 'run-1'
    })
    await fake.session.invokeAi()
    expect(readsAtCall).toBe(before)
    expect(modeOf(fake)).toBe('read_only')
  })

  it('after a failed settings read a call off screen never carries the old mode', async () => {
    const fake = await setup('edit')
    fake.failReads(true)
    await fake.session.issueMention()
    await flushPromises()
    expect(fake.session.state.notice).toMatchObject({ code: 'settings_read_failed' })
    const before = reads(fake)
    const release = holdPost(fake)
    const sending = fake.session.send('a')
    await fake.session.selectChat(B)
    release()
    expect(await sending).toBe(true)
    await flushPromises()
    expect(reads(fake)).toBeGreaterThan(before)
    expect(modeOf(fake)).toBe('read_only')
  })

  it('after a failed settings read the next press reads the mode again', async () => {
    const fake = await setup('edit')
    fake.once('fetchChatSettings', async () => { throw conversationRequestError(503, 'down') })
    await fake.session.issueMention()
    await flushPromises()
    const before = reads(fake)
    let readsAtCall = 0
    fake.once('startChatRun', async () => {
      readsAtCall = reads(fake)
      return 'run-1'
    })
    await fake.session.invokeAi()
    expect(readsAtCall).toBe(before + 1)
    expect(modeOf(fake)).toBe('edit')
  })

  it('a read that fails again at the press shows read on the button and the run line, the read_only it sends', async () => {
    const fake = await setup('edit')
    fake.failReads(true)
    await fake.session.issueMention()
    await flushPromises()
    expect(fake.session.state.notice).toMatchObject({ code: 'settings_read_failed' })
    // the failed read is said; the button still shows the edit mode read before
    expect(fake.session.state.settings.sourceAccessMode).toBe('edit')
    const before = reads(fake)
    let button: SourceAccessMode | undefined
    let shown: string | null | undefined
    fake.once('startChatRun', async () => {
      button = fake.session.state.settings.sourceAccessMode
      shown = fake.session.state.runDisplay?.access
      return 'run-1'
    })
    await fake.session.invokeAi()
    expect(reads(fake)).toBe(before + 1)
    expect(modeOf(fake)).toBe('read_only')
    expect(button).toBe('read_only')
    expect(shown).toBe('read')
    expect(fake.session.state.notice).toMatchObject({ code: 'settings_read_failed' })
  })

  it('a read sent during an edit-once save neither drops nor undoes it, and the lock is released', async () => {
    const fake = await setup('read_only')
    const open = holdModeSave(fake)
    const saving = fake.session.setSourceMode('edit_once')
    await fake.session.issueMention()
    await flushPromises()
    expect(fake.session.state.settings.sourceAccessMode).toBe('read_only')
    expect(fake.session.state.pendingSourceMode).toBe('edit_once')
    open()
    await saving
    await flushPromises()
    expect(fake.session.state.settings.sourceAccessMode).toBe('edit_once')
    expect(fake.session.state.pendingSourceMode).toBeNull()
  })
})

/** A sleep the spec opens: every wait (the run's poll, the stopped run's wait) holds until `open()`. */
function gate() {
  let opened = false
  const waiters: Array<() => void> = []
  return {
    sleep: (_ms: number) => (opened ? Promise.resolve() : new Promise<void>((resolve) => waiters.push(resolve))),
    open: () => {
      opened = true
      for (const resolve of waiters.splice(0)) resolve()
    },
  }
}

const finished = (runId: string): AiRunState => ({
  runId, status: 'finished', endReason: 'cancelled', outcome: 'none', exitCode: null,
  docRef: A, actionScope: 'chat', groupId: SCOPE.groupId, finishedAt: new Date(Date.now() + 1000).toISOString(),
})

const drain = async () => {
  for (let i = 0; i < 6; i++) await flushPromises()
}

/** Chat A's edit-once run is going (the button shows edit-once until it ends) and is stopped with [Stop]. */
async function setupStopped() {
  const g = gate()
  const fake = makeSource('edit_once', { activeRun: 'run-live', runs: { 'run-live': ['running', 'finished'] } })
  const session = createConversationSession({ source: fake.source, sleep: g.sleep })
  await session.setScope(SCOPE)
  await flushPromises()
  await session.stopRun()
  expect(session.state.runId).toBeNull()
  // like the server: once the waits go on, the stopped run is no longer the chat's active one.
  const open = () => {
    fake.data.activeRun = null
    g.open()
  }
  return { ...fake, session, open }
}

// A press after a stop whose chat is left before the stopped run has ended goes on off screen; it waits for that end
// there and reads the mode again then -- never the mode decided before the end.
describe('a press after a stop that leaves its chat reads the mode after the stopped run ends', () => {
  it('left while waiting out the stopped run: sent as read, the edit-once is over', async () => {
    const fake = await setupStopped()
    const pressing = fake.session.invokeAi()
    await drain()
    expect(fake.session.state.runId).toBe('starting')
    expect(starts(fake)).toHaveLength(0)
    await fake.session.selectChat(B)
    // the stopped edit-once is over on the server, then the stopped run ends
    fake.data.settings.sourceAccessMode = 'read_only'
    fake.data.runDetails['run-live'] = finished('run-live')
    fake.open()
    await pressing
    await drain()
    expect(starts(fake)).toHaveLength(1)
    expect(starts(fake)[0]![0]).toBe(A)
    expect(modeOf(fake)).toBe('read_only')
  })

  it('left while held back for the stopped run\'s cleanup: the resend off screen carries the mode read after it', async () => {
    const fake = await setupStopped()
    fake.once('startChatRun', async () => { throw new ConversationRequestError('cleaning up', 409, 'start_pending', 'run-live') })
    fake.data.runDetails['run-live'] = finished('run-live')
    const pressing = fake.session.invokeAi()
    await drain()
    expect(starts(fake)).toHaveLength(1)
    expect(modeOf(fake)).toBe('edit_once')
    await fake.session.selectChat(B)
    // the stopped edit-once is over on the server once the cleanup is
    fake.data.settings.sourceAccessMode = 'read_only'
    fake.open()
    await pressing
    await drain()
    expect(starts(fake)).toHaveLength(2)
    expect(starts(fake)[1]![0]).toBe(A)
    expect(modeOf(fake)).toBe('read_only')
  })
})
