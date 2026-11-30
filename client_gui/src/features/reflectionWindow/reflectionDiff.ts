// pure line diff of the 파일 비교 window: the two texts as rows that stay level — an unchanged line sits opposite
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
