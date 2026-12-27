import { afterEach, describe, expect, it } from 'vitest'
import { draftIntent, draftUserId, loadDraft, loadDraftImages, loadDraftTexts, saveDraft, saveDraftTexts, type DraftOwner } from '@/features/conversation/drafts'
import { buildQuickBody } from '@/features/conversation/quickMessages/quickMarkup'
import { conversationRequestError, conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { imageFile, imageIdOf, pasteInto, restoreImageWork, serveMessageImages } from '@testkit/seed/features/conversation/messageImageComposer'
import { rawText, serveMessageTexts, textIdOf } from '@testkit/seed/features/conversation/messageTextComposer'
import { callsOf, mountPanel, PANEL_SCOPE, type MountedPanel } from '@testkit/seed/features/conversation/panelMount'
import { SEND_SCOPE, setupSend } from '@testkit/seed/features/conversation/sendFlowSetup'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

// [+] opens the unsent new chat again instead of a blank one. What became a chat never comes back with it, and what is
// sent from it never goes into a chat that was made from the same draft before.
afterEach(() => restoreImageWork())

const A = 'p.m.0001.0002-CH'
const FIRST_NEW = 'p.m.0001.0010-CH'
const oneChat = () => ({
  chats: [{ id: A, title: 'Auth bug', updatedAt: '2026-10-06T09:00:00Z' }],
  turns: { [A]: [conversationTurn(1, 'user', 'look')] },
})

const LONG = 'a'.repeat(1001)
/** A text file as another window stored it in a draft. */
const storedText = (n: number) => ({ textId: textIdOf(n), name: '', size: 2000, chars: 2000, lines: 21, head: `head ${n}`, url: rawText(n).url })

const scope = () => ({ userId: draftUserId(), ...PANEL_SCOPE })
const ownerOf = (intentId: string): DraftOwner => ({ ...scope(), intentId, chatId: null })
const currentOwner = () => ownerOf(draftIntent(scope()))
const inputOf = (panel: MountedPanel) => (panel.find('conv-input').element as HTMLTextAreaElement).value
const createIntents = (panel: MountedPanel) => callsOf(panel.calls, 'createChat').map((args) => (args[2] as { clientRequestId: string }).clientRequestId)
const refuse = (panel: MountedPanel, method: 'createChat' | 'postTurn', status: number) =>
  panel.once(method, async () => { throw conversationRequestError(status, 'refused') })

async function plus(panel: MountedPanel) {
  await panel.find('conv-new-btn').trigger('click')
  await settle()
}

async function submit(panel: MountedPanel, text?: string) {
  if (text !== undefined) await panel.find('conv-input').setValue(text)
  await panel.find('conv-composer').trigger('submit')
  await settle()
}

async function openFirstChat(panel: MountedPanel) {
  await panel.find('conv-list-btn').trigger('click')
  await panel.findAll('conv-list-item')[0].trigger('click')
  await settle()
}

describe('[+] with an unsent new chat stored', () => {
  it('opens its text again after a reload', async () => {
    const before = await mountPanel(oneChat())
    await plus(before)
    await before.find('conv-input').setValue('half written')
    const written = currentOwner()
    before.wrapper.unmount()
    const panel = await mountPanel(oneChat())
    expect(inputOf(panel)).toBe('') // the newest chat opens, as before
    await plus(panel)
    expect(inputOf(panel)).toBe('half written')
    expect(currentOwner()).toEqual(written)
  })

  it('opens its text again after another chat was opened', async () => {
    const panel = await mountPanel(oneChat())
    await plus(panel)
    await panel.find('conv-input').setValue('half written')
    await openFirstChat(panel)
    expect(inputOf(panel)).toBe('')
    await plus(panel)
    expect(inputOf(panel)).toBe('half written')
  })

  it.each([['attached image', 'conv-image', ''], ['pasted text file', 'text-chip', LONG]])('opens its %s again after a reload when there is no text', async (_case, shown, text) => {
    serveMessageImages()
    serveMessageTexts()
    const before = await mountPanel(oneChat())
    await plus(before)
    pasteInto(before.wrapper, text ? [] : [imageFile()], text)
    await settle()
    before.wrapper.unmount()
    const panel = await mountPanel(oneChat())
    expect(panel.findAll(shown)).toHaveLength(0)
    await plus(panel)
    expect(panel.findAll(shown)).toHaveLength(1)
  })

  it('shows the text file another window stored in the blank new chat already on screen', async () => {
    serveMessageTexts()
    const panel = await mountPanel()
    saveDraftTexts(currentOwner(), [storedText(5)])
    await plus(panel)
    expect(panel.findAll('text-chip')).toHaveLength(1)
  })

  it('looks at the draft of this window first and then at the stored current one, which it makes its own', async () => {
    const panel = await mountPanel(oneChat())
    const own = currentOwner()
    const other = ownerOf(draftIntent(scope(), true))
    saveDraft(other, 'from another window')
    await plus(panel)
    expect(inputOf(panel)).toBe('from another window')
    await openFirstChat(panel)
    draftIntent(scope(), true)
    saveDraft(own, 'an older draft')
    await plus(panel)
    expect(inputOf(panel)).toBe('from another window')
    expect(currentOwner()).toEqual(other)
  })

  it('shows what another window stored in the blank new chat already on screen', async () => {
    const panel = await mountPanel()
    saveDraft(currentOwner(), 'from another window')
    await plus(panel)
    expect(inputOf(panel)).toBe('from another window')
  })

  it('opens a new blank one when neither text nor an image is stored', async () => {
    const panel = await mountPanel(oneChat())
    await plus(panel)
    const blank = currentOwner()
    await panel.find('conv-input').setValue('typed')
    await panel.find('conv-input').setValue('')
    await plus(panel)
    expect(inputOf(panel)).toBe('')
    expect(currentOwner()).not.toEqual(blank)
  })
})

describe('[+] while the first message of the new chat is on its way', () => {
  // While the chat is being made the button is off; opening another chat turns it on again.
  it.each([['createChat', true], ['postTurn', false]] as const)('opens a blank one during %s and the send ends as it would', async (method, viaOther) => {
    const panel = await mountPanel(oneChat())
    await plus(panel)
    const answer = deferred()
    panel.once(method, async (...args: unknown[]) => {
      await answer.promise
      return (panel.source[method] as (...given: unknown[]) => unknown)(...args)
    })
    await submit(panel, 'on its way')
    if (viaOther) await openFirstChat(panel)
    await plus(panel)
    expect(inputOf(panel)).toBe('')
    answer.resolve()
    await settle()
    expect(panel.data.chats).toHaveLength(2)
    expect(panel.data.turns[panel.data.chats[0].id].map((turn) => turn.body)).toEqual(['on its way'])
    await plus(panel)
    expect(inputOf(panel)).toBe('')
  })

  it('opens a blank one in another window too', async () => {
    const sender = await mountPanel()
    const other = await mountPanel(oneChat())
    sender.once('createChat', () => new Promise(() => undefined))
    await submit(sender, 'on its way')
    await plus(other)
    expect(inputOf(other)).toBe('')
  })
})

describe('a chat made from the draft before', () => {
  it('does not get what another window wrote in the same draft', async () => {
    const first = await mountPanel()
    const second = await mountPanel()
    await submit(first, 'one')
    await second.find('conv-input').setValue('two')
    await plus(second)
    expect(inputOf(second)).toBe('two')
    await submit(second)
    expect(callsOf(second.calls, 'postTurn')).toContainEqual([FIRST_NEW, expect.objectContaining({ body: 'two' })])
    expect(createIntents(second)).toHaveLength(1)
    expect(createIntents(second)).not.toEqual(createIntents(first))
  })

  it('does not get it without [+] either', async () => {
    const first = await mountPanel()
    const second = await mountPanel()
    await submit(first, 'one')
    await submit(second, 'two')
    expect(createIntents(second)).toHaveLength(1)
    expect(createIntents(second)).not.toEqual(createIntents(first))
  })

  it.each([['the same window', false], ['another window', true]])(
    'is asked for again when a create that failed is tried again after [+] in %s', async (_case, elsewhere) => {
      const failed = await mountPanel()
      const again = elsewhere ? await mountPanel() : failed
      refuse(failed, 'createChat', 503)
      await submit(failed, 'hello')
      await plus(again)
      expect(inputOf(again)).toBe('hello')
      await submit(again)
      const intents = [...new Set([...createIntents(failed), ...createIntents(again)])]
      expect(callsOf(again.calls, 'postTurn')).toHaveLength(1)
      expect(intents).toHaveLength(1)
    })

  /** 'hello' fails, then 'hello world' written in its place makes the chat with the same create intent (returned). */
  async function madeByAnotherText(panel: MountedPanel): Promise<string> {
    refuse(panel, 'createChat', 503)
    await submit(panel, 'hello')
    await submit(panel, 'hello world')
    const [intent, ...others] = new Set(createIntents(panel))
    expect(others).toEqual([])
    expect(callsOf(panel.calls, 'postTurn')).toHaveLength(1)
    return intent
  }

  it.each([['after [+]', true], ['without [+]', false]])(
    'does not get the words of a failed try it was not made for, sent from another window %s', async (_case, viaPlus) => {
      const first = await mountPanel()
      const second = await mountPanel()
      const intent = await madeByAnotherText(first)
      await second.find('conv-input').setValue('hello')
      if (viaPlus) await plus(second)
      expect(inputOf(second)).toBe('hello')
      await submit(second)
      expect(callsOf(second.calls, 'postTurn')).toHaveLength(1)
      expect(createIntents(second)).toEqual([expect.any(String)])
      expect(createIntents(second)).not.toContain(intent)
    })

  it.each([['that failed', true], ['that made it', false]])(
    'does not get the same words written again in the window %s', async (_case, inFailed) => {
      const failed = await mountPanel()
      const maker = await mountPanel()
      const draft = currentOwner()
      refuse(failed, 'createChat', 503)
      await submit(failed, 'hello')
      await submit(maker, 'hello')
      const [intent] = createIntents(maker)
      expect(createIntents(failed)).toContain(intent)
      const writer = inFailed ? failed : maker
      if (!inFailed) {
        saveDraft(draft, 'hello')
        await plus(maker)
        expect(inputOf(maker)).toBe('hello')
      }
      const before = callsOf(writer.calls, 'postTurn').length
      await submit(writer, 'hello')
      expect(callsOf(writer.calls, 'postTurn')).toHaveLength(before + 1)
      expect(createIntents(writer).at(-1)).not.toBe(intent)
      expect(writer.findAll('tl-retry')).toHaveLength(0)
    })

  // The failed try went along into the chat made: its retry goes there, and a new chat of the same words asks for its own.
  it.each([['the retry of its bubble goes to the chat made', true], ['the same words typed in a new chat get their own create intent', false]])(
    'after a reload with the failed try still kept: %s', async (_case, viaBubble) => {
      const before = await mountPanel()
      const intent = await madeByAnotherText(before)
      before.wrapper.unmount()
      const panel = await mountPanel({ chats: before.data.chats, turns: before.data.turns })
      expect(panel.findAll('tl-retry')).toHaveLength(1)
      if (viaBubble) {
        await panel.find('tl-retry').trigger('click')
        await settle()
      } else {
        await plus(panel)
        await submit(panel, 'hello')
      }
      expect(callsOf(panel.calls, 'postTurn')).toEqual([[viaBubble ? FIRST_NEW : expect.any(String), expect.objectContaining({ body: 'hello' })]])
      expect(createIntents(panel)).toEqual(viaBubble ? [] : [expect.not.stringMatching(intent)])
    })
})

describe('a new chat that was made but whose first message failed', () => {
  it('keeps the text in that chat only', async () => {
    const panel = await mountPanel()
    const draft = currentOwner()
    refuse(panel, 'postTurn', 422)
    await submit(panel, 'hello')
    expect(inputOf(panel)).toBe('hello')
    expect(loadDraft(draft)).toBe('')
    await plus(panel)
    expect(inputOf(panel)).toBe('')
    await openFirstChat(panel)
    expect(inputOf(panel)).toBe('hello')
  })

  it('keeps the image in that chat only', async () => {
    serveMessageImages()
    const panel = await mountPanel()
    const draft = currentOwner()
    pasteInto(panel.wrapper, [imageFile()])
    await settle()
    refuse(panel, 'postTurn', 422)
    await submit(panel, 'look')
    expect(panel.findAll('conv-image')).toHaveLength(1)
    expect(loadDraftImages({ ...draft, chatId: FIRST_NEW })).toEqual([imageIdOf(1)])
    expect(loadDraftImages(draft)).toEqual([])
    await plus(panel)
    expect(panel.findAll('conv-image')).toHaveLength(0)
  })

  it('keeps the text file in that chat only, and leaves the one another window stored meanwhile', async () => {
    serveMessageTexts()
    const panel = await mountPanel()
    const draft = currentOwner()
    const textIds = (owner: DraftOwner) => loadDraftTexts(owner).map((text) => text.textId)
    pasteInto(panel.wrapper, [], LONG)
    await settle()
    expect(textIds(draft)).toEqual([textIdOf(1)])
    const answer = deferred<{ id: string; title: string; updatedAt: null }>()
    panel.once('createChat', () => answer.promise)
    refuse(panel, 'postTurn', 422)
    await submit(panel)
    saveDraftTexts(draft, [...loadDraftTexts(draft), storedText(5)])
    answer.resolve({ id: FIRST_NEW, title: 'new', updatedAt: null })
    await settle()
    expect(panel.findAll('text-chip-remove')).toHaveLength(1)
    expect(textIds({ ...draft, chatId: FIRST_NEW })).toEqual([textIdOf(1)])
    expect(textIds(draft)).toEqual([textIdOf(5)])
  })

  it('does not come back when the chat was made by the retry of the bubble', async () => {
    serveMessageImages()
    const panel = await mountPanel()
    pasteInto(panel.wrapper, [imageFile()])
    await settle()
    refuse(panel, 'createChat', 503)
    await submit(panel, 'look')
    refuse(panel, 'postTurn', 422)
    await panel.find('tl-retry').trigger('click')
    await settle()
    expect(callsOf(panel.calls, 'postTurn')).toHaveLength(1)
    await plus(panel)
    expect(inputOf(panel)).toBe('')
    expect(panel.findAll('conv-image')).toHaveLength(0)
  })

  it('does not come back after a reload during the send', async () => {
    const before = await mountPanel()
    before.once('postTurn', () => new Promise(() => undefined))
    await submit(before, 'on its way')
    before.wrapper.unmount()
    const panel = await mountPanel({ chats: before.data.chats, turns: before.data.turns })
    await plus(panel)
    expect(inputOf(panel)).toBe('')
  })

  it('leaves the same words another window saved later', async () => {
    const panel = await mountPanel()
    const draft = currentOwner()
    refuse(panel, 'postTurn', 422)
    await submit(panel, 'hello')
    saveDraft(draft, 'hello')
    await plus(panel)
    expect(inputOf(panel)).toBe('hello')
    expect(currentOwner()).toEqual(draft)
  })

  it('leaves the same words another window saved while the chat was being made', async () => {
    const panel = await mountPanel()
    const draft = currentOwner()
    const answer = deferred<{ id: string; title: string; updatedAt: null }>()
    panel.once('createChat', () => answer.promise)
    refuse(panel, 'postTurn', 422)
    await submit(panel, 'hello')
    saveDraft(draft, 'hello')
    answer.resolve({ id: FIRST_NEW, title: 'new', updatedAt: null })
    await settle()
    await plus(panel)
    expect(inputOf(panel)).toBe('hello')
  })
})

describe('what a first send takes out of the draft once its chat is made', () => {
  /** A chat start without a screen whose draft holds `typed` and whose posts are refused. */
  async function refusedPost(typed: string) {
    const x = await setupSend()
    const owner: DraftOwner = { ...SEND_SCOPE, userId: draftUserId(), intentId: x.start.draftIntentId.value!, chatId: null }
    saveDraft(owner, typed)
    x.refuse('postTurn', 422, 'refused')
    return { ...x, owner }
  }

  it('the typed text of a message sent with quick messages', async () => {
    const { start, owner } = await refusedPost('hello')
    expect(await start.send(buildQuickBody('hello', [{ kind: 'once', title: 'Short', message: 'Be brief' }]))).toBe(false)
    expect(loadDraft(owner)).toBe('')
  })

  it('not a text that is not in the message', async () => {
    const { start, owner } = await refusedPost('typed after the failure')
    expect(await start.send('hello')).toBe(false)
    expect(loadDraft(owner)).toBe('typed after the failure')
  })

  it('not the typed text next to a voice message', async () => {
    const { start, owner } = await refusedPost('hello')
    expect(await start.send('hello', { owner, body: 'hello', revision: -1, audio: 'audio-1' })).toBe(false)
    expect(loadDraft(owner)).toBe('hello')
  })
})
