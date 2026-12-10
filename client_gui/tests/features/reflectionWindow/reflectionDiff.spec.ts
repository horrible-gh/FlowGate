import { describe, expect, it } from 'vitest'
import {
  reflectionDiff,
  reflectionDiffHunks,
  reflectionDiffMarkerGroups,
  reflectionDiffMarkers,
  reflectionDiffMarkerTarget,
  reflectionDiffView,
  reflectionInlineChange,
  reflectionRevealLeft,
} from '@/features/reflectionWindow/reflectionDiff'
import { THIRTEEN, texts } from '@testkit/seed/features/reflectionWindow/diffWindow'

// The comparison of two texts and the pure parts of moving between its changes: change ranges, folded unchanged
// stretches, the marks beside the scrollbar and the sideways reveal.
describe('reflection diff', () => {
  it('builds one hunk per change with the column where the line differs', () => {
    const diff = reflectionDiff(...texts(THIRTEEN))
    const hunks = reflectionDiffHunks(diff.rows)
    expect(diff.changes).toBe(13)
    expect(hunks).toHaveLength(13)
    expect(hunks[0]).toEqual({ start: 178, end: 179, column: 'line 179'.length })
    expect(diff.rows[hunks[0].start].before?.no).toBe(179)
    // an added line starts its change at the line start; neighbouring rows are one change
    expect(reflectionDiffHunks(reflectionDiff('a\nb\nc', 'a\nx\ny\nb\nc').rows)).toEqual([{ start: 1, end: 3, column: 0 }])
    expect(reflectionDiffHunks(reflectionDiff('a\nb', 'a\nb').rows)).toEqual([])
  })

  it('finds the inline change between the common start and end without splitting a surrogate pair', () => {
    expect(reflectionInlineChange('const a = 1', 'const a = 22')).toEqual({ start: 10, beforeEnd: 11, afterEnd: 12 })
    expect(reflectionInlineChange('abc', 'abc!')).toEqual({ start: 3, beforeEnd: 3, afterEnd: 4 })
    expect(reflectionInlineChange('x😀y', 'x😁y').start).toBe(1)
  })

  it('folds unchanged stretches keeping 3 rows by each change, with the line numbers kept and an expanded fold shown', () => {
    const diff = reflectionDiff(...texts([179, 190]))
    const hunks = reflectionDiffHunks(diff.rows)
    const view = reflectionDiffView(diff.rows.length, hunks)
    expect(view[0]).toEqual({ kind: 'fold', start: 0, end: 175 })
    expect(view.slice(1, 5)).toEqual([175, 176, 177, 178].map((row) => ({ kind: 'row', row })))
    // 10 rows between the two changes: 3 + fold of 4 + 3
    expect(view.filter((item) => item.kind === 'fold')).toEqual([
      { kind: 'fold', start: 0, end: 175 },
      { kind: 'fold', start: 182, end: 186 },
      { kind: 'fold', start: 193, end: 400 },
    ])
    const open = reflectionDiffView(diff.rows.length, hunks, new Set([0]))
    expect(open.slice(0, 179).every((item, index) => item.kind === 'row' && item.row === index)).toBe(true)
    // fewer than 4 hidden rows are shown; no change → nothing folds
    const near = reflectionDiff(...texts([10, 16], 30))
    expect(reflectionDiffView(near.rows.length, reflectionDiffHunks(near.rows)).filter((item) => item.kind === 'fold')).toEqual([
      { kind: 'fold', start: 0, end: 6 },
      { kind: 'fold', start: 19, end: 30 },
    ])
    expect(reflectionDiffView(3, [])).toHaveLength(3)
  })

  it('places each change at its position among the shown rows as a marker', () => {
    const view = reflectionDiffView(20, [{ start: 10, end: 12, column: 0 }], new Set(), 3, 4)
    expect(view.length).toBe(1 + 3 + 2 + 3 + 1)
    expect(reflectionDiffMarkers(view, [{ start: 10, end: 12, column: 0 }])).toEqual([{ top: 4 / 10, size: 2 / 10 }])
    expect(reflectionDiffMarkers([], [])).toEqual([])
  })

  it('draws marks that would overlap at the strip height as one and steps through its changes on a click', () => {
    // 400 shown rows beside a 240 px strip: two one-row changes two rows apart start 1.2 px apart → one mark
    const markers = [{ top: 100 / 400, size: 1 / 400 }, { top: 102 / 400, size: 1 / 400 }, { top: 300 / 400, size: 1 / 400 }]
    const groups = reflectionDiffMarkerGroups(markers, 240)
    expect(groups.map(({ first, last }) => [first, last])).toEqual([[0, 1], [2, 2]])
    expect(groups[0].top).toBe(100 / 400)
    expect(groups[0].size * 240).toBeCloseTo(1.2 + 3)
    expect(groups[1].size * 240).toBeCloseTo(3)
    // dense changes: every drawn mark is at least 3 px and starts at least 1 px below the one above
    const dense = Array.from({ length: 40 }, (_, index) => ({ top: (index * 3) / 400, size: 1 / 400 }))
    const drawn = reflectionDiffMarkerGroups(dense, 240)
    drawn.forEach((group, index) => {
      expect(group.size * 240).toBeGreaterThanOrEqual(3 - 1e-9)
      if (index > 0) expect(group.top * 240).toBeGreaterThanOrEqual((drawn[index - 1].top + drawn[index - 1].size) * 240 + 1 - 1e-9)
    })
    // every change belongs to exactly one drawn mark, in order
    expect(drawn.flatMap((group) => Array.from({ length: group.last - group.first + 1 }, (_, offset) => group.first + offset))).toEqual(dense.map((_, index) => index))
    // 4 px apart is enough for two marks of 3 px with 1 px between
    expect(reflectionDiffMarkerGroups([{ top: 0, size: 0 }, { top: 4 / 240, size: 0 }], 240)).toHaveLength(2)
    // no known height: one mark per change
    expect(reflectionDiffMarkerGroups(markers, 0).map(({ first, last }) => [first, last])).toEqual([[0, 0], [1, 1], [2, 2]])
    // a click goes to the mark's first change, then to each next one of it, then back to its first
    expect(reflectionDiffMarkerTarget(groups[0], 2)).toBe(0)
    expect(reflectionDiffMarkerTarget(groups[0], 0)).toBe(1)
    expect(reflectionDiffMarkerTarget(groups[0], 1)).toBe(0)
    expect(reflectionDiffMarkerTarget(groups[1], 0)).toBe(2)
  })

  it('reveals sideways the leftmost changed part that is off screen, among all parts of the change', () => {
    expect(reflectionRevealLeft([], 300)).toBe(0)
    expect(reflectionRevealLeft([{ left: 100, width: 10 }], 300)).toBe(0)
    // the first line's part is in view, the second line's is after a long common start
    expect(reflectionRevealLeft([{ left: 100, width: 10 }, { left: 900, width: 10 }], 300)).toBe(820)
    expect(reflectionRevealLeft([{ left: 1500, width: 10 }, { left: 900, width: 10 }], 300)).toBe(820)
    // in view when its start and up to half the pane of it fit
    expect(reflectionRevealLeft([{ left: 100, width: 400 }], 300)).toBe(0)
    expect(reflectionRevealLeft([{ left: 200, width: 400 }], 300)).toBe(120)
  })

  it('keeps the rows of the two sides level, an added line facing a blank and a changed line its twin', () => {
    const added = reflectionDiff('a\nb\nc\n', 'a\nb\nx\ny\nc\n')
    expect(added.changes).toBe(1)
    expect(added.rows.map((row) => [row.before?.mark ?? null, row.after?.mark ?? null])).toEqual([['same', 'same'], ['same', 'same'], [null, 'add'], [null, 'add'], ['same', 'same']])
    expect(added.rows[4].after?.no).toBe(5)
    expect(reflectionDiff('a\nb\nc\n', 'a\nB\nc\n').rows.map((row) => [row.before?.mark, row.after?.mark])).toEqual([['same', 'same'], ['del', 'add'], ['same', 'same']])
    expect(reflectionDiff('', 'x\ny').rows.map((row) => [row.before, row.after?.no])).toEqual([[null, 1], [null, 2]])
    expect(reflectionDiff('x\ny\n', '').rows.map((row) => [row.before?.no, row.after])).toEqual([[1, null], [2, null]])
    expect(reflectionDiff('q\r\nr', 'q\nr\n').changes).toBe(0)
  })
})
