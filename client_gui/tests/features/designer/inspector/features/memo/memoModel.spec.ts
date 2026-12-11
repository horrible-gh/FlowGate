import { describe, expect, it } from 'vitest'
import { MEMO_TITLE_LIMIT, memoFailureOf, memoLatest, memoTitleWithin } from '@/features/designer/inspector/features/memo/memoModel'

describe('memoLatest', () => {
  it('opens the newest memo, which is the first one the server sends', () => {
    expect(memoLatest([{ docId: 'b' }, { docId: 'a' }])).toEqual({ docId: 'b' })
  })

  it('finds no memo in an empty or missing list', () => {
    expect(memoLatest([])).toBeNull()
    expect(memoLatest(null)).toBeNull()
  })
})

describe('memoTitleWithin', () => {
  it('cuts a title to the server limit with an ellipsis', () => {
    const cut = memoTitleWithin('x'.repeat(130), 'd')
    expect(cut).toHaveLength(MEMO_TITLE_LIMIT)
    expect(cut).toBe(`${'x'.repeat(MEMO_TITLE_LIMIT - 1)}…`)
  })

  it('falls back to the document id when the title is blank', () => {
    expect(memoTitleWithin('  ', 'doc.1')).toBe('doc.1')
  })
})

describe('memoFailureOf', () => {
  it.each([
    [{ kind: 'conflict', status: 409 }, 'running'],
    [{ kind: 'other', status: 423 }, 'running'],
    [{ kind: 'forbidden', status: 403 }, 'forbidden'],
    [{ kind: 'network', status: null }, 'network'],
    [{ kind: 'other', status: 500 }, 'other'],
  ])('reads %j as the reason %s', (error, reason) => {
    expect(memoFailureOf(error)).toBe(reason)
  })
})
