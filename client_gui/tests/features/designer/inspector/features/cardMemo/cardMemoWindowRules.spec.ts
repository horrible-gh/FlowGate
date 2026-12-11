import { beforeEach, describe, expect, it } from 'vitest'
import { closeAllCardMemoWindows } from '@/features/designer/inspector/features/cardMemo/useCardMemoWindows'
import { apiFake } from '@testkit/network/apiFake'
import { CARD_MEMOS_PATH, CARD_MEMO_CREATE_ROUTE, cardMemoRow, memoRefusal } from '@testkit/seed/features/designer/inspector/features/cardMemo/cardMemoServer'
import {
  memoByTest,
  memoIsDisabled,
  memoLineIds,
  memoLines,
  memoWindowIds,
  mountMemoCard,
  memoPress,
  serveMemoCard,
  memoTextOf,
  memoTypeInto,
} from '@testkit/seed/features/designer/inspector/features/cardMemo/cardMemoScreen'

/** A character beyond the BMP: one code point, two UTF-16 units. */
const EMOJI = '\u{1F600}'

beforeEach(() => {
  closeAllCardMemoWindows()
})

describe('what a card memo window sends and refuses', () => {
  it('a title and a body of emoji at the server limits are sent; the counter counts code points; one more is refused', async () => {
    const server = serveMemoCard()
    await mountMemoCard()
    await memoPress(memoByTest('designer-inspector-memo'))
    await memoTypeInto('card-memo-title-input', EMOJI.repeat(201))
    expect(memoTextOf(memoByTest('card-memo-title-error'))).toBe('제목은 200자까지 쓸 수 있습니다.')
    await memoTypeInto('card-memo-body-input', EMOJI.repeat(20001))
    expect(memoTextOf(memoByTest('card-memo-body-length'))).toBe('20001/20000자')
    expect(memoByTest('card-memo-body-length')!.classList.contains('is-over')).toBe(true)
    await memoPress(memoByTest('card-memo-save'))
    expect(server.create.requests).toEqual([])
    await memoTypeInto('card-memo-title-input', EMOJI.repeat(101))
    await memoTypeInto('card-memo-body-input', EMOJI.repeat(20000))
    expect(memoTextOf(memoByTest('card-memo-body-length'))).toBe('20000/20000자')
    expect(memoByTest('card-memo-body-length')!.classList.contains('is-over')).toBe(false)
    expect(memoByTest('card-memo-title-error')).toBeNull()
    expect(memoByTest('card-memo-body-error')).toBeNull()
    await memoPress(memoByTest('card-memo-save'))
    expect(server.create.requests.map((request) => request.body)).toEqual([{ title: EMOJI.repeat(101), body: EMOJI.repeat(20000), ai_ref: false }])
  })

  it('a stored memo with a long emoji title and body: turning the AI-reference toggle on sends ai_ref only, nothing is refused', async () => {
    const server = serveMemoCard([cardMemoRow('m1', EMOJI.repeat(200), { body: EMOJI.repeat(20000) }), cardMemoRow('m2', '주의')])
    await mountMemoCard()
    await memoPress(memoByTest('card-memo-edit', memoLines()[0]!))
    expect(memoTextOf(memoByTest('card-memo-body-length'))).toBe('20000/20000자')
    await memoPress(memoByTest('card-memo-ai-ref-toggle'))
    await memoPress(memoByTest('card-memo-save'))
    expect(memoByTest('card-memo-title-error')).toBeNull()
    expect(memoByTest('card-memo-body-error')).toBeNull()
    expect(server.update.requests.map((request) => [request.path, request.body])).toEqual([[`${CARD_MEMOS_PATH}/m1`, { ai_ref: true }]])
    expect(memoByTest('card-memo-window-ai-ref')).not.toBeNull()
  })

  it('a change checks only the fields it sends: a stored body the form would refuse does not stop an ai_ref change', async () => {
    const server = serveMemoCard([cardMemoRow('m1', '배경', { body: 'a'.repeat(20001) }), cardMemoRow('m2', '주의')])
    await mountMemoCard()
    await memoPress(memoByTest('card-memo-edit', memoLines()[0]!))
    await memoPress(memoByTest('card-memo-ai-ref-toggle'))
    await memoPress(memoByTest('card-memo-save'))
    expect(server.update.requests.map((request) => [request.path, request.body])).toEqual([[`${CARD_MEMOS_PATH}/m1`, { ai_ref: true }]])
    expect(memoIsDisabled('card-memo-save')).toBe(true)
  })

  it('nothing changed: the save button stays disabled and sends nothing', async () => {
    const server = serveMemoCard()
    await mountMemoCard()
    await memoPress(memoByTest('card-memo-edit', memoLines()[0]!))
    expect(memoIsDisabled('card-memo-save')).toBe(true)
    await memoPress(memoByTest('card-memo-save'))
    expect(server.update.requests).toEqual([])
    await memoTypeInto('card-memo-body-input', '바뀐 본문')
    expect(memoIsDisabled('card-memo-save')).toBe(false)
  })

  it('422 under its field with the server message', async () => {
    serveMemoCard()
    await mountMemoCard()
    await memoPress(memoByTest('designer-inspector-memo'))
    await memoTypeInto('card-memo-title-input', '제목')
    const refused = apiFake.on(CARD_MEMO_CREATE_ROUTE, memoRefusal(422, 'invalid_request', '본문이 깁니다', { errors: [{ field: 'body', reason: 'too_long', max: 20000 }] }))
    await memoPress(memoByTest('card-memo-save'))
    expect(refused.requests.map((request) => request.body)).toEqual([{ title: '제목', body: '', ai_ref: false }])
    expect(memoTextOf(memoByTest('card-memo-body-error'))).toBe('본문은 20000자까지 쓸 수 있습니다. — 본문이 깁니다')
  })

  it('404 memo_not_found on a change: the memo is gone, the list is read again', async () => {
    const server = serveMemoCard()
    await mountMemoCard()
    await memoPress(memoByTest('card-memo-edit', memoLines()[1]!))
    await memoTypeInto('card-memo-title-input', '바뀐 제목')
    // Deleted elsewhere: the server no longer has it, so the change is answered memo_not_found.
    server.stored = server.stored.slice(0, 1)
    const reads = server.list.requests.length
    await memoPress(memoByTest('card-memo-save'))
    expect(server.update.requests.map((request) => request.path)).toEqual([`${CARD_MEMOS_PATH}/m2`])
    expect(server.list.requests.length).toBe(reads + 1)
    expect(memoTextOf(memoByTest('card-memo-failure'))).toBe('메모가 이미 없습니다.')
    expect(memoLineIds()).toEqual(['m1'])
  })

  it.each([
    [409, 'flow_disposed', '폐기된 플로우라 메모를 바꿀 수 없습니다.'],
    [409, 'card_memos_unavailable', '서버가 카드 메모를 지원하지 않습니다.'],
    [403, 'flow_access_denied', '메모를 다룰 권한이 없습니다.'],
  ])('%s %s: told in the window with the server message', async (status, code, words) => {
    serveMemoCard()
    await mountMemoCard()
    await memoPress(memoByTest('designer-inspector-memo'))
    await memoTypeInto('card-memo-title-input', '제목')
    const refused = apiFake.on(CARD_MEMO_CREATE_ROUTE, memoRefusal(status, code, '서버 안내'))
    await memoPress(memoByTest('card-memo-save'))
    expect(refused.requests).toHaveLength(1)
    expect(memoTextOf(memoByTest('card-memo-failure'))).toBe(`${words} — 서버 안내`)
    expect(memoWindowIds()).toEqual([''])
  })
})
