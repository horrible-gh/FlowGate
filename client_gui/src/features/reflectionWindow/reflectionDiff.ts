// pure line diff of the Compare files window: the two texts as rows that stay level — an unchanged line sits opposite
// its twin, a changed line opposite the line that replaced it, an added / deleted line opposite a blank. Nothing
// here reads the server or the DOM.

export type ReflectionDiffMark = 'same' | 'del' | 'add'
/** One side of a row: the line (1-based number and text) or null = the blank kept for the other side's line. */
export interface ReflectionDiffCell { readonly no: number; readonly text: string; readonly mark: ReflectionDiffMark }
export interface ReflectionDiffRow { readonly before: ReflectionDiffCell | null; readonly after: ReflectionDiffCell | null }
export interface ReflectionDiff {
  readonly rows: readonly ReflectionDiffRow[]
  /** Runs of changed rows (a run is where the lines differ; rows next to each other count once). */
  readonly changes: number
}

/** The cells the line-by-line table may fill (rows before × rows after); a bigger middle is shown as one replaced block. */
export const REFLECTION_DIFF_CELL_LIMIT = 4_000_000

/** A text as lines: \n, \r\n and \r end a line; a final line end does not start another line; '' has no line. */
export function reflectionLines(text: string): string[] {
  if (text === '') return []
  const lines = text.split(/\r\n|\r|\n/)
  if (lines.length > 0 && lines[lines.length - 1] === '') lines.pop()
  return lines
}

/** The matching lines of a and b (indexes) by the longest common subsequence; null when the table would be too big. */
function matchLines(a: readonly string[], b: readonly string[]): Array<[number, number]> | null {
  const n = a.length
  const m = b.length
  if (n === 0 || m === 0) return []
  if ((n + 1) * (m + 1) > REFLECTION_DIFF_CELL_LIMIT) return null
  const width = m + 1
  const table = new Uint32Array((n + 1) * width)
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      table[i * width + j] = a[i] === b[j] ? table[(i + 1) * width + j + 1] + 1 : Math.max(table[(i + 1) * width + j], table[i * width + j + 1])
    }
  }
  const pairs: Array<[number, number]> = []
  let i = 0
  let j = 0
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      pairs.push([i, j])
      i++
      j++
    } else if (table[(i + 1) * width + j] >= table[i * width + j + 1]) i++
    else j++
  }
  return pairs
}

/** before / after as level rows. A line that did not change is 'same' on both sides. */
export function reflectionDiff(beforeText: string, afterText: string): ReflectionDiff {
  const a = reflectionLines(beforeText)
  const b = reflectionLines(afterText)
  let head = 0
  while (head < a.length && head < b.length && a[head] === b[head]) head++
  let tail = 0
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++
  const midA = a.slice(head, a.length - tail)
  const midB = b.slice(head, b.length - tail)
  const pairs = matchLines(midA, midB) ?? []

  const rows: ReflectionDiffRow[] = []
  let changes = 0
  let open = false
  const same = (i: number, j: number) => {
    rows.push({ before: { no: i + 1, text: a[i], mark: 'same' }, after: { no: j + 1, text: b[j], mark: 'same' } })
    open = false
  }
  // a hunk: deleted lines and added lines between two matches, side by side as far as they go
  const hunk = (fromA: number, toA: number, fromB: number, toB: number) => {
    const deleted = toA - fromA
    const added = toB - fromB
    if (deleted === 0 && added === 0) return
    if (!open) changes++
    open = true
    for (let k = 0; k < Math.max(deleted, added); k++) {
      rows.push({
        before: k < deleted ? { no: fromA + k + 1, text: a[fromA + k], mark: 'del' } : null,
        after: k < added ? { no: fromB + k + 1, text: b[fromB + k], mark: 'add' } : null,
      })
    }
  }

  for (let i = 0; i < head; i++) same(i, i)
  let ai = head
  let bj = head
  for (const [pi, pj] of pairs) {
    hunk(ai, head + pi, bj, head + pj)
    same(head + pi, head + pj)
    ai = head + pi + 1
    bj = head + pj + 1
  }
  hunk(ai, a.length - tail, bj, b.length - tail)
  for (let k = 0; k < tail; k++) same(a.length - tail + k, b.length - tail + k)
  return { rows, changes }
}

// ── moving between changes (F99-7): the changes as row ranges, the unchanged stretches folded, the scrollbar marks ──

/**
 * One change: rows [start, end) of the comparison, and the smallest column where one of its lines begins to differ
 * (0 = the line start; an added or deleted line counts as 0). Only a summary: the window looks at each marked part when
 * it scrolls sideways (reflectionRevealLeft).
 */
export interface ReflectionDiffHunk { readonly start: number; readonly end: number; readonly column: number }
/** The changed part of a replaced line: [start, beforeEnd) of the old text, [start, afterEnd) of the new one. */
export interface ReflectionInlineChange { readonly start: number; readonly beforeEnd: number; readonly afterEnd: number }
/** What the window shows: a row of the comparison, or the folded unchanged rows [start, end). */
export type ReflectionDiffViewItem =
  | { readonly kind: 'row'; readonly row: number }
  | { readonly kind: 'fold'; readonly start: number; readonly end: number }
/** A scrollbar mark: top and size as fractions of the shown rows. */
export interface ReflectionDiffMarker { readonly top: number; readonly size: number }

/** Unchanged rows kept next to a change. */
export const REFLECTION_DIFF_CONTEXT = 3
/** Fewer unchanged rows than this are shown rather than folded. */
export const REFLECTION_DIFF_MIN_FOLD = 4

const isChanged = (row: ReflectionDiffRow): boolean => row.before?.mark !== 'same' || row.after?.mark !== 'same'
const isHigh = (code: number): boolean => code >= 0xd800 && code <= 0xdbff
const isLow = (code: number): boolean => code >= 0xdc00 && code <= 0xdfff

/** The part of a replaced line that differs: what lies between the common start and the common end of both texts. */
export function reflectionInlineChange(before: string, after: string): ReflectionInlineChange {
  const max = Math.min(before.length, after.length)
  let start = 0
  while (start < max && before[start] === after[start]) start++
  if (start > 0 && isHigh(before.charCodeAt(start - 1))) start--
  let tail = 0
  while (tail < max - start && before[before.length - 1 - tail] === after[after.length - 1 - tail]) tail++
  if (tail > 0 && isLow(before.charCodeAt(before.length - tail))) tail--
  return { start, beforeEnd: before.length - tail, afterEnd: after.length - tail }
}

/** The changes in order; there are as many as `ReflectionDiff.changes`. */
export function reflectionDiffHunks(rows: readonly ReflectionDiffRow[]): ReflectionDiffHunk[] {
  const hunks: ReflectionDiffHunk[] = []
  let i = 0
  while (i < rows.length) {
    if (!isChanged(rows[i])) {
      i++
      continue
    }
    const start = i
    let column = Number.POSITIVE_INFINITY
    for (; i < rows.length && isChanged(rows[i]); i++) {
      const { before, after } = rows[i]
      column = Math.min(column, before && after ? reflectionInlineChange(before.text, after.text).start : 0)
    }
    hunks.push({ start, end: i, column })
  }
  return hunks
}

/**
 * The rows to show: an unchanged stretch keeps `context` rows next to each change and folds the rest into one item;
 * a fold whose start is in `expanded` is shown in full. With no change nothing is folded.
 */
export function reflectionDiffView(
  rowCount: number,
  hunks: readonly ReflectionDiffHunk[],
  expanded: ReadonlySet<number> = new Set(),
  context = REFLECTION_DIFF_CONTEXT,
  minFold = REFLECTION_DIFF_MIN_FOLD,
): ReflectionDiffViewItem[] {
  const items: ReflectionDiffViewItem[] = []
  const rows = (from: number, to: number) => {
    for (let row = from; row < to; row++) items.push({ kind: 'row', row })
  }
  const stretch = (from: number, to: number, keepHead: number, keepTail: number) => {
    const start = from + keepHead
    const end = to - keepTail
    if (end - start < minFold || expanded.has(start)) return rows(from, to)
    rows(from, start)
    items.push({ kind: 'fold', start, end })
    rows(end, to)
  }
  if (hunks.length === 0) {
    rows(0, rowCount)
    return items
  }
  let at = 0
  hunks.forEach((hunk, index) => {
    stretch(at, hunk.start, index === 0 ? 0 : context, context)
    rows(hunk.start, hunk.end)
    at = hunk.end
  })
  stretch(at, rowCount, context, 0)
  return items
}

/** Where each change sits among the shown items (for the marks beside the scrollbar). */
export function reflectionDiffMarkers(items: readonly ReflectionDiffViewItem[], hunks: readonly ReflectionDiffHunk[]): ReflectionDiffMarker[] {
  if (items.length === 0) return []
  const at = new Map<number, number>()
  items.forEach((item, index) => {
    if (item.kind === 'row') at.set(item.row, index)
  })
  return hunks.map((hunk) => {
    const first = at.get(hunk.start) ?? 0
    return { top: first / items.length, size: (hunk.end - hunk.start) / items.length }
  })
}

/** Marks that would touch on screen, drawn as one: top and size as fractions, and the changes [first, last] it stands for. */
export interface ReflectionDiffMarkerGroup { readonly top: number; readonly size: number; readonly first: number; readonly last: number }

/** The smallest mark height, and the empty pixels kept between two marks so each has its own place to click. */
export const REFLECTION_DIFF_MARKER_MIN_PX = 3
export const REFLECTION_DIFF_MARKER_GAP_PX = 1

/**
 * The marks as drawn beside a scrollbar `height` px tall: each mark is at least `minPx` high, and a mark that would
 * overlap the one above (or come within `gapPx` of it) joins it, so no two drawn marks share a pixel. A joined mark
 * stands for several changes (a click steps through them). With no known height (0) every change keeps its own mark.
 */
export function reflectionDiffMarkerGroups(
  markers: readonly ReflectionDiffMarker[],
  height: number,
  minPx = REFLECTION_DIFF_MARKER_MIN_PX,
  gapPx = REFLECTION_DIFF_MARKER_GAP_PX,
): ReflectionDiffMarkerGroup[] {
  if (!(height > 0)) return markers.map((marker, index) => ({ top: marker.top, size: marker.size, first: index, last: index }))
  const min = minPx / height
  const gap = gapPx / height
  const groups: Array<{ top: number; size: number; first: number; last: number }> = []
  markers.forEach((marker, index) => {
    const end = marker.top + Math.max(marker.size, min)
    const above = groups[groups.length - 1]
    if (above && marker.top < above.top + above.size + gap) {
      above.size = Math.max(above.size, end - above.top)
      above.last = index
    } else groups.push({ top: marker.top, size: end - marker.top, first: index, last: index })
  })
  return groups
}

/** The change a click on a mark goes to: its first change, or the next one of the mark when the current change is in it. */
export function reflectionDiffMarkerTarget(group: ReflectionDiffMarkerGroup, current: number): number {
  return current >= group.first && current < group.last ? current + 1 : group.first
}

/** A marked changed part of a line in a pane: its left edge and width in px from the line start. */
export interface ReflectionRevealPart { readonly left: number; readonly width: number }

/**
 * How far to scroll a pane `width` px wide sideways to show a change: 0 when every changed part of every line of the
 * change is in view from the line start, else to the leftmost part that is not (`margin` px before it). A part counts
 * as in view when its start and up to half the pane of it fit.
 */
export function reflectionRevealLeft(parts: readonly ReflectionRevealPart[], width: number, margin = 80): number {
  const hidden = parts.filter((part) => part.left + Math.min(part.width, width / 2) > width)
  if (hidden.length === 0) return 0
  return Math.max(0, Math.min(...hidden.map((part) => part.left)) - margin)
}
