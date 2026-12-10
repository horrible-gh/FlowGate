import { beforeEach, describe, expect, it } from 'vitest'
import { closeAllDocumentWindows } from '@/features/documentWindow'
import { apiFake } from '@testkit/network/apiFake'
import { conflict } from '@testkit/network/httpErrors'
import {
  MEMO_CREATED,
  MEMO_CREATE_ROUTE,
  MEMO_DOC,
  MEMO_LIST_ROUTE,
  SECOND_PAGE_MEMO,
  memoDocumentServer,
  memoRow,
  otherMemos,
} from '@testkit/seed/features/document/api/memoDocumentServer'
import { MEMO_BUTTON, MEMO_TARGET, mountMemoButton, openedDocumentWindows } from '@testkit/seed/features/designer/inspector/features/memo/memoScreen'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

beforeEach(() => {
  closeAllDocumentWindows()
})

describe('the header memo button of a document', () => {
  it('no memo yet: dim, "write a memo"; a click writes one titled after the card and opens it in its editor', async () => {
    const server = memoDocumentServer([])
    const w = await mountMemoButton()
    await settle()
    const button = w.get(MEMO_BUTTON)
    expect(button.text()).toBe('✎ 메모')
    expect(button.classes()).toContain('is-none')
    expect(button.attributes('title')).toBe('메모 쓰기')

    await button.trigger('click')
    await waitUntil(() => expect(openedDocumentWindows()).toEqual([[MEMO_CREATED, 'edit']]))
    expect(server.create.requests.map((request) => request.body as { title: string; target_id: string })).toMatchObject([{ title: `메모 — ${MEMO_TARGET.title}`, target_id: MEMO_DOC }])
    await waitUntil(() => expect(button.attributes('data-memo')).toBe(MEMO_CREATED))
    expect(button.classes()).not.toContain('is-none')
    expect(button.attributes('title')).toBe('메모 열기')
  })

  it('a memo exists: the click opens the newest one as it reads, and writes nothing', async () => {
    const server = memoDocumentServer([memoRow(2, '메모'), memoRow(1, '메모')])
    const w = await mountMemoButton()
    await settle()
    await w.get(MEMO_BUTTON).trigger('click')
    await waitUntil(() => expect(openedDocumentWindows()).toEqual([[memoRow(2, '메모').doc_id, 'view']]))
    expect(server.create.requests).toEqual([])
  })

  it('a click before the memos are read waits for them, so a memo is never written twice', async () => {
    const server = memoDocumentServer([])
    const read = apiFake.hold()
    apiFake.on(MEMO_LIST_ROUTE, read.reply)
    const w = await mountMemoButton()
    await w.get(MEMO_BUTTON).trigger('click')
    read.release(apiFake.ok([memoRow(5, '')]))
    await waitUntil(() => expect(openedDocumentWindows()).toEqual([[memoRow(5, '').doc_id, 'view']]))
    expect(server.create.requests).toEqual([])
  })

  it('the existing memo on the second page of the list opens as it reads, and nothing is written', async () => {
    const server = memoDocumentServer([...otherMemos(500), SECOND_PAGE_MEMO])
    const w = await mountMemoButton()
    const button = w.get(MEMO_BUTTON)
    await waitUntil(() => expect(button.attributes('data-memo')).toBe(SECOND_PAGE_MEMO.doc_id))
    expect(button.classes()).not.toContain('is-none')
    expect(button.attributes('title')).toBe('메모 열기')

    await button.trigger('click')
    await waitUntil(() => expect(openedDocumentWindows()).toEqual([[SECOND_PAGE_MEMO.doc_id, 'view']]))
    expect(server.create.requests).toEqual([])
    expect(server.offsets()).toEqual([0, 500])
  })

  it('a later page that fails is not "no memo": the click reads again and writes nothing until a read answers', async () => {
    let down = true
    const server = memoDocumentServer([...otherMemos(500), SECOND_PAGE_MEMO], (offset) => down && offset === 500)
    const w = await mountMemoButton()
    const button = w.get(MEMO_BUTTON)
    await waitUntil(() => expect(button.classes()).toContain('is-failed'))
    expect(button.classes()).not.toContain('is-none')
    expect(button.attributes('title')).toBe('메모를 읽지 못했습니다')

    await button.trigger('click')
    await waitUntil(() => expect(server.offsets()).toEqual([0, 500, 0, 500]))
    await settle()
    expect(server.create.requests).toEqual([])
    expect(openedDocumentWindows()).toEqual([])
    expect(button.attributes('title')).toBe('메모를 읽지 못했습니다')

    // Once the pages answer, the same click opens the existing memo (still nothing written).
    down = false
    await button.trigger('click')
    await waitUntil(() => expect(openedDocumentWindows()).toEqual([[SECOND_PAGE_MEMO.doc_id, 'view']]))
    expect(server.create.requests).toEqual([])
    expect(button.classes()).not.toContain('is-failed')
    expect(button.attributes('title')).toBe('메모 열기')
  })

  it('a refused write (the Flow’s AI is working) shows in the tooltip only and opens nothing', async () => {
    memoDocumentServer([])
    const refused = apiFake.on(MEMO_CREATE_ROUTE, conflict())
    const w = await mountMemoButton()
    await settle()
    const button = w.get(MEMO_BUTTON)
    await button.trigger('click')
    await waitUntil(() => expect(button.attributes('title')).toBe('AI가 작업 중이라 지금은 메모를 쓸 수 없습니다'))
    expect(refused.requests).toHaveLength(1)
    expect(button.classes()).toContain('is-failed')
    expect(openedDocumentWindows()).toEqual([])
    expect(w.text()).not.toContain('409')
  })
})
