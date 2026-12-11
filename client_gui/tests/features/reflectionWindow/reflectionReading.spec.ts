import { describe, expect, it } from 'vitest'
import { APP_MESSAGES } from '@/app/i18n'
import { reflectionDispositionName, toReflectionFileContent, toReflectionList, toReflectionSummary } from '@/features/reflectionWindow/reflectionApi'
import { reflectionEmpty, reflectionErrorKey, reflectionKindCounts, reflectionSummaryKey, reflectionSummaryParams, reflectionTimeText } from '@/features/reflectionWindow/reflectionModel'

// The reflection screens' reading of the server's answers and the words they build from them (no DOM, no network).
describe('reflection reading', () => {
  it('reads the summary numbers from the API, flat or nested', () => {
    const flat = { commit_count: 3, work_count: 2, file_count: 7, counts: { M: 4, A: 2, D: 1 }, unrecorded_count: 1, store_available: true }
    expect(reflectionSummaryParams(toReflectionSummary(flat))).toEqual({ commits: 2, reverts: 0, files: 7, kinds: 'M4 A2 D1' })
    expect(toReflectionSummary(flat).commitCount).toBe(3)
    expect(toReflectionSummary({ summary: flat }).unrecordedCount).toBe(1)
    expect(reflectionSummaryParams(toReflectionSummary({ commit_count: 1, file_count: 1, counts: { M: 1 } })).kinds).toBe('M1')
    expect(reflectionEmpty(toReflectionSummary({ commit_count: 0 }))).toBe(true)
    expect(reflectionEmpty(null)).toBe(false)
    expect(reflectionKindCounts(toReflectionSummary(flat))).toEqual([{ type: 'M', n: 4 }, { type: 'A', n: 2 }, { type: 'D', n: 1 }])
  })

  it('writes a time as "11-26 20:58" or as nothing', () => {
    expect(reflectionTimeText(null)).toBeNull()
    expect(reflectionTimeText('not a time')).toBeNull()
    expect(reflectionTimeText('2026-11-26T20:58:00')).toBe('11-26 20:58')
  })

  it('keeps the commits in the server order and gives an unrecorded commit no files', () => {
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

  it('words a plain card as "Work 1 · 5files" and lists only what a merge changed itself', () => {
    const files = ['a', 'b', 'c', 'd', 'e'].map((name, index) => ({ file_id: index + 1, path: `${name}.txt`, change_type: 'M', before: { exists: true }, after: { exists: true } }))
    const list = toReflectionList({
      summary: { commit_count: 2, work_count: 1, file_count: 5, counts: { M: 5 }, unrecorded_count: 0 },
      commits: [
        { commit_sha: 'b'.repeat(40), commit_kind: 'merge', recorded: true, files: files.map((file, index) => ({ ...file, file_id: index + 10, repeats_work: index > 0 })) },
        { commit_sha: 'a'.repeat(40), commit_kind: 'work', recorded: true, files },
      ],
    })
    expect(reflectionSummaryParams(list.summary)).toEqual({ commits: 1, reverts: 0, files: 5, kinds: 'M5' })
    expect(String(APP_MESSAGES.ko.reflection_window.line.summary).replace('{commits}', '1').replace('{files}', '5').replace(' {kinds}', '')).toBe('작업 1 · 5파일')
    expect(list.commits.map((commit) => [commit.kind, commit.files.map((file) => file.path), commit.repeatedFileCount])).toEqual([
      ['merge', ['a.txt'], 4],
      ['work', ['a.txt', 'b.txt', 'c.txt', 'd.txt', 'e.txt'], 0],
    ])
  })

  it('words a reverted card as "Work 1 · Revert 1 · 0files" and keeps "Work 1 · 5files" when nothing was reverted', () => {
    const fill = (words: unknown, params: Record<string, number | string>) =>
      Object.entries(params).reduce((text, [key, value]) => text.replace(`{${key}}`, String(value)), String(words)).trim()
    const ko = APP_MESSAGES.ko.reflection_window as Record<string, unknown> & { line: Record<string, unknown> }
    const reverted = toReflectionSummary({ commit_count: 2, work_count: 1, revert_count: 1, file_count: 0, counts: {} })
    expect(reflectionSummaryParams(reverted)).toEqual({ commits: 1, reverts: 1, files: 0, kinds: '' })
    expect(reflectionSummaryKey(reverted, 'summary_head')).toBe('summary_head_reverted')
    expect(reflectionSummaryKey(reverted, 'summary')).toBe('summary_reverted')
    expect(fill(ko.line[reflectionSummaryKey(reverted, 'summary')], reflectionSummaryParams(reverted))).toBe('작업 1 · 되돌림 1 · 0파일')
    const again = toReflectionSummary({ summary: { commit_count: 3, work_count: 2, revert_count: 1, file_count: 2, counts: { M: 1, A: 1 } } })
    expect(fill(ko[reflectionSummaryKey(again, 'summary_head')], reflectionSummaryParams(again))).toBe('작업 2 · 되돌림 1 · 2파일')
    expect(fill(ko[reflectionSummaryKey(again, 'summary')], reflectionSummaryParams(again))).toBe('작업 2 · 되돌림 1 · 2파일 M1 A1')
    // no revert (or an older server that sends no revert_count): the words stay "작업 1 · 5파일"
    const plain = toReflectionSummary({ commit_count: 2, work_count: 1, file_count: 5, counts: { M: 5 } })
    expect(plain.revertCount).toBe(0)
    expect(reflectionSummaryKey(plain, 'summary_head')).toBe('summary_head')
    expect(fill(ko.line[reflectionSummaryKey(plain, 'summary_head')], reflectionSummaryParams(plain))).toBe('작업 1 · 5파일')
    expect(toReflectionSummary({ commit_count: 1, revert_count: -1 }).revertCount).toBe(0)
  })

  it('reads a new file with an empty Before apply and a binary file with no text', () => {
    const file = toReflectionFileContent({ file: { file_id: 9, path: 'x.bin', change_type: 'A', is_binary: true, before: { exists: false }, after: { exists: true, size: 3, text: null } } })
    expect(file?.before.exists).toBe(false)
    expect(file?.after).toMatchObject({ exists: true, text: null, truncated: false })
    expect(toReflectionFileContent({})).toBeNull()
  })

  it('maps a failure to an error key and reads the download name', () => {
    expect(reflectionErrorKey(503, 'reflection_unavailable', false)).toBe('unavailable')
    expect(reflectionErrorKey(404, 'reflection_side_empty', false)).toBe('side_empty')
    expect(reflectionErrorKey(403, null, false)).toBe('forbidden')
    expect(reflectionErrorKey(null, null, true)).toBe('network')
    expect(reflectionDispositionName(`attachment; filename="a.txt"; filename*=UTF-8''%EC%A0%84.txt`)).toBe('전.txt')
    expect(reflectionDispositionName(null)).toBeNull()
  })
})
