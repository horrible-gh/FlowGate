import { describe, expect, it } from 'vitest'
import { memoCreate, memoList } from '@/features/document/api/memo'
import { apiFake } from '@testkit/network/apiFake'
import {
  MEMO_CREATED,
  MEMO_DOC,
  MEMO_FLOW,
  MEMO_LIST_ROUTE,
  SECOND_PAGE_MEMO,
  memoDocumentServer,
  memoRow,
  otherMemos,
} from '@testkit/seed/features/document/api/memoDocumentServer'

const PAGE_QUERY = { project_id: 'flowgate', group_id: MEMO_FLOW, type_code: 'M', limit: '500' }

describe('memo API (v0.1 documents, no new server API)', () => {
  it('lists the memos of a document: its Flow’s M documents whose target is the document', async () => {
    const server = memoDocumentServer([
      memoRow(31, '메모 — 새것', MEMO_DOC, '2026-10-11T13:10:00Z'),
      memoRow(30, '다른 문서 메모', `${MEMO_FLOW}.0001-R`, '2026-10-11T13:20:00Z'),
      memoRow(29, '메모 — 옛것', MEMO_DOC, '2026-10-11T12:00:00Z'),
    ])
    expect(await memoList(MEMO_DOC)).toEqual([
      { docId: `${MEMO_FLOW}.0031-M`, title: '메모 — 새것', updatedAt: '2026-10-11T13:10:00Z' },
      { docId: `${MEMO_FLOW}.0029-M`, title: '메모 — 옛것', updatedAt: '2026-10-11T12:00:00Z' },
    ])
    expect(server.list.requests.map((request) => [request.method, request.path, request.query])).toEqual([['GET', '/api/v1/documents', { ...PAGE_QUERY, offset: '0' }]])
  })

  it('reads the list page after page (offset): a memo past the first 500 rows is found', async () => {
    const server = memoDocumentServer([...otherMemos(500), SECOND_PAGE_MEMO])
    expect(await memoList(MEMO_DOC)).toEqual([{ docId: SECOND_PAGE_MEMO.doc_id, title: '메모 — 둘째 쪽', updatedAt: '2026-10-11T09:00:00Z' }])
    expect(server.offsets()).toEqual([0, 500])
    expect(server.list.requests[1]!.query).toEqual({ ...PAGE_QUERY, offset: '500' })

    // A full page is followed by one more read (it may not be the last); a short or empty page ends the list.
    const exact = memoDocumentServer(otherMemos(1000))
    expect(await memoList(MEMO_DOC)).toEqual([])
    expect(exact.offsets()).toEqual([0, 500, 1000])
  })

  it('a row that comes twice across pages is kept once; the order stays newest first', async () => {
    const newer = { ...SECOND_PAGE_MEMO, doc_id: `${MEMO_FLOW}.0041-M`, updated_at: '2026-10-11T14:00:00Z' }
    const rows = [...otherMemos(499), newer, SECOND_PAGE_MEMO]
    memoDocumentServer(rows)
    // The second page starts a row early (a memo changed between the reads): the first page's last row again.
    apiFake.on(MEMO_LIST_ROUTE, (request) => apiFake.ok(Number(request.query.offset ?? 0) === 0 ? rows.slice(0, 500) : rows.slice(499)))
    expect((await memoList(MEMO_DOC)).map((memo) => memo.docId)).toEqual([newer.doc_id, SECOND_PAGE_MEMO.doc_id])
  })

  it('a page that fails fails the list — it is never read as "no memo"', async () => {
    const server = memoDocumentServer([...otherMemos(500), SECOND_PAGE_MEMO], (offset) => offset === 500)
    await expect(memoList(MEMO_DOC)).rejects.toMatchObject({ response: { status: 500 } })
    expect(server.offsets()).toEqual([0, 500])
    apiFake.on(MEMO_LIST_ROUTE, apiFake.ok({ detail: 'not a list' }))
    await expect(memoList(MEMO_DOC)).rejects.toThrow('memo list answered without rows')
  })

  it('writes a memo the way the v0.1 related-document dialog does (type M, target = the document)', async () => {
    const server = memoDocumentServer([])
    expect(await memoCreate(MEMO_DOC, '  메모 — 토큰 갱신  ')).toBe(MEMO_CREATED)
    expect(server.create.requests.map((request) => [request.method, request.path, request.body])).toEqual([
      [
        'POST',
        '/api/v1/documents/related',
        {
          project_id: 'flowgate',
          type_code: 'M',
          title: '메모 — 토큰 갱신',
          group_id: MEMO_FLOW,
          target_id: MEMO_DOC,
          template: 'default',
          module: 'v02',
        },
      ],
    ])
  })
})
