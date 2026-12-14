import { describe, expect, it } from 'vitest'
import { createChatStart } from '@/features/conversation/chatStart'
import { createConversationSession } from '@/features/conversation/conversationSession'
import { chatPendingIds } from '@/features/conversation/flowChatActivity'
import type { SendAction } from '@/features/conversation/types'
import { A1, FLOW_A, FLOW_B, createFlowSwitchServer, expectFlowBUntouched } from '@testkit/seed/features/conversation/flowSwitchServer'
import { signInAs } from '@testkit/seed/features/conversation/sendFlowSetup'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// A message sent before its Flow's settings answered is stored and shown at once. Whether it calls the AI is that
// Flow's answer, read once the message is accepted: never the default `none`, never the setting of the Flow on screen.

type Path = 'new chat' | 'open chat'

/** Flow A's settings answer only when `flowA` settles; Flow B answers at once. An AI call waits for `runGates`. */
async function setup(path: Path, actions: { a: SendAction; b: SendAction } = { a: 'invoke_ai', b: 'none' }) {
  const fake = createFlowSwitchServer({ aChats: path === 'open chat', sendActions: actions })
  const flowA = deferred()
  const read = fake.source.fetchChatSettings
  fake.source.fetchChatSettings = async (scope) => {
    if (scope?.groupId === FLOW_A.groupId) await flowA.promise
    return read(scope)
  }
  const runGates: Promise<unknown>[] = []
  const startRun = fake.source.startChatRun
  fake.source.startChatRun = async (...args: Parameters<typeof startRun>) => {
    await runGates.shift()
    return startRun(...args)
  }
  let copies = 0
  const open = async () => {
    const session = createConversationSession({ source: fake.source, sleep: async () => undefined, onAutoCopyMention: () => { copies += 1 } })
    const start = createChatStart({ session, source: fake.source, defaultTitle: () => 'New chat' })
    await session.setScope(FLOW_A)
    await settle()
    return { session, start }
  }
  const { session, start } = await open()
  const chat = () => (path === 'open chat' ? A1 : fake.chatsOf[FLOW_A.groupId][0]?.id ?? '')
  return { ...fake, flowA, runGates, session, start, open, chat, runs: () => fake.argsOf('startChatRun'), copies: () => copies }
}

const activeA = () => chatPendingIds().includes(FLOW_A.groupId)

describe.each(['new chat', 'open chat'] as const)('a message sent before its Flow settings answer (%s)', (path) => {
  it('is stored at once and shows no activity until its Flow answers invoke_ai, then calls the picked AI with the activity on', async () => {
    const x = await setup(path)
    x.session.selectProvider('sonnet')
    const post = deferred()
    x.steps.push({ gate: post.promise })
    const sending = x.start.send('hello')
    await settle()
    expect(activeA()).toBe(false)
    post.resolve()
    expect(await sending).toBe(true)
    await settle()
    expect(x.bodies(x.chat())).toContain('hello')
    expect(x.session.state.turns.map((t) => t.body)).toContain('hello')
    expect(x.runs()).toEqual([])
    expect(activeA()).toBe(false)
    const run = deferred()
    x.runGates.push(run.promise)
    x.flowA.resolve()
    await settle()
    expect(activeA()).toBe(true)
    run.resolve()
    await settle()
    expect(x.runs()).toEqual([[x.chat(), 'sonnet', expect.any(String), 'user_pick', 'read_only']])
    expect(activeA()).toBe(false)
  })

  it.each([['none', 0], ['copy_mention', 1]] as const)('calls no AI and shows no activity when its Flow answers %s (mention copies: %i) and keeps the message', async (action, copies) => {
    const x = await setup(path, { a: action, b: 'invoke_ai' })
    expect(await x.start.send('hello')).toBe(true)
    await settle()
    x.flowA.resolve()
    await settle()
    expect(x.runs()).toEqual([])
    expect(activeA()).toBe(false)
    expect(x.copies()).toBe(copies)
    expect(x.bodies(x.chat())).toContain('hello')
  })

  it('copies the mention when its chat, left meanwhile, is open again by the time its Flow answers copy_mention', async () => {
    const x = await setup(path, { a: 'copy_mention', b: 'invoke_ai' })
    expect(await x.start.send('hello')).toBe(true)
    await settle()
    const chat = x.chat()
    x.start.startNew()
    await settle()
    await x.session.selectChat(chat)
    await settle()
    expect(x.session.state.activeChatId).toBe(chat)
    x.flowA.resolve()
    await settle()
    expect(x.copies()).toBe(1)
    expect(x.runs()).toEqual([])
  })

  it('takes a failed settings read as none: no AI call, the message stays and the chat goes on', async () => {
    const x = await setup(path)
    expect(await x.start.send('hello')).toBe(true)
    await settle()
    x.flowA.reject(new Error('offline'))
    await settle()
    expect(x.runs()).toEqual([])
    expect(x.bodies(x.chat())).toContain('hello')
    expect(await x.start.send('again')).toBe(true)
    await settle()
    expect(x.bodies(x.chat())).toContain('again')
    expect(x.runs()).toEqual([])
  })

  it('runs on the answer of its own Flow after the screen moved to a Flow set to none', async () => {
    const x = await setup(path, { a: 'invoke_ai', b: 'none' })
    x.session.selectProvider('sonnet')
    expect(await x.start.send('hello')).toBe(true)
    await settle()
    const chat = x.chat()
    await x.session.setScope(FLOW_B)
    await settle()
    expect(x.session.state.settings.sendAction).toBe('none')
    x.flowA.resolve()
    await settle()
    expect(x.runs()).toEqual([[chat, 'sonnet', expect.any(String), 'user_pick', 'read_only']])
    expectFlowBUntouched(x)
  })

  it.each(['none', 'copy_mention'] as const)('neither calls the AI nor copies a mention when its own Flow answers %s after the screen moved to a Flow set to invoke_ai', async (action) => {
    const x = await setup(path, { a: action, b: 'invoke_ai' })
    expect(await x.start.send('hello')).toBe(true)
    await settle()
    await x.session.setScope(FLOW_B)
    await settle()
    expect(x.session.state.settings.sendAction).toBe('invoke_ai')
    x.flowA.resolve()
    await settle()
    expect(x.runs()).toEqual([])
    expect(x.copies()).toBe(0)
    expect(activeA()).toBe(false)
    expectFlowBUntouched(x)
  })

  it.each(['while it is stored', 'after it is stored'] as const)('a stop pressed %s, before its Flow answers invoke_ai, keeps the message and starts no AI call', async (when) => {
    const x = await setup(path)
    const post = deferred()
    x.steps.push({ gate: post.promise })
    const sending = x.start.send('hello')
    if (when === 'after it is stored') post.resolve()
    await settle()
    expect(x.session.startStop.value).toBe('none')
    expect(x.start.stopState.value).toBe('available')
    x.start.stopCreate()
    expect(x.start.stopState.value).toBe('requested')
    post.resolve()
    expect(await sending).toBe(true)
    await settle()
    expect(x.runs()).toEqual([])
    x.flowA.resolve()
    await settle()
    expect(x.runs()).toEqual([])
    expect(x.bodies(x.chat())).toContain('hello')
    expect(x.session.state.notice?.code).toBe('start_stopped')
    expect(x.start.stopState.value).toBe('none')
  })

  it('stored before a reload and before its Flow answered, it is sent again with its key after the reload and runs on that answer', async () => {
    signInAs('alice')
    const x = await setup(path)
    x.session.selectProvider('sonnet')
    expect(await x.start.send('hello')).toBe(true)
    await settle()
    const chat = x.chat()
    x.session.dispose()
    const second = await x.open()
    await settle()
    const sent = x.posts().filter((p) => p.body === 'hello')
    expect(sent).toHaveLength(2)
    expect(sent[1].key).toBe(sent[0].key)
    expect(x.bodies(chat).filter((body) => body === 'hello')).toHaveLength(1)
    expect(x.runs()).toEqual([])
    x.flowA.resolve()
    await settle()
    expect(x.runs().map((args) => args.slice(0, 2))).toEqual([[chat, 'sonnet']])
    second.session.dispose()
  })
})

describe('a stop or a reload before the Flow settings answer', () => {
  it('a stop pressed while the new chat is made keeps the message and starts no AI call once the settings answer invoke_ai', async () => {
    const x = await setup('new chat')
    const create = deferred()
    x.creates.push(create.promise)
    const sending = x.start.send('hello')
    await settle()
    expect(x.start.stopState.value).toBe('available')
    x.start.stopCreate()
    create.resolve()
    expect(await sending).toBe(true)
    await settle()
    x.flowA.resolve()
    await settle()
    expect(x.runs()).toEqual([])
    expect(x.bodies(x.chat())).toEqual(['hello'])
    expect(x.session.state.notice?.code).toBe('start_stopped')
  })

  it('a kept message of an open chat sent again after a reload calls the AI on its own Flow answer', async () => {
    signInAs('alice')
    const x = await setup('open chat')
    x.session.selectProvider('sonnet')
    x.steps.push({ gate: new Promise(() => {}) })
    void x.start.send('hello')
    await settle()
    x.session.dispose()
    const second = await x.open()
    await settle()
    expect(x.posts().filter((p) => p.body === 'hello')).toHaveLength(2)
    expect(x.bodies(A1)).toContain('hello')
    expect(x.runs()).toEqual([])
    x.flowA.resolve()
    await settle()
    expect(x.runs().map((args) => args.slice(0, 2))).toEqual([[A1, 'sonnet']])
    second.session.dispose()
  })

  it('a first message kept over a reload and tried again calls the AI on its Flow answer', async () => {
    signInAs('alice')
    const x = await setup('new chat')
    x.creates.push(new Promise(() => {}))
    void x.start.send('hello')
    await settle()
    x.session.dispose()
    const second = await x.open()
    const [kept] = second.session.state.pending
    expect(kept).toMatchObject({ body: 'hello', failed: true })
    expect(await second.start.retry(kept.localId)).toBe(true)
    await settle()
    expect(x.bodies(x.chat())).toEqual(['hello'])
    expect(x.runs()).toEqual([])
    x.flowA.resolve()
    await settle()
    expect(x.runs().map((args) => args.slice(0, 2))).toEqual([[x.chat(), 'opus']])
    second.session.dispose()
  })
})
