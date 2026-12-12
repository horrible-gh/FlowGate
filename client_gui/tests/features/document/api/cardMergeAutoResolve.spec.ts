import { describe, expect, it } from 'vitest'
import { toCardMergeAutoResolve, toCardMergeState } from '@/features/document/api/cardMerge'
import { MERGE_CLAUDE, MERGE_CODEX, MERGE_VERDICT, mergeAttempt, mergeExhausted, mergeWire } from '@testkit/seed/features/designer/inspector/features/merge/mergeWire'

const STARTED = '2026-11-25T08:00:00+09:00'

describe('auto_resolve on the wire', () => {
  it('reads the contract: tries, unresolved parts, and unknown words kept harmless', () => {
    const tried = (no: number, mode: string, provider: typeof MERGE_CLAUDE, result: string, reason: string) =>
      ({ no, mode, provider, result, reason, reasonSummary: null, reasonCode: null, startedAt: STARTED, endedAt: 'x' })
    expect(toCardMergeState(mergeWire({ auto_resolve: mergeExhausted() }), 'f', 'n').autoResolve).toEqual({
      state: 'exhausted',
      phase: null,
      waiting: null,
      attempt: 3,
      maxAttempts: 3,
      attempts: [
        tried(1, 'ai', MERGE_CLAUDE, 'conflicts_left', '충돌 표시가 남았습니다'),
        tried(2, 'rebase_ai', MERGE_CLAUDE, 'check_failed', 'test_upload_queue 실패'),
        tried(3, 'switch_ai', MERGE_CODEX, 'ai_error', 'AI 실행 오류'),
      ],
      unresolved: [{ path: 'src/queue.ts', hunks: [{ startLine: 12, endLine: 18 }, { startLine: 40, endLine: 40 }] }, { path: 'src/other.ts', hunks: [] }],
      fileCount: null,
    })
    const odd = toCardMergeState(mergeWire({
      auto_resolve: { state: 'running', attempts: [{ mode: 'x', result: 'y', provider: null }, 'bad'], unresolved: [{ hunks: [] }, { path: 'p', hunks: [{ start_line: 'a' }, { start_line: 5 }] }] },
    })).autoResolve!
    expect(odd).toMatchObject({ state: 'running', attempt: 2, maxAttempts: 3 })
    expect(odd.attempts[0]).toMatchObject({ no: 1, mode: null, result: null, provider: null, reason: null, reasonSummary: null })
    expect(odd.unresolved).toEqual([{ path: 'p', hunks: [{ startLine: 5, endLine: 5 }] }])
  })

  it.each([undefined, null, 'x', [], { state: 'nope' }, {}])('auto_resolve %j reads as none', (value) => {
    expect(toCardMergeState(mergeWire(value === undefined ? {} : { auto_resolve: value })).autoResolve).toBeNull()
  })

  it('reads reason_summary and count from the wire, and a bad count reads as none', () => {
    const auto = toCardMergeAutoResolve({
      state: 'skipped_paused',
      count: 3,
      attempts: [mergeAttempt(1, { result: 'check_failed', reason: MERGE_VERDICT, reason_summary: '구문 검사 · a.py:1 · 오류' })],
    })!
    expect(auto.fileCount).toBe(3)
    expect(auto.attempts[0]).toMatchObject({ reason: MERGE_VERDICT, reasonSummary: '구문 검사 · a.py:1 · 오류' })
    for (const count of [0, -1, 'x', null, undefined]) expect(toCardMergeAutoResolve({ state: 'skipped_paused', count })!.fileCount).toBeNull()
  })
})
