import { flushPromises } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { ConversationRequestError } from '@/features/conversation/api'
import { createConversationSession } from '@/features/conversation/conversationSession'
import type { AiRunState, ChatSettings, ConversationScope, SourceAccessMode } from '@/features/conversation/types'
import { createFakeSource, httpError, turn } from './fakeConversationSource'

// flowgate.v02test.0175 F175-12: every /ai-invoke/start carries the mode the screen shows (client_source_access_mode),
// decided in one place: a mode save the user pressed is waited for, a mode not confirmed is read again first (else
// read_only). Pressing the mode already shown saves it again, and a settings read sent meanwhile never drops the save.
const SCOPE = { projectId: 'p', groupId: 'p.m.0001' }
const A = 'p.m.0001.0002-CH'
const B = 'p.m.0001.0004-CH'
beforeEach(() => localStorage.clear())

function deferred<T = void>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((ok) => { resolve = ok })
  return { promise, resolve }
}

async function setup(mode: SourceAccessMode) {
  const fake = createFakeSource({
    chats: [
      { id: A, title: 'Auth bug', updatedAt: '2026-10-06T08:00:00Z' },
      { id: B, title: 'Git conflict', updatedAt: '2026-10-05T08:00:00Z' },
    ],
    turns: { [A]: [turn(1, 'user', 'look')], [B]: [turn(1, 'user', 'other chat')] },
    settings: { ...createFakeSource().data.settings, sendAction: 'invoke_ai', sourceAccessMode: mode },
  })
  const session = createConversationSession({ source: fake.source, sleep: async () => undefined })
  await session.setScope(SCOPE)
  await flushPromises()
  return { ...fake, session }
}

/** The next mode save waits for `open()`; the server then stores it. */
function holdModeSave(fake: Awaited<ReturnType<typeof setup>>) {
  const gate = deferred()
  fake.source.saveChatSettings.mockImplementationOnce(async (patch: Record<string, unknown>, scope?: ConversationScope) => {
    await gate.promise
    fake.data.settings.sourceAccessMode = patch.source_access_mode as ChatSettings['sourceAccessMode']
    return { ...fake.data.settings, sourceAccessScope: scope ?? null }
  })
  return () => gate.resolve()
}

/** The next postTurn waits for `release()`. */
function holdPost(fake: Awaited<ReturnType<typeof setup>>) {
  const gate = deferred()
  fake.source.postTurn.mockImplementationOnce(async (_chatId: string, input: { body: string }) => {
    await gate.promise
    return { turn: turn(3, 'user', input.body), headSeq: 3 }
  })
  return () => gate.resolve()
}

/** The mode the last /start carried. */
const modeOf = (fake: Awaited<ReturnType<typeof setup>>) => {
  const calls = fake.source.startChatRun.mock.calls
  return calls[calls.length - 1]?.[4]
}

describe('F175-12 the call carries the mode shown', () => {
  it('sends the mode of the button, the same the run line shows', async () => {
    const fake = await setup('edit_once')
    let shown: string | null | undefined
    fake.source.startChatRun.mockImplementationOnce(async () => {
      shown = fake.session.state.runDisplay?.access
      return 'run-1'
    })
    await fake.session.invokeAi()
    expect(modeOf(fake)).toBe('edit_once')
    expect(shown).toBe('read_write')
  })

  it('saves 「읽기」 again when 「읽기」 is already shown', async () => {
    const fake = await setup('read_only')
    await fake.session.setSourceMode('read_only')
    expect(fake.source.saveChatSettings).toHaveBeenLastCalledWith({ source_access_mode: 'read_only' }, SCOPE)
    expect(fake.session.state.pendingSourceMode).toBeNull()
  })

  it('a press made while a mode save is out carries the saved mode', async () => {
    const fake = await setup('edit')
    const open = holdModeSave(fake)
    void fake.session.setSourceMode('read_only')
    const pressing = fake.session.invokeAi()
    await flushPromises()
    expect(fake.source.startChatRun).not.toHaveBeenCalled()
    open()
    await pressing
    expect(modeOf(fake)).toBe('read_only')
  })

  it('a message sent during a 「읽기」 save whose chat was left carries read_only', async () => {
    const fake = await setup('edit')
    const open = holdModeSave(fake)
    void fake.session.setSourceMode('read_only')
    const release = holdPost(fake)
    const sending = fake.session.send('a')
    await fake.session.selectChat(B)
    release()
    expect(await sending).toBe(true)
    await flushPromises()
    expect(fake.source.startChatRun).not.toHaveBeenCalled()
    open()
    await flushPromises()
    expect(fake.source.startChatRun).toHaveBeenCalledTimes(1)
    expect(fake.source.startChatRun.mock.calls[0][0]).toBe(A)
    expect(modeOf(fake)).toBe('read_only')
  })

  it('after a failed settings read a call off screen never carries the old mode', async () => {
    const fake = await setup('edit')
    fake.source.fetchChatSettings.mockRejectedValue(httpError(503, 'down'))
    await fake.session.issueMention()
    await flushPromises()
    expect(fake.session.state.notice).toMatchObject({ code: 'settings_read_failed' })
    const reads = fake.source.fetchChatSettings.mock.calls.length
    const release = holdPost(fake)
    const sending = fake.session.send('a')
    await fake.session.selectChat(B)
    release()
    expect(await sending).toBe(true)
    await flushPromises()
    expect(fake.source.fetchChatSettings.mock.calls.length).toBeGreaterThan(reads)
    expect(modeOf(fake)).toBe('read_only')
  })

  it('after a failed settings read the next press reads the mode again', async () => {
    const fake = await setup('edit')
    fake.source.fetchChatSettings.mockRejectedValueOnce(httpError(503, 'down'))
    await fake.session.issueMention()
    await flushPromises()
    const reads = fake.source.fetchChatSettings.mock.calls.length
    let readsAtCall = 0
    fake.source.startChatRun.mockImplementationOnce(async () => {
      readsAtCall = fake.source.fetchChatSettings.mock.calls.length
      return 'run-1'
    })
    await fake.session.invokeAi()
    expect(readsAtCall).toBe(reads + 1)
    expect(modeOf(fake)).toBe('edit')
  })

  it('a read that fails again at the press shows 「읽기」 on the button and the run line, the read_only it sends', async () => {
    const fake = await setup('edit')
    fake.source.fetchChatSettings.mockRejectedValue(httpError(503, 'down'))
    await fake.session.issueMention()
    await flushPromises()
    expect(fake.session.state.notice).toMatchObject({ code: 'settings_read_failed' })
    // the failed read is said; the button still shows the edit mode read before
    expect(fake.session.state.settings.sourceAccessMode).toBe('edit')
    const reads = fake.source.fetchChatSettings.mock.calls.length
    let button: SourceAccessMode | undefined
    let shown: string | null | undefined
    fake.source.startChatRun.mockImplementationOnce(async () => {
      button = fake.session.state.settings.sourceAccessMode
      shown = fake.session.state.runDisplay?.access
      return 'run-1'
    })
    await fake.session.invokeAi()
    expect(fake.source.fetchChatSettings.mock.calls.length).toBe(reads + 1)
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

const settle = async () => {
  for (let i = 0; i < 6; i++) await flushPromises()
}

/** Chat A's edit-once run is going (the server took edit-once back to read_only for it) and is stopped with [중지]. */
async function setupStopped() {
  const g = gate()
  const fake = createFakeSource({
    chats: [
      { id: A, title: 'Auth bug', updatedAt: '2026-10-06T08:00:00Z' },
      { id: B, title: 'Git conflict', updatedAt: '2026-10-05T08:00:00Z' },
    ],
    turns: { [A]: [turn(1, 'user', 'look')], [B]: [turn(1, 'user', 'other chat')] },
    settings: { ...createFakeSource().data.settings, sendAction: 'invoke_ai', sourceAccessMode: 'read_only' },
    activeRun: 'run-live',
    runs: { 'run-live': ['running', 'finished'] },
  })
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

// F175-12 x F175-2: a press after a stop whose chat is left before the stopped run has ended goes on off screen; it
// waits for that end there and reads the mode again then -- never the mode decided before the end.
describe('F175-12 a press after a stop that leaves its chat reads the mode after the stopped run ends', () => {
  it('left while waiting out the stopped run: sent with the edit-once the server gave back', async () => {
    const fake = await setupStopped()
    const pressing = fake.session.invokeAi()
    await settle()
    expect(fake.session.state.runId).toBe('starting')
    expect(fake.source.startChatRun).not.toHaveBeenCalled()
    await fake.session.selectChat(B)
    // the server gives the cancelled edit-once back, then the stopped run ends
    fake.data.settings.sourceAccessMode = 'edit_once'
    fake.data.runDetails['run-live'] = finished('run-live')
    fake.open()
    await pressing
    await settle()
    expect(fake.source.startChatRun).toHaveBeenCalledTimes(1)
    expect(fake.source.startChatRun.mock.calls[0][0]).toBe(A)
    expect(modeOf(fake)).toBe('edit_once')
  })

  it('left while held back for the stopped run\'s cleanup: the resend off screen carries the mode read after it', async () => {
    const fake = await setupStopped()
    fake.source.startChatRun.mockRejectedValueOnce(new ConversationRequestError('cleaning up', 409, 'start_pending', 'run-live'))
    fake.data.runDetails['run-live'] = finished('run-live')
    const pressing = fake.session.invokeAi()
    await settle()
    expect(fake.source.startChatRun).toHaveBeenCalledTimes(1)
    expect(modeOf(fake)).toBe('read_only')
    await fake.session.selectChat(B)
    // the server gives the cancelled edit-once back once the cleanup is over
    fake.data.settings.sourceAccessMode = 'edit_once'
    fake.open()
    await pressing
    await settle()
    expect(fake.source.startChatRun).toHaveBeenCalledTimes(2)
    expect(fake.source.startChatRun.mock.calls[1][0]).toBe(A)
    expect(modeOf(fake)).toBe('edit_once')
  })
})
