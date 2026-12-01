// F99-3 — the 반영결과 screens' reading of the server's answers and their wording (short; no DOM, no network).
import { describe, expect, it } from 'vitest'
import { APP_MESSAGES } from '@/app/i18n'
import { reflectionDispositionName, toReflectionFileContent, toReflectionList, toReflectionSummary } from '@/features/reflectionWindow/reflectionApi'
import { reflectionDiff } from '@/features/reflectionWindow/reflectionDiff'
import { reflectionEmpty, reflectionErrorKey, reflectionKindCounts, reflectionSummaryParams, reflectionTimeText } from '@/features/reflectionWindow/reflectionModel'

const keysOf = (value: unknown, prefix = ''): string[] =>
  value && typeof value === 'object'
    ? Object.entries(value).flatMap(([key, child]) => keysOf(child, `${prefix}${key}.`))
    : [prefix]

describe('반영결과 화면 (F99-3)', () => {
  it('summary: "작업 2 · 7파일 M4 A2 D1" numbers come from the API, flat or nested', () => {
    const flat = { commit_count: 3, work_count: 2, file_count: 7, counts: { M: 4, A: 2, D: 1 }, unrecorded_count: 1, store_available: true }
    expect(reflectionSummaryParams(toReflectionSummary(flat))).toEqual({ commits: 2, files: 7, kinds: 'M4 A2 D1' })
    expect(toReflectionSummary(flat).commitCount).toBe(3)
    expect(toReflectionSummary({ summary: flat }).unrecordedCount).toBe(1)
    expect(reflectionSummaryParams(toReflectionSummary({ commit_count: 1, file_count: 1, counts: { M: 1 } })).kinds).toBe('M1')
    expect(reflectionEmpty(toReflectionSummary({ commit_count: 0 }))).toBe(true)
    expect(reflectionEmpty(null)).toBe(false)
    expect(reflectionKindCounts(toReflectionSummary(flat))).toEqual([{ type: 'M', n: 4 }, { type: 'A', n: 2 }, { type: 'D', n: 1 }])
  })

  it('time: "11-26 20:58" or nothing', () => {
    expect(reflectionTimeText(null)).toBeNull()
    expect(reflectionTimeText('not a time')).toBeNull()
    expect(reflectionTimeText('2026-11-26T20:58:00')).toBe('11-26 20:58')
  })

  it('diff: the rows of the two sides stay level; an added line faces a blank, a changed line its twin', () => {
    const added = reflectionDiff('a\nb\nc\n', 'a\nb\nx\ny\nc\n')
    expect(added.changes).toBe(1)
    expect(added.rows.map((row) => [row.before?.mark ?? null, row.after?.mark ?? null])).toEqual([['same', 'same'], ['same', 'same'], [null, 'add'], [null, 'add'], ['same', 'same']])
    expect(added.rows[4].after?.no).toBe(5)
    expect(reflectionDiff('a\nb\nc\n', 'a\nB\nc\n').rows.map((row) => [row.before?.mark, row.after?.mark])).toEqual([['same', 'same'], ['del', 'add'], ['same', 'same']])
    expect(reflectionDiff('', 'x\ny').rows.map((row) => [row.before, row.after?.no])).toEqual([[null, 1], [null, 2]])
    expect(reflectionDiff('x\ny\n', '').rows.map((row) => [row.before?.no, row.after])).toEqual([[1, null], [2, null]])
    expect(reflectionDiff('q\r\nr', 'q\nr\n').changes).toBe(0)
  })

  it('list: commits keep the server order; an unrecorded commit has no files', () => {
    const list = toReflectionList({
      summary: { commit_count: 2, file_count: 1, counts: { M: 1 }, unrecorded_count: 1, store_available: false },
      commits: [
        { commit_sha: 'b'.repeat(40), commit: 'bbbbbbb', commit_kind: 'merge', recorded: false, status: 'unrecorded', error_code: 'not_recorded', files: [] },
        { commit_sha: 'a'.repeat(40), commit_kind: 'work', recorded: true, files: [{ file_id: 5, path: 'a/b.py', change_type: 'M', before: { exists: true, size: 1 }, after: { exists: true, size: 2 } }] },
      ],
    })
    expect(list.commits.map((commit) => [commit.kind, commit.recorded, commit.files.length])).toEqual([['merge', false, 0], ['work', true, 1]])
    expect(list.commits[0].errorCode).toBe('not_recorded')
    expect(list.commits[1].short).toBe('aaaaaaa')
    expect(list.summary.storeAvailable).toBe(false)
  })

  it('plain card: "작업 1 · 5파일"; the merge lists none of the work files again, only what it changed', () => {
    const files = ['a', 'b', 'c', 'd', 'e'].map((name, index) => ({ file_id: index + 1, path: `${name}.txt`, change_type: 'M', before: { exists: true }, after: { exists: true } }))
    const list = toReflectionList({
      summary: { commit_count: 2, work_count: 1, file_count: 5, counts: { M: 5 }, unrecorded_count: 0 },
      commits: [
        { commit_sha: 'b'.repeat(40), commit_kind: 'merge', recorded: true, files: files.map((file, index) => ({ ...file, file_id: index + 10, repeats_work: index > 0 })) },
        { commit_sha: 'a'.repeat(40), commit_kind: 'work', recorded: true, files },
      ],
    })
    expect(reflectionSummaryParams(list.summary)).toEqual({ commits: 1, files: 5, kinds: 'M5' })
    expect(String(APP_MESSAGES.ko.reflection_window.line.summary).replace('{commits}', '1').replace('{files}', '5').replace(' {kinds}', '')).toBe('작업 1 · 5파일')
    expect(list.commits.map((commit) => [commit.kind, commit.files.map((file) => file.path), commit.repeatedFileCount])).toEqual([
      ['merge', ['a.txt'], 4],
      ['work', ['a.txt', 'b.txt', 'c.txt', 'd.txt', 'e.txt'], 0],
    ])
  })

  it('file: a new file has an empty 반영 전; a binary file has no text', () => {
    const file = toReflectionFileContent({ file: { file_id: 9, path: 'x.bin', change_type: 'A', is_binary: true, before: { exists: false }, after: { exists: true, size: 3, text: null } } })
    expect(file?.before.exists).toBe(false)
    expect(file?.after).toMatchObject({ exists: true, text: null, truncated: false })
    expect(toReflectionFileContent({})).toBeNull()
  })

  it('error keys and the download name', () => {
    expect(reflectionErrorKey(503, 'reflection_unavailable', false)).toBe('unavailable')
    expect(reflectionErrorKey(404, 'reflection_side_empty', false)).toBe('side_empty')
    expect(reflectionErrorKey(403, null, false)).toBe('forbidden')
    expect(reflectionErrorKey(null, null, true)).toBe('network')
    expect(reflectionDispositionName(`attachment; filename="a.txt"; filename*=UTF-8''%EC%A0%84.txt`)).toBe('전.txt')
    expect(reflectionDispositionName(null)).toBeNull()
  })

  it('wording: ko / en / ja carry the same keys', () => {
    const ko = keysOf(APP_MESSAGES.ko.reflection_window).sort()
    expect(ko.length).toBeGreaterThan(20)
    expect(keysOf(APP_MESSAGES.en.reflection_window).sort()).toEqual(ko)
    expect(keysOf(APP_MESSAGES.ja.reflection_window).sort()).toEqual(ko)
  })
})

