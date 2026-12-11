import { DOMWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { closeAllCardMemoWindows } from '@/features/designer/inspector/features/cardMemo/useCardMemoWindows'
import { cardDoc, cardLine, cardNode, reselectCard } from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import { CARD_MEMOS_PATH } from '@testkit/seed/features/designer/inspector/features/cardMemo/cardMemoServer'
import {
  memoAllByTest,
  memoByTest,
  memoIsDisabled,
  memoLineIds,
  memoLines,
  memoWindowIds,
  memoWindows,
  mountMemoCard,
  memoPress,
  serveMemoCard,
  memoTextOf,
  memoTypeInto,
} from '@testkit/seed/features/designer/inspector/features/cardMemo/cardMemoScreen'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  closeAllCardMemoWindows()
})

const barButtons = (win: HTMLElement) => [...win.querySelector('.card-memo-window-bar')!.querySelectorAll('[data-test]')].map((button) => button.getAttribute('data-test'))

describe('opening a card memo in its window', () => {
  it('the header memo button opens a new memo: AI reference off, a missing title is refused before sending; save posts and the list follows', async () => {
    const server = serveMemoCard()
    await mountMemoCard()
    await memoPress(memoByTest('designer-inspector-memo'))
    expect(memoWindows()).toHaveLength(1)
    expect(memoTextOf(memoByTest('card-memo-window-sub'))).toBe('새 메모')
    expect(memoByTest('card-memo-ai-ref-toggle')!.getAttribute('aria-checked')).toBe('false')
    expect(memoByTest('card-memo-delete')).toBeNull()
    expect(memoAllByTest('card-memo-close')).toHaveLength(1)
    await memoPress(memoByTest('card-memo-save'))
    expect(server.create.requests).toEqual([])
    expect(memoTextOf(memoByTest('card-memo-title-error'))).toBe('제목을 입력하세요.')
    await memoTypeInto('card-memo-title-input', ' 결정 사항 ')
    expect(memoByTest('card-memo-title-error')).toBeNull()
    await memoTypeInto('card-memo-body-input', '세부 내용')
    const reads = server.list.requests.length
    await memoPress(memoByTest('card-memo-save'))
    expect(server.create.requests.map((request) => [request.path, request.body])).toEqual([[CARD_MEMOS_PATH, { title: '결정 사항', body: '세부 내용', ai_ref: false }]])
    expect(server.list.requests.length).toBe(reads + 1)
    expect(memoWindowIds()).toEqual(['m3'])
    expect(memoTextOf(memoByTest('card-memo-window-sub'))).toBe('결정 사항')
    expect(memoByTest('card-memo-delete')).not.toBeNull()
    expect(memoLineIds()).toEqual(['m1', 'm2', 'm3'])
  })

  it('the open button reads a memo — its body, delete · edit · close; edit turns it into the form', async () => {
    serveMemoCard()
    await mountMemoCard()
    await memoPress(memoByTest('card-memo-open', memoLines()[0]!))
    expect(memoTextOf(memoByTest('card-memo-window-sub'))).toBe('배경')
    expect(memoByTest('card-memo-window-ai-ref')).not.toBeNull()
    expect(memoTextOf(memoByTest('card-memo-read'))).toBe('배경 본문')
    expect(memoByTest('card-memo-title-input')).toBeNull()
    expect(barButtons(memoWindows()[0]!)).toEqual(['card-memo-delete', 'card-memo-window-edit', 'card-memo-close'])
    await memoPress(memoByTest('card-memo-window-edit'))
    expect(memoByTest('card-memo-read')).toBeNull()
    expect((memoByTest('card-memo-title-input') as HTMLInputElement).value).toBe('배경')
    await memoPress(memoByTest('card-memo-close'))
    expect(memoWindows()).toEqual([])
  })

  it('the line edit button opens the memo as one form — no title line, no "AI reference off" line, no hint — with delete · save · close in that order', async () => {
    serveMemoCard()
    await mountMemoCard()
    await memoPress(memoByTest('card-memo-edit', memoLines()[0]!))
    const win = memoWindows()[0]!
    expect(memoTextOf(memoByTest('card-memo-window-sub'))).toBe('배경')
    expect(memoByTest('card-memo-window-ai-ref')).not.toBeNull()
    expect((memoByTest('card-memo-title-input') as HTMLInputElement).value).toBe('배경')
    expect((memoByTest('card-memo-body-input') as HTMLTextAreaElement).value).toBe('배경 본문')
    expect(win.textContent).not.toContain('AI 참조 안 함')
    expect(win.textContent).not.toContain('8000')
    expect(barButtons(win)).toEqual(['card-memo-delete', 'card-memo-save', 'card-memo-close'])
    expect(memoIsDisabled('card-memo-save')).toBe(true)
    await memoPress(memoByTest('card-memo-close'))
    expect(memoWindows()).toEqual([])
  })

  it('a memo window open to read turns to its form from the line edit button (one window per memo)', async () => {
    serveMemoCard()
    await mountMemoCard()
    await memoPress(memoByTest('card-memo-open', memoLines()[1]!))
    expect(memoByTest('card-memo-read')).not.toBeNull()
    await memoPress(memoByTest('card-memo-edit', memoLines()[1]!))
    expect(memoWindows()).toHaveLength(1)
    expect((memoByTest('card-memo-title-input') as HTMLInputElement).value).toBe('주의')
  })

  it('turning the AI-reference toggle on sends ai_ref only; the header chip and the list follow', async () => {
    const server = serveMemoCard()
    await mountMemoCard()
    await memoPress(memoByTest('card-memo-edit', memoLines()[1]!))
    expect(memoByTest('card-memo-window-ai-ref')).toBeNull()
    await memoPress(memoByTest('card-memo-ai-ref-toggle'))
    await memoPress(memoByTest('card-memo-save'))
    expect(server.update.requests.map((request) => [request.path, request.body])).toEqual([[`${CARD_MEMOS_PATH}/m2`, { ai_ref: true }]])
    expect(memoByTest('card-memo-window-ai-ref')).not.toBeNull()
    expect(memoLines().map((item) => !!memoByTest('card-memo-ai-ref', item))).toEqual([true, true])
  })

  it('delete asks first, then DELETE closes the window and the list follows', async () => {
    const server = serveMemoCard()
    await mountMemoCard()
    await memoPress(memoByTest('card-memo-open', memoLines()[0]!))
    await memoPress(memoByTest('card-memo-delete'))
    expect(memoTextOf(memoByTest('card-memo-confirm'))).toContain('이 메모를 삭제할까요?')
    expect(server.remove.requests).toEqual([])
    await memoPress(memoByTest('card-memo-confirm-delete'))
    expect(server.remove.requests.map((request) => request.path)).toEqual([`${CARD_MEMOS_PATH}/m1`])
    expect(memoWindows()).toEqual([])
    expect(memoLineIds()).toEqual(['m2'])
  })

  // A modeless window closes only by its own × or close button, never by a selection change or Esc.
  it('a memo window stays with its draft when the card is unselected or another is selected; Esc keeps it; it saves to its own card', async () => {
    const server = serveMemoCard()
    const frame = await mountMemoCard()
    await memoPress(memoByTest('designer-inspector-memo'))
    await memoTypeInto('card-memo-title-input', '남길 메모')
    await frame.setProps({ selection: null })
    await settle()
    expect(memoByTest('designer-inspector-memo')).toBeNull()
    expect(memoWindows()).toHaveLength(1)
    expect((memoByTest('card-memo-title-input') as HTMLInputElement).value).toBe('남길 메모')
    await reselectCard(frame, cardNode('gn_u', 'T', [cardLine('instruction', 'T', cardDoc('0012', 'T'), { hasBody: true })]))
    expect(memoWindows()).toHaveLength(1)
    await new DOMWrapper(memoByTest('card-memo-title-input')!).trigger('keydown', { key: 'Escape' })
    await settle()
    expect(memoWindows()).toHaveLength(1)
    await memoPress(memoByTest('card-memo-save'))
    expect(server.create.requests.map((request) => [request.path, request.body])).toEqual([[CARD_MEMOS_PATH, { title: '남길 메모', body: '', ai_ref: false }]])
    expect(memoWindowIds()).toEqual(['m3'])
    await memoPress(memoByTest('card-memo-close'))
    expect(memoWindows()).toEqual([])
  })
})
