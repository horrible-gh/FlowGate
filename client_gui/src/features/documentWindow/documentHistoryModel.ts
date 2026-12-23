// what the review history window decides without a screen or a server call: the one timeline of a document's AI reviews and rejections (newest first, regardless of the server read order), the filter and
// its counts, and the short display words. Pure.
import type { DocumentHistory, DocumentHistoryRejection, DocumentHistoryReview } from '@/features/document'

export type DocumentHistoryFilter = 'all' | 'reject' | 'ai_review'

export const DOCUMENT_HISTORY_FILTERS: readonly DocumentHistoryFilter[] = ['all', 'reject', 'ai_review']

export interface DocumentHistoryRejectEntry {
  readonly kind: 'reject'
  readonly key: string
  readonly at: string
  readonly rejection: DocumentHistoryRejection
}

export interface DocumentHistoryReviewEntry {
  readonly kind: 'ai_review'
  readonly key: string
  readonly at: string
  readonly review: DocumentHistoryReview
  /** The rejections this review led to, oldest first; empty when it was not rejected. */
  readonly rejections: readonly DocumentHistoryRejection[]
}

export type DocumentHistoryEntry = DocumentHistoryRejectEntry | DocumentHistoryReviewEntry

/**
 * Rejections and AI reviews as one list, newest first; entries without a time go last.
 * A rejection that came from a review in the history is part of that review's entry (its place and time are the
 * review's); a rejection without such a review is an entry of its own.
 * the order no longer leans on what the read happens to send: the server sends the AI
 * reviews newest first and the rejections oldest first (O3 0009-TR §4-4; F1 took both as "oldest first").
 * Times are compared as instants (a `Z` and a `+09:00` time of the same moment are the same time). Entries of the
 * same moment, and entries without a time, are newest first within their kind (the reviews as sent, the
 * rejections in reverse), the reviews before the rejections.
 */
export function documentHistoryTimeline(history: Pick<DocumentHistory, 'reviews' | 'rejections'> | null): DocumentHistoryEntry[] {
  if (!history) return []
  const reviewIds = new Set(history.reviews.map((review) => review.id))
  const entries: DocumentHistoryEntry[] = [
    ...history.reviews.map((review): DocumentHistoryReviewEntry => ({
      kind: 'ai_review',
      key: `ai_review:${review.id}`,
      at: review.at ?? '',
      review,
      rejections: history.rejections.filter((rejection) => rejection.reviewId === review.id),
    })),
    ...history.rejections
      .filter((rejection) => rejection.reviewId === null || !reviewIds.has(rejection.reviewId))
      .reverse()
      .map((rejection): DocumentHistoryRejectEntry => ({ kind: 'reject', key: `reject:${rejection.id}`, at: rejection.rejectedAt ?? '', rejection })),
  ]
  // A stable sort: equal times keep the order above.
  return entries
    .map((entry, index) => ({ entry, index }))
    .sort((a, b) => {
      if (a.entry.at === b.entry.at) return a.index - b.index
      if (!a.entry.at) return 1
      if (!b.entry.at) return -1
      const first = Date.parse(a.entry.at)
      const second = Date.parse(b.entry.at)
      if (!Number.isNaN(first) && !Number.isNaN(second)) return first === second ? a.index - b.index : second - first
      return b.entry.at.localeCompare(a.entry.at)
    })
    .map(({ entry }) => entry)
}

/** The rejections an entry stands for: its own, or those its review led to. */
export function documentHistoryRejections(entry: DocumentHistoryEntry): readonly DocumentHistoryRejection[] {
  return entry.kind === 'reject' ? [entry.rejection] : entry.rejections
}

export type DocumentHistoryCounts = Readonly<Record<DocumentHistoryFilter, number>>

/** A rejected review counts under both 'reject' and 'ai_review', and once under 'all'. */
export function documentHistoryCounts(entries: readonly DocumentHistoryEntry[]): DocumentHistoryCounts {
  return {
    all: entries.length,
    reject: documentHistoryFiltered(entries, 'reject').length,
    ai_review: documentHistoryFiltered(entries, 'ai_review').length,
  }
}

export function documentHistoryFiltered(entries: readonly DocumentHistoryEntry[], filter: DocumentHistoryFilter): DocumentHistoryEntry[] {
  if (filter === 'all') return [...entries]
  if (filter === 'reject') return entries.filter((entry) => documentHistoryRejections(entry).length > 0)
  return entries.filter((entry) => entry.kind === filter)
}

/** The verdict word of a review (message key under `gui.document_window.history.verdict`): pass / hold / issues. */
export function documentHistoryVerdictKey(verdict: string | null): 'pass' | 'hold' | 'issues' {
  if (verdict === 'pass') return 'pass'
  if (verdict === 'hold') return 'hold'
  return 'issues'
}

/**
 * The server writes a code, not a sentence, into the reason of a rejection made with the card's ✕ button
 * (`REJECTION_REASON` in server card_documents/decisions.py). The code → the message key (the same key name in
 * every window's messages; ko/en/ja).
 */
const REJECTION_REASON_KEYS: Readonly<Record<string, string>> = {
  graph_document_rejected: 'reason_graph_document_rejected',
}

/** The message key of a known rejection-reason code; null for a reason a person wrote (shown as it is). */
export function documentHistoryReasonKey(reason: string | null | undefined): string | null {
  if (typeof reason !== 'string') return null
  return Object.prototype.hasOwnProperty.call(REJECTION_REASON_KEYS, reason.trim()) ? REJECTION_REASON_KEYS[reason.trim()] : null
}

/**
 * The text a rejection's reason is shown as: the translated sentence for a known code, else the reason as
 * written (a person's own reason stays word for word). `translate` maps the key in the caller's message scope.
 */
export function documentHistoryReasonText(reason: string | null | undefined, translate: (key: string) => string): string {
  const key = documentHistoryReasonKey(reason)
  return key ? translate(key) : (reason ?? '')
}

const ISO_MINUTE = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/

/** A server timestamp as `YYYY-MM-DD HH:mm` in the viewer's local time; other text stays as sent. */
export function documentHistoryWhen(value: string | null | undefined): string {
  if (!value) return ''
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) {
    const match = ISO_MINUTE.exec(value)
    return match ? `${match[1]} ${match[2]}` : value
  }
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`
}

/**
 * What a rerun review replaced, for its note: the earlier review's time when it is in the history, else
 * its id. Null when the review replaced nothing.
 */
export function documentHistorySupersedes(review: DocumentHistoryReview, reviews: readonly DocumentHistoryReview[]): string | null {
  if (review.supersededReviewId === null) return null
  const previous = reviews.find((candidate) => candidate.id === review.supersededReviewId)
  const when = previous ? documentHistoryWhen(previous.at) : ''
  return when || `#${review.supersededReviewId}`
}
