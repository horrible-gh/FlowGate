import { describe, expect, it } from 'vitest'
import { APP_MESSAGES } from '@/app/i18n'
import { reflectionDispositionName, toReflectionFileContent, toReflectionList, toReflectionSummary } from '@/features/reflectionWindow/reflectionApi'
import { reflectionEmpty, reflectionErrorKey, reflectionKindCounts, reflectionSummaryText, reflectionSummaryWords, reflectionTimeText } from '@/features/reflectionWindow/reflectionModel'


const LOCALES = ['ko', 'en', 'ja'] as const
type Locale = (typeof LOCALES)[number]

/** The words of one language, read from the app's own dictionary (a missing key shows as itself). */
const wordsOf = (locale: Locale) => (key: string, params: { n: number }) => {
  const found = key.replace(/^gui\./, '').split('.').reduce<unknown>((at, part) => (at as Record<string, unknown> | undefined)?.[part], APP_MESSAGES[locale])
  return typeof found === 'string' ? found.replace('{n}', String(params.n)) : key
}

const rewind = { operation_id: 'op1', removed_at: '2026-12-26T20:00:00', commits: [] }

/** What the server answers for a card, and the words of that state in each language. */
const STATES = [
  { state: 'a work card in the source',
    body: { in_source: true, commit_count: 3, work_count: 2, merge_count: 1, conflict_count: 0, file_count: 4, counts: { M: 3, A: 1 }, rewinds: [] },
    kinds: 'M3 A1',
    words: { ko: '작업 2 · 4파일', en: 'Work 2 · 4 file(s)', ja: '作業 2 · 4ファイル' } },
  { state: 'a work card a rewind took out',
    body: { in_source: false, commit_count: 4, work_count: 0, merge_count: 0, conflict_count: 0, revert_count: 1, file_count: 0, counts: {}, rewinds: [rewind] },
    kinds: '',
    words: { ko: '되돌렸음 · 지금 소스에 없음', en: 'Rewound · not in the source now', ja: '取り消し済み · 現在のソースにありません' } },
  { state: 'a work card run again after a rewind',
    body: { in_source: true, commit_count: 6, work_count: 1, merge_count: 1, conflict_count: 0, revert_count: 1, file_count: 4, counts: { M: 4 }, rewinds: [rewind] },
    kinds: 'M4',
    words: { ko: '작업 1 · 4파일', en: 'Work 1 · 4 file(s)', ja: '作業 1 · 4ファイル' } },
  { state: 'a join',
    body: { in_source: true, commit_count: 3, work_count: 0, merge_count: 2, conflict_count: 1, file_count: 6, counts: { M: 5, A: 1 }, rewinds: [] },
    kinds: 'M5 A1',
    words: { ko: '머지 2 · 충돌 해결 1 · 6파일', en: 'Merge 2 · Conflict resolution 1 · 6 file(s)', ja: 'マージ 2 · 競合解決 1 · 6ファイル' } },
  { state: 'a pull',
    body: { in_source: true, commit_count: 1, work_count: 0, merge_count: 1, conflict_count: 0, file_count: 112, counts: { M: 112 }, rewinds: [] },
    kinds: 'M112',
    words: { ko: '머지 1 · 112파일', en: 'Merge 1 · 112 file(s)', ja: 'マージ 1 · 112ファイル' } },
]

// The reflection screens' reading of the server's answers and the words they build from them (no DOM, no network).
describe('reflection reading', () => {
  it('reads the summary numbers from the API, flat or nested', () => {
    const flat = { commit_count: 3, work_count: 2, file_count: 7, counts: { M: 4, A: 2, D: 1 }, unrecorded_count: 1, store_available: true }
    expect(toReflectionSummary(flat)).toMatchObject({ workCount: 2, fileCount: 7, inSource: null, mergeCount: 0, conflictCount: 0, rewindCount: 0 })
    expect(toReflectionSummary(flat).commitCount).toBe(3)
    expect(toReflectionSummary({ summary: flat }).unrecordedCount).toBe(1)
    expect(toReflectionSummary({ commit_count: 1, file_count: 1, counts: { M: 1 } }).workCount).toBe(1)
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

  it('lists only what a merge changed itself', () => {
    const files = ['a', 'b', 'c', 'd', 'e'].map((name, index) => ({ file_id: index + 1, path: `${name}.txt`, change_type: 'M', before: { exists: true }, after: { exists: true } }))
    const list = toReflectionList({
      summary: { commit_count: 2, work_count: 1, file_count: 5, counts: { M: 5 }, unrecorded_count: 0 },
      commits: [
        { commit_sha: 'b'.repeat(40), commit_kind: 'merge', recorded: true, files: files.map((file, index) => ({ ...file, file_id: index + 10, repeats_work: index > 0 })) },
        { commit_sha: 'a'.repeat(40), commit_kind: 'work', recorded: true, files },
      ],
    })
    expect(reflectionSummaryText(list.summary, wordsOf('ko'))).toBe('작업 1 · 5파일 M5')
    expect(list.commits.map((commit) => [commit.kind, commit.files.map((file) => file.path), commit.repeatedFileCount])).toEqual([
      ['merge', ['a.txt'], 4],
      ['work', ['a.txt', 'b.txt', 'c.txt', 'd.txt', 'e.txt'], 0],
    ])
  })

  it.each(STATES.flatMap((entry) => LOCALES.map((locale) => ({ ...entry, locale }))))('words $state in $locale', ({ body, kinds, words, locale }) => {
    const summary = toReflectionSummary(body)
    expect(reflectionSummaryWords(summary, wordsOf(locale))).toBe(words[locale])
    expect(reflectionSummaryText(summary, wordsOf(locale))).toBe([words[locale], kinds].filter(Boolean).join(' '))
    expect(reflectionKindCounts(summary).map(({ type, n }) => `${type}${n}`).join(' ')).toBe(kinds)
  })

  it('leaves out a merge kind that did not occur, and never says a card was rewound unless the server names the rewind', () => {
    const words = (body: Record<string, unknown>) => reflectionSummaryWords(toReflectionSummary(body), wordsOf('ko'))
    expect(words({ in_source: true, commit_count: 1, work_count: 0, merge_count: 0, conflict_count: 1, file_count: 6 })).toBe('충돌 해결 1 · 6파일')
    // Work committed and not merged yet is not in the source either: nothing took it out.
    expect(words({ in_source: false, commit_count: 1, work_count: 0, merge_count: 0, file_count: 0, rewinds: [] })).toBe('작업 0 · 0파일')
    // What the server cannot tell is not said to be gone.
    expect(words({ in_source: null, commit_count: 2, work_count: 1, merge_count: 1, file_count: 4, rewinds: [rewind] })).toBe('작업 1 · 4파일')
    expect(words({ commit_count: 0 })).toBe('아직 커밋 없음')
  })

  it('reads the line a join merged and the last card of that line', () => {
    const { commits } = toReflectionList({ commits: [
      { commit_sha: 'c'.repeat(40), commit_kind: 'conflict_resolution', line_no: 3, source_node_key: 'gn_5' },
      { commit_sha: 'a'.repeat(40), commit_kind: 'work', line_no: null, source_node_key: null },
    ] })
    expect(commits.map((commit) => [commit.lineNo, commit.sourceNodeKey])).toEqual([[3, 'gn_5'], [null, null]])
  })

  it('reads when a rewind took a commit out, but not for the commit a rewind itself made', () => {
    const { commits } = toReflectionList({ commits: [
      { commit_sha: 'd'.repeat(40), commit_kind: 'revert', undoes: true, removed_at: '2026-12-26T21:00:00' },
      { commit_sha: 'c'.repeat(40), commit_kind: 'merge', undoes: false, removed_at: '2026-12-26T20:00:00' },
      { commit_sha: 'a'.repeat(40), commit_kind: 'merge', removed_at: null },
    ] })
    expect(commits.map((commit) => commit.rewoundAt)).toEqual([null, '2026-12-26T20:00:00', null])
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
