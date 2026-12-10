import { beforeEach, describe, expect, it } from 'vitest'
import { closeAllCardMemoWindows } from '@/features/designer/inspector/features/cardMemo/useCardMemoWindows'
import { CARD_MEMOS_PATH } from '@testkit/seed/features/designer/inspector/features/cardMemo/cardMemoServer'
import {
  memoByTest,
  memoIsDisabled,
  memoLines,
  mountMemoCard,
  memoPress,
  serveMemoCard,
  memoTextOf,
  memoTypeInto,
} from '@testkit/seed/features/designer/inspector/features/cardMemo/cardMemoScreen'

beforeEach(() => {
  closeAllCardMemoWindows()
})

describe('the card memos of a confirmed (revision) view', () => {
  it('a running or rewound Flow writes, saves and reads its memos again', async () => {
    const server = serveMemoCard()
    const frame = await mountMemoCard({ viewMode: 'revision' })
    expect(memoLines()).toHaveLength(2)
    expect(memoIsDisabled('designer-inspector-memo')).toBe(false)
    const first = memoLines()[0]!
    expect(memoIsDisabled('card-memo-edit', first)).toBe(false)
    expect(memoIsDisabled('card-memo-remove', first)).toBe(false)
    await memoPress(memoByTest('designer-inspector-memo'))
    await memoTypeInto('card-memo-title-input', '재작업 지시')
    await memoTypeInto('card-memo-body-input', '반려 사유를 반영할 것')
    await memoPress(memoByTest('card-memo-ai-ref-toggle'))
    const reads = server.list.requests.length
    await memoPress(memoByTest('card-memo-save'))
    expect(server.create.requests.map((request) => [request.path, request.body])).toEqual([[CARD_MEMOS_PATH, { title: '재작업 지시', body: '반려 사유를 반영할 것', ai_ref: true }]])
    expect(server.list.requests.length).toBe(reads + 1)
    expect(memoLines().map((item) => [item.getAttribute('data-memo'), !!memoByTest('card-memo-ai-ref', item)])).toEqual([
      ['m1', true],
      ['m2', false],
      ['m3', true],
    ])
    await memoPress(memoByTest('card-memo-close'))
    await memoPress(memoByTest('card-memo-edit', memoLines()[2]!))
    await memoTypeInto('card-memo-body-input', '반려 사유와 메모를 반영할 것')
    await memoPress(memoByTest('card-memo-save'))
    expect(server.update.requests.map((request) => [request.path, request.body])).toEqual([[`${CARD_MEMOS_PATH}/m3`, { body: '반려 사유와 메모를 반영할 것' }]])
    // Selected again (a remount reads the server list) the saved memo is there.
    frame.unmount()
    closeAllCardMemoWindows()
    await mountMemoCard({ viewMode: 'revision' })
    await memoPress(memoByTest('card-memo-open', memoLines()[2]!))
    expect(memoTextOf(memoByTest('card-memo-read'))).toBe('반려 사유와 메모를 반영할 것')
  })
})
