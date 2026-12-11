/** The line diff of Review changes keeps how each line ends and folds equal runs into counted gaps. */
import { describe, expect, it } from 'vitest'
import { diffRows, lineDiff } from '@/features/designer/contextMenu/attach/menuActions'

const view = (oldText: string | null, newText: string | null) => lineDiff(oldText, newText).map((line) => [line.kind, line.text, line.end])

describe('line diff of Review changes', () => {
  it('a final newline removed or added is a change', () => {
    expect(view('hello\n', 'hello')).toEqual([['del', 'hello', 'lf'], ['add', 'hello', 'none']])
    expect(view('hello', 'hello\n')).toEqual([['del', 'hello', 'none'], ['add', 'hello', 'lf']])
    expect(view('a\nb\n', 'a\nb')).toEqual([['context', 'a', 'lf'], ['del', 'b', 'lf'], ['add', 'b', 'none']])
  })

  it('an empty file against a newline-only file is a change; equal texts have no rows', () => {
    expect(view('', '\n')).toEqual([['add', '', 'lf']])
    expect(view('\n', '')).toEqual([['del', '', 'lf']])
    expect(view(null, '\n')).toEqual([['add', '', 'lf']])
    expect(view('', '')).toEqual([])
    for (const same of ['', '\n', 'hello', 'hello\n', 'a\r\nb\r\n']) expect(diffRows(lineDiff(same, same))).toEqual([])
  })

  it('CRLF against LF is a change', () => {
    expect(view('a\r\n', 'a\n')).toEqual([['del', 'a', 'crlf'], ['add', 'a', 'lf']])
    expect(view('a\r\nb\r\n', 'a\r\nc\r\n')).toEqual([['context', 'a', 'crlf'], ['del', 'b', 'crlf'], ['add', 'c', 'crlf']])
  })

  it('the rows keep every change with 3 lines around it and fold the rest into counted gaps', () => {
    const old = Array.from({ length: 20 }, (_, i) => `l${i}`).join('\n') + '\n'
    const next = old.replace('l10\n', 'L10\n')
    const rows = diffRows(lineDiff(old, next)).map((row) => (row.kind === 'gap' ? `gap${row.count}` : row.kind))
    expect(rows).toEqual(['gap7', 'context', 'context', 'context', 'del', 'add', 'context', 'context', 'context', 'gap6'])
  })
})
