// The rows of the viewer's change view (FileViewerWindow with `change`). Pure: no Vue, no server.
//
// The line comparison (`diffLines`) keeps every line of the file as context, so a page limit applied to its raw
// list can hide every changed line behind identical ones. The rows here keep only the changed lines with a few
// context lines around them and fold the rest into gap rows, so the limit counts what is worth reading.
// A middle part too large to align (`maxCells`) comes back from the comparison as "all removed, then all added",
// which is correct but not the real change: those rows are marked `unaligned` and left out of the changed-line count.
// What the line list cannot tell (a file that exists on one side only, a final newline, CRLF) is named by
// `classifyChange`, so a real change is never reported as "no difference".
import type { DiffLine } from '@/features/conversation'

export type ChangeRow =
  | { type: 'line'; line: DiffLine; unaligned: boolean }
  | { type: 'gap'; count: number }
  // Placed before a run of lines the comparison could not align: `del` removed and `add` added lines follow.
  | { type: 'unaligned'; del: number; add: number }

/** Unchanged lines kept on each side of a changed line. */
export const CHANGE_CONTEXT_LINES = 3

/**
 * Above this many old × new lines of changed middle the comparison stops aligning it. The viewer hands this number
 * to `diffLines`, and `projectChangeRows` uses the same number to tell which runs were left unaligned.
 */
export const CHANGE_ALIGN_CELLS = 1_000_000

export interface ChangeSide {
  exists: boolean
  content: string | null
}

export type ChangeOutcome =
  | 'lines' // at least one line was added or removed
  | 'added_empty' // the file exists only on the new side and has no line
  | 'deleted_empty' // the file exists only on the old side and has no line
  | 'eol_end' // same lines; only the newline at the end of the file differs
  | 'eol_style' // same lines; only the line endings (CRLF / LF) differ
  | 'eol_both' // same lines; the line endings and the newline at the end of the file both differ
  | 'same' // the same text

interface UnalignedRun {
  start: number
  end: number
  del: number
  add: number
}

/**
 * Runs of removed lines followed by added lines that the comparison left unaligned. An aligned change never has a
 * removed run × added run above `maxCells` (both are parts of the same middle), so such a pair is the replacement
 * fallback of `diffLines`.
 */
function unalignedRuns(lines: DiffLine[], maxCells: number): UnalignedRun[] {
  const runs: UnalignedRun[] = []
  let i = 0
  while (i < lines.length) {
    if (lines[i].kind !== 'del') {
      i += 1
      continue
    }
    let mid = i
    while (mid < lines.length && lines[mid].kind === 'del') mid += 1
    let end = mid
    while (end < lines.length && lines[end].kind === 'add') end += 1
    if ((mid - i) * (end - mid) > maxCells) runs.push({ start: i, end, del: mid - i, add: end - mid })
    i = end
  }
  return runs
}

/** Changed lines with `context` unchanged lines around them; longer unchanged runs become one gap row. */
export function projectChangeRows(
  lines: DiffLine[],
  context = CHANGE_CONTEXT_LINES,
  maxCells = CHANGE_ALIGN_CELLS,
): ChangeRow[] {
  const keep = new Array<boolean>(lines.length).fill(false)
  lines.forEach((line, i) => {
    if (line.kind === 'context') return
    const to = Math.min(lines.length - 1, i + context)
    for (let j = Math.max(0, i - context); j <= to; j++) keep[j] = true
  })
  const unaligned = new Array<boolean>(lines.length).fill(false)
  const starts = new Map<number, UnalignedRun>()
  for (const run of unalignedRuns(lines, maxCells)) {
    unaligned.fill(true, run.start, run.end)
    starts.set(run.start, run)
  }
  const rows: ChangeRow[] = []
  let gap = 0
  lines.forEach((line, i) => {
    if (keep[i]) {
      if (gap > 0) rows.push({ type: 'gap', count: gap })
      gap = 0
      const run = starts.get(i)
      if (run) rows.push({ type: 'unaligned', del: run.del, add: run.add })
      rows.push({ type: 'line', line, unaligned: unaligned[i] })
    } else gap += 1
  })
  if (gap > 0) rows.push({ type: 'gap', count: gap })
  return rows
}

/** Rows that are really added or removed lines: unaligned ones are shown but not counted as changes. */
export function isCountedChange(row: ChangeRow): boolean {
  return row.type === 'line' && row.line.kind !== 'context' && !row.unaligned
}

function withoutFinalNewline(text: string): string {
  return text.replace(/\r?\n$/, '')
}

/** What a comparison without any added or removed line means: see ChangeOutcome. */
export function classifyChange(oldSide: ChangeSide, newSide: ChangeSide, lines: DiffLine[]): ChangeOutcome {
  if (lines.some((line) => line.kind !== 'context')) return 'lines'
  if (oldSide.exists !== newSide.exists) return newSide.exists ? 'added_empty' : 'deleted_empty'
  const before = oldSide.content ?? ''
  const after = newSide.content ?? ''
  if (before === after) return 'same'
  if (before.endsWith('\n') !== after.endsWith('\n')) {
    // The newline at the end differs; the line endings inside the text differ too unless the rest is identical.
    return withoutFinalNewline(before) === withoutFinalNewline(after) ? 'eol_end' : 'eol_both'
  }
  return 'eol_style'
}
