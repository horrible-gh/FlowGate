import { describe, expect, it } from 'vitest'
import { toDocumentHistory } from '@/features/document'
import { documentHistoryTimeline } from '@/features/documentWindow/documentHistoryModel'

const review = (id: number, at: string | null) => ({ id, verdict: 'pass', finding_count: 0, findings: [], reviewed_at: at })
const rejection = (id: string, at: string | null) => ({ rejection_id: id, reason: `사유 ${id}`, rejected_at: at })

/** A document read as the server answers it: reviews newest first, rejections oldest first. */
function read(reviews: unknown[], rejections: unknown[]) {
  return toDocumentHistory({ doc_id: 'flowgate.v02.0056.0007-TR', ai_review_history: reviews, rejection_history: rejections })
}

const keys = (history: ReturnType<typeof read>) => documentHistoryTimeline(history).map((entry) => entry.key)

describe('review history order', () => {
  it('the mapper keeps the order the server sends: reviews newest first, rejections oldest first', () => {
    const history = read(
      [review(3, '2026-10-09T18:00:00+09:00'), review(2, '2026-10-09T16:00:00+09:00'), review(1, '2026-10-09T14:00:00+09:00')],
      [rejection('r1', '2026-10-09T15:00:00+09:00'), rejection('r2', '2026-10-09T17:00:00+09:00')],
    )
    expect(history.reviews.map((item) => item.id)).toEqual(['3', '2', '1'])
    expect(history.rejections.map((item) => item.id)).toEqual(['r1', 'r2'])
  })

  it('the timeline is newest first across both kinds, from the server order', () => {
    const history = read(
      [review(3, '2026-10-09T18:00:00+09:00'), review(2, '2026-10-09T16:00:00+09:00'), review(1, '2026-10-09T14:00:00+09:00')],
      [rejection('r1', '2026-10-09T15:00:00+09:00'), rejection('r2', '2026-10-09T17:00:00+09:00')],
    )
    expect(keys(history)).toEqual(['ai_review:3', 'reject:r2', 'ai_review:2', 'reject:r1', 'ai_review:1'])
  })

  it('times are compared as instants: a UTC review after a +09:00 rejection of an earlier moment comes first', () => {
    // 09:30Z = 18:30+09:00, later than the 18:00+09:00 rejection, though "2026-10-09T09…" sorts lower as text.
    const history = read([review(2, '2026-10-09T09:30:00Z')], [rejection('r1', '2026-10-09T18:00:00+09:00')])
    expect(keys(history)).toEqual(['ai_review:2', 'reject:r1'])
  })

  it('entries of one moment are newest first within their kind, and reviews come before rejections', () => {
    const at = '2026-10-09T15:00:00+09:00'
    const history = read([review(5, at), review(4, at)], [rejection('r1', at), rejection('r2', '2026-10-09T06:00:00Z')])
    // r2 is the same instant written in UTC; it was stored after r1, so it is the newer one.
    expect(keys(history)).toEqual(['ai_review:5', 'ai_review:4', 'reject:r2', 'reject:r1'])
  })

  it('entries without a time go last: reviews as sent, then rejections newest first', () => {
    const history = read([review(2, null), review(1, null)], [rejection('r1', null), rejection('r2', null), rejection('r3', '2026-10-09T10:00:00+09:00')])
    expect(keys(history)).toEqual(['reject:r3', 'ai_review:2', 'ai_review:1', 'reject:r2', 'reject:r1'])
  })

  it.each([
    ['a new item without a text', { review_id: 1, reason: '' }],
    ['a new item with a null text', { review_id: 1, reason: null }],
    ['an old item with a copied text', { review_id: 1, reason: '검수 본문 복사' }],
    ['an item whose review id is a string', { review_id: '1', reason: '' }],
  ])('a rejection read with a review id is part of that review: %s', (_label, fields) => {
    const history = read(
      [review(2, '2026-10-09T16:00:00+09:00'), review(1, '2026-10-09T14:00:00+09:00')],
      [{ rejection_id: 'r1', rejected_at: '2026-10-09T17:00:00+09:00', ...fields }],
    )
    expect(history.rejections).toMatchObject([{ id: 'r1', reviewId: '1', reason: fields.reason ?? '', byAi: true, corrected: false }])
    expect(keys(history)).toEqual(['ai_review:2', 'ai_review:1'])
  })

  it('an item with neither a text nor a review id is dropped; a rewritten reason is marked', () => {
    const history = read([], [{ rejection_id: 'r1', reason: '' }, { rejection_id: 'r2', review_id: 9, reason: '고친 사유', corrections: [{ previous_reason: '' }] }])
    expect(history.rejections).toMatchObject([{ id: 'r2', corrected: true }])
    expect(keys(history)).toEqual(['reject:r2'])
  })

  it('the same history in any order gives the same timeline when every entry has its own time', () => {
    const reviews = [review(3, '2026-10-09T18:00:00+09:00'), review(2, '2026-10-09T16:00:00+09:00'), review(1, '2026-10-09T14:00:00+09:00')]
    const rejections = [rejection('r1', '2026-10-09T15:00:00+09:00'), rejection('r2', '2026-10-09T17:00:00+09:00')]
    expect(keys(read([...reviews].reverse(), [...rejections].reverse()))).toEqual(keys(read(reviews, rejections)))
  })
})
