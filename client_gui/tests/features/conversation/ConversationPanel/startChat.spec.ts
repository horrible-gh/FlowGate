import { describe, expect, it } from 'vitest'
import { draftIntent, draftKey, draftUserId, loadDraft, saveDraft, type DraftOwner } from '@/features/conversation/drafts'
import { conversationRequestError, conversationTurn } from '@testkit/seed/features/conversation/conversationSourceFake'
import { callsOf, mountPanel, PANEL_SCOPE } from '@testkit/seed/features/conversation/panelMount'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'

const A = 'p.m.0001.0002-CH'
// The id the source fake gives a chat created in a Flow that has none, and in a Flow that has two.
const FIRST_NEW = 'p.m.0001.0010-CH'
const THIRD_CHAT = 'p.m.0001.0012-CH'
const FIRST_MESSAGE_CREATE = { autoTitle: true, clientRequestId: expect.any(String) }

const oneChat = () => ({
  chats: [{ id: A, title: '인증 오류 조사', updatedAt: '2026-10-06T09:00:00Z' }],
  turns: { [A]: [conversationTurn(1, 'user', '조사해 줘'), conversationTurn(2, 'ai', '확인했습니다')] },
  participants: [{ key: 'u:test', kind: 'user' as const, displayName: 'test', lastReadSeq: 42 }],
})

const runningBuild = () => ({
  chats: [{ id: A, title: '빌드 확인', updatedAt: '2026-10-06T09:00:00Z' }],
  turns: { [A]: [conversationTurn(1, 'user', '빌드 돌려 줘', '2026-10-06T08:02:00Z'), conversationTurn(2, 'ai', '돌렸습니다', '2026-10-06T08:03:00Z')] },
  runs: { 'run-1': ['running' as const] },
})

describe('starting a chat from the composer', () => {
  it('opens a draft from the header and creates the chat on its first send', async () => {
    const { find, calls } = await mountPanel({
      chats: [{ id: A, title: '인증 오류 조사', updatedAt: '2026-10-06T09:00:00Z' }, { id: 'p.m.0001.0004-CH', title: 'Git 충돌 원인 확인', updatedAt: '2026-10-01T08:00:00Z' }],
      turns: { [A]: [conversationTurn(1, 'user', '조사해 줘')], 'p.m.0001.0004-CH': [conversationTurn(1, 'user', 'git 상태 확인')] },
    })
    await find('conv-new-btn').trigger('click')
    await settle()
    expect(callsOf(calls, 'createChat')).toEqual([])
    expect((find('conv-title-input').element as HTMLInputElement).value).toBe('새 대화')
    expect(find('conv-log-empty').exists()).toBe(true)
    await find('conv-input').setValue('첫 메시지')
    await find('conv-composer').trigger('submit')
    await settle()
    expect(callsOf(calls, 'createChat')).toContainEqual([PANEL_SCOPE, '새 대화', FIRST_MESSAGE_CREATE])
    expect(callsOf(calls, 'postTurn')).toContainEqual([THIRD_CHAT, expect.objectContaining({ body: '첫 메시지' })])
  })

  it('takes the first message of a Flow without chats at once and lets the AI title the chat', async () => {
    const { find, findAll, data, calls } = await mountPanel()
    expect((find('conv-title-input').element as HTMLInputElement).value).toBe('새 대화')
    expect(find('conv-log-empty').text()).toBe('아직 메시지가 없습니다. 아래에서 대화를 시작하세요.')
    const input = find('conv-input')
    expect(input.attributes('disabled')).toBeUndefined()
    await input.setValue('로그인 오류 원인')
    await find('conv-composer').trigger('submit')
    await settle()
    expect(callsOf(calls, 'createChat')).toHaveLength(1)
    expect(data.turns[FIRST_NEW].map((turn) => turn.body)).toEqual(['로그인 오류 원인'])
    expect((input.element as HTMLTextAreaElement).value).toBe('')
    expect(findAll('tl-message').map((message) => message.find('.tl-text').text())).toEqual(['로그인 오류 원인'])
    expect(callsOf(calls, 'createChat')).toContainEqual([PANEL_SCOPE, '새 대화', FIRST_MESSAGE_CREATE])
    expect(callsOf(calls, 'autoTitleChat')).toContainEqual([FIRST_NEW, 'opus'])
    expect((find('conv-title-input').element as HTMLInputElement).value).toBe('AI: 로그인 오류 원인')
    await find('conv-list-btn').trigger('click')
    expect(findAll('conv-list-item').map((item) => item.find('.conv-list-name').text())).toEqual(['AI: 로그인 오류 원인'])
  })

  it('names the chat with a title typed on the draft and does not replace it', async () => {
    const { find, calls } = await mountPanel()
    const title = find('conv-title-input')
    ;(title.element as HTMLInputElement).focus()
    await title.setValue('빌드 정리')
    await title.trigger('blur')
    await find('conv-input').setValue('로그 봐 줘')
    await find('conv-composer').trigger('submit')
    await settle()
    expect(callsOf(calls, 'renameChat')).toEqual([])
    expect(callsOf(calls, 'createChat')).toContainEqual([PANEL_SCOPE, '빌드 정리', { clientRequestId: expect.any(String) }])
    expect(callsOf(calls, 'autoTitleChat')).toEqual([])
    expect((find('conv-title-input').element as HTMLInputElement).value).toBe('빌드 정리')
  })

  it('keeps an AI title that arrives during a title edit when the title field loses focus', async () => {
    const { find, data, calls, once } = await mountPanel()
    const answer = deferred()
    once('autoTitleChat', async (chatId: string) => {
      await answer.promise
      const chat = data.chats.find((candidate) => candidate.id === chatId)!
      chat.title = 'AI: hello'
      chat.autoTitle = { state: 'done', provisionalTitle: '새 대화' }
      return { ...chat }
    })
    await find('conv-input').setValue('hello')
    await find('conv-composer').trigger('submit')
    await settle()
    const title = find('conv-title-input')
    ;(title.element as HTMLInputElement).focus()
    await title.trigger('focus')
    answer.resolve()
    await settle()
    ;(title.element as HTMLInputElement).blur()
    await title.trigger('blur')
    await settle()
    expect(callsOf(calls, 'renameChat')).toEqual([])
    expect((title.element as HTMLInputElement).value).toBe('AI: hello')
  })

  it('keeps the text, the chat and its retry after a failed first send', async () => {
    const { find, calls, once } = await mountPanel()
    once('postTurn', async () => { throw conversationRequestError(422, 'nope') })
    await find('conv-input').setValue('hello')
    await find('conv-composer').trigger('submit')
    await settle()
    expect((find('conv-input').element as HTMLTextAreaElement).value).toBe('hello')
    expect(localStorage.getItem(`flowgate.user.guest.chat.drafts.${FIRST_NEW}`)).toBe('hello')
    expect(find('tl-retry').exists()).toBe(true)
    expect(callsOf(calls, 'autoTitleChat')).toEqual([])
    await find('tl-retry').trigger('click')
    await settle()
    expect(callsOf(calls, 'autoTitleChat')).toHaveLength(1)
  })

  it('shows an empty draft from [+] in an open chat and stores nothing', async () => {
    const { find, findAll, calls } = await mountPanel(oneChat())
    await find('conv-new-btn').trigger('click')
    await settle()
    expect(findAll('tl-message')).toHaveLength(0)
    expect(find('conv-participants').exists()).toBe(false)
    expect(document.activeElement).toBe(find('conv-input').element)
    await find('conv-list-btn').trigger('click')
    await findAll('conv-list-item')[0].trigger('click')
    await settle()
    expect(callsOf(calls, 'createChat')).toEqual([])
    expect((find('conv-title-input').element as HTMLInputElement).value).toBe('인증 오류 조사')
  })

  it('cannot start a chat in read-only mode', async () => {
    const { find } = await mountPanel({}, { readOnly: true })
    expect(find('conv-input').attributes('disabled')).toBeDefined()
    expect(find('conv-title-input').attributes('disabled')).toBeDefined()
  })
})

describe('retrying a first message whose chat could not be created', () => {
  /** The panel after a first send of 'hello' whose create failed, and the owner of its stored draft. */
  async function failedCreate() {
    const panel = await mountPanel({}, {}, {}, (fake) => {
      fake.once('createChat', async () => { throw conversationRequestError(503, 'down') })
    })
    const scope = { userId: draftUserId(), ...PANEL_SCOPE }
    const owner: DraftOwner = { ...scope, intentId: draftIntent(scope), chatId: null }
    await panel.find('conv-input').setValue('hello')
    await panel.find('conv-composer').trigger('submit')
    await settle()
    expect(loadDraft(owner)).toBe('hello')
    return { panel, owner }
  }

  async function retry(panel: Awaited<ReturnType<typeof mountPanel>>) {
    await panel.find('tl-retry').trigger('click')
    await settle()
    expect(callsOf(panel.calls, 'postTurn')).toHaveLength(1)
    return (panel.find('conv-input').element as HTMLTextAreaElement).value
  }

  it('leaves the text neither in the input nor in the store', async () => {
    const { panel, owner } = await failedCreate()
    expect(await retry(panel)).toBe('')
    expect(loadDraft(owner)).toBe('')
  })

  it('leaves the same text another window saved later in the store', async () => {
    const { panel, owner } = await failedCreate()
    saveDraft(owner, 'hello')
    expect(await retry(panel)).toBe('')
    expect(loadDraft(owner)).toBe('hello')
  })

  it('leaves the same text another window saves while the retry is under way in the store', async () => {
    const { panel, owner } = await failedCreate()
    const chat = deferred<{ id: string; title: string; updatedAt: null }>()
    panel.once('createChat', () => chat.promise)
    await panel.find('tl-retry').trigger('click')
    saveDraft(owner, 'hello')
    chat.resolve({ id: FIRST_NEW, title: 'new', updatedAt: null })
    await settle()
    expect(callsOf(panel.calls, 'postTurn')).toHaveLength(1)
    expect(loadDraft(owner)).toBe('hello')
  })

  it.each([['with its stamp', false], ['saved without a stamp', true]])(
    'after a reload leaves the text %s neither in the input nor in the store', async (_case, unstamped) => {
      const { panel, owner } = await failedCreate()
      panel.wrapper.unmount()
      if (unstamped) localStorage.removeItem(`${draftKey(owner)}.stamp`)
      const reloaded = await mountPanel()
      expect((reloaded.find('conv-input').element as HTMLTextAreaElement).value).toBe('hello')
      expect(await retry(reloaded)).toBe('')
      expect(loadDraft(owner)).toBe('')
    })
})

describe('starting a chat while an AI call is in flight or the Flow is gone', () => {
  it('keeps [+] enabled while an AI run is in flight and creates the chat on the first send', async () => {
    const { find, calls } = await mountPanel(runningBuild())
    await find('conv-more-btn').trigger('click')
    await find('conv-invoke-ai').trigger('click')
    await settle()
    expect(find('conv-send').classes()).toContain('is-stop')
    const button = find('conv-new-btn')
    expect(button.attributes('disabled')).toBeUndefined()
    await button.trigger('click')
    await settle()
    expect((find('conv-title-input').element as HTMLInputElement).value).toBe('새 대화')
    await find('conv-input').setValue('다른 이야기')
    await find('conv-composer').trigger('submit')
    await settle()
    expect(callsOf(calls, 'createChat')).toContainEqual([PANEL_SCOPE, '새 대화', FIRST_MESSAGE_CREATE])
  })

  it('keeps the draft text and shows a notice when the Flow was disposed', async () => {
    const { find, calls, once } = await mountPanel(runningBuild())
    once('createChat', async () => { throw conversationRequestError(409, 'disposed', 'conversation_group_disposed') })
    await find('conv-new-btn').trigger('click')
    await find('conv-input').setValue('빌드 다시')
    await find('conv-composer').trigger('submit')
    await settle()
    expect((find('conv-title-input').element as HTMLInputElement).value).toBe('새 대화')
    expect((find('conv-input').element as HTMLTextAreaElement).value).toBe('빌드 다시')
    expect(callsOf(calls, 'postTurn')).toEqual([])
    expect(find('conv-notice').text()).toContain('폐기된 플로우')
  })
})
