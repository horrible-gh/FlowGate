import { beforeEach, describe, expect, it } from 'vitest'
import { closeAllCardMemoWindows } from '@/features/designer/inspector/features/cardMemo/useCardMemoWindows'
import { cardDoc, cardLine, cardNode } from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { CARD_MEMOS_PATH, cardMemoRow, memoRefusal } from '@testkit/seed/features/designer/inspector/features/cardMemo/cardMemoServer'
import {
  memoByTest,
  memoIsDisabled,
  memoLineIds,
  memoLines,
  memoWindows,
  mountMemoCard,
  memoPress,
  serveMemoCard,
  memoTextOf,
} from '@testkit/seed/features/designer/inspector/features/cardMemo/cardMemoScreen'

beforeEach(() => {
  closeAllCardMemoWindows()
})

describe('the card memo lines of the documents tab', () => {
  it('lists the memos in written order as card lines (label · AI reference · title); no section head, count or add button', async () => {
    const server = serveMemoCard()
    await mountMemoCard()
    expect(server.list.requests[0]!.path).toBe(CARD_MEMOS_PATH)
    expect(memoLines().map((item) => [item.getAttribute('data-memo'), memoTextOf(memoByTest('card-memo-title', item)), !!memoByTest('card-memo-ai-ref', item)])).toEqual([
      ['m1', '배경', true],
      ['m2', '주의', false],
    ])
    expect(memoLines().map((item) => memoTextOf(memoByTest('inspector-slot-name', item)))).toEqual(['메모', '메모'])
    expect(memoByTest('card-memo-count')).toBeNull()
    expect(memoByTest('card-memo-add')).toBeNull()
    expect(memoTextOf(memoByTest('card-memo'))).not.toContain('8000')
  })

  it('keeps the whole title and body in the tooltip, the editor and the stored memo; the line shows 30 characters and …', async () => {
    const title = '긴메모😀'.repeat(35)
    const preview = `${Array.from(title).slice(0, 30).join('')}…`
    const body = '원문을 보존합니다.\n'.repeat(1500)
    const server = serveMemoCard([cardMemoRow('long', title, { body, ai_ref: true })])
    await mountMemoCard()
    const item = memoLines()[0]!
    expect(memoByTest('card-memo-title', item)!.textContent).toBe(preview)
    expect(Array.from(memoByTest('card-memo-title', item)!.textContent!).length).toBe(31)
    expect(memoByTest('card-memo-title', item)!.getAttribute('title')).toBe(title)
    expect(['card-memo-open', 'card-memo-edit', 'card-memo-remove'].map((id) => memoByTest(id, item) !== null)).toEqual([true, true, true])
    await memoPress(memoByTest('card-memo-edit', item))
    expect((memoByTest('card-memo-title-input') as HTMLInputElement).value).toBe(title)
    expect((memoByTest('card-memo-body-input') as HTMLTextAreaElement).value).toBe(body)
    expect(server.update.requests).toEqual([])
    expect(server.stored[0]).toMatchObject({ title, body })
  })

  it('no memo: nothing is drawn in the documents tab', async () => {
    serveMemoCard([])
    await mountMemoCard()
    expect(memoIsDisabled('designer-inspector-memo')).toBe(false)
    expect(memoByTest('card-memo')).toBeNull()
  })

  it('the line trash icon asks first, then DELETE; the list follows and an open window of the memo closes', async () => {
    const server = serveMemoCard()
    await mountMemoCard()
    await memoPress(memoByTest('card-memo-open', memoLines()[0]!))
    expect(memoWindows()).toHaveLength(1)
    await memoPress(memoByTest('card-memo-remove', memoLines()[0]!))
    const dialog = document.body.querySelector('.ui-modal-surface')!
    expect(memoTextOf(dialog)).toContain('이 메모를 삭제할까요?')
    expect(memoTextOf(dialog)).toContain('배경')
    expect(server.remove.requests).toEqual([])
    const buttons = [...dialog.querySelectorAll<HTMLElement>('.ui-confirm-actions button')]
    await memoPress(buttons[buttons.length - 1]!)
    expect(server.remove.requests.map((request) => request.path)).toEqual([`${CARD_MEMOS_PATH}/m1`])
    expect(memoWindows()).toEqual([])
    expect(memoLineIds()).toEqual(['m2'])
  })

  it('a failed list read says why and retries', async () => {
    serveMemoCard(undefined, { firstRead: memoRefusal(403, 'flow_access_denied') })
    await mountMemoCard()
    expect(memoTextOf(memoByTest('card-memo-read-error'))).toContain('메모를 다룰 권한이 없습니다.')
    await memoPress(memoByTest('card-memo-retry'))
    expect(memoLines()).toHaveLength(2)
  })

  it('a conflict view lists the memos but changes nothing', async () => {
    serveMemoCard()
    await mountMemoCard({ viewMode: 'revision', ownership: 'conflict' })
    expect(memoLines()).toHaveLength(2)
    expect(memoIsDisabled('designer-inspector-memo')).toBe(true)
    expect(memoByTest('designer-inspector-memo')!.getAttribute('title')).toBe('담당이 겹친 플로우라 메모를 바꿀 수 없습니다')
    const line = memoLines()[0]!
    expect(memoIsDisabled('card-memo-edit', line)).toBe(true)
    expect(memoIsDisabled('card-memo-remove', line)).toBe(true)
    await memoPress(memoByTest('card-memo-open', line))
    expect(memoTextOf(memoByTest('card-memo-read'))).toBe('배경 본문')
    expect(memoIsDisabled('card-memo-window-edit')).toBe(true)
    expect(memoIsDisabled('card-memo-delete')).toBe(true)
    expect(memoIsDisabled('card-memo-close')).toBe(false)
  })

  it('a card not saved yet draws nothing, reads no memos, and its header memo button is disabled', async () => {
    const server = serveMemoCard()
    await mountMemoCard({ node: cardNode('tmp_new', 'T', [cardLine('instruction', 'T', cardDoc('0011', 'T'), { hasBody: true })]) })
    expect(memoIsDisabled('designer-inspector-memo')).toBe(true)
    expect(memoByTest('designer-inspector-memo')!.getAttribute('title')).toBe('저장된 카드에서 메모를 쓸 수 있습니다')
    expect(memoByTest('card-memo')).toBeNull()
    expect(server.list.requests).toEqual([])
  })
})
