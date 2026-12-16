import { describe, expect, it } from 'vitest'
import { toCardMergeAutoResolve } from '@/features/document/api/cardMerge'
import {
  MERGE_REASON_MAX,
  mergeAutoCurrent,
  mergeAutoProgress,
  mergeAutoReason,
  mergeAutoResultKey,
  mergeAutoRunning,
  mergeCountKey,
  mergeHunkRange,
  mergeReasonKey,
  mergeScreenOf,
  mergeToneOfState,
  mergeToneOfStatus,
  mergeVerdictLine,
  mergeWorkOf,
} from '@/features/designer/inspector/features/merge/mergeModel'
import { MERGE_VERDICT, mergeAttempt } from '@testkit/seed/features/designer/inspector/features/merge/mergeWire'

const runOf = (status: string, integrationStatus: string) => ({ nodeRun: { status, openedAt: null, finishedAt: null, resultDocId: null, integrationStatus } }) as Parameters<typeof mergeWorkOf>[0]
const VERDICT_LINE = 'python_ast · server/app/queue.py:42 · invalid syntax (+1)'

describe('merge work, tone, screen and reason keys', () => {
  it('tells whether a node run has merge work', () => {
    expect(mergeWorkOf(runOf('review', 'pending'))).toBe(true)
    expect(mergeWorkOf(runOf('done', 'integrated'))).toBe(false)
    expect(mergeWorkOf({ nodeRun: null })).toBe(false)
  })

  it('gives waiting and progress states the info tone and a person-must-choose state the danger tone', () => {
    expect(['waiting', 'catching_up', 'needs_choice', 'failed', 'hidden'].map(mergeToneOfState)).toEqual(['info', 'info', 'danger', 'danger', null])
    expect(['pending', 'integrating', 'conflict', 'failed', null].map(mergeToneOfStatus)).toEqual(['info', 'info', 'danger', 'danger', null])
  })

  it('picks the screen from the state, whether work was shown, and whether the person is picking', () => {
    expect(mergeScreenOf(null, false, false)).toBe('loading')
    expect(mergeScreenOf('hidden', true, false)).toBe('merged')
    expect(mergeScreenOf('hidden', false, false)).toBe('none')
    expect(mergeScreenOf('needs_choice', true, true)).toBe('pick')
  })

  it('reads a reason as its key before the colon, and an unknown one as other', () => {
    expect(mergeReasonKey('merge_session:12')).toBe('merge_session')
    expect(mergeReasonKey('weird')).toBe('other')
  })
})

describe('the automatic resolution model', () => {
  it('knows when it runs, which try is current, the n of max, and a hunk range', () => {
    const running = toCardMergeAutoResolve({ state: 'running', attempt: 9, max_attempts: 3, attempts: [mergeAttempt(1, { result: 'conflicts_left' }), mergeAttempt(2)] })!
    expect(mergeAutoRunning(running)).toBe(true)
    expect(mergeAutoRunning(null)).toBe(false)
    expect(mergeAutoCurrent(running)?.no).toBe(2)
    expect(mergeAutoCurrent(toCardMergeAutoResolve({ state: 'exhausted', attempt: 1, attempts: [mergeAttempt(1, { result: 'resolved' }), mergeAttempt(2, { result: 'timeout' })] }))?.no).toBe(1)
    expect(mergeAutoCurrent(toCardMergeAutoResolve({ state: 'running', attempts: [] }))).toBeNull()
    expect(mergeAutoProgress(running)).toEqual({ n: 3, max: 3 })
    expect(mergeAutoProgress(toCardMergeAutoResolve({ state: 'running', attempt: 0, max_attempts: 3 })!)).toEqual({ n: 1, max: 3 })
    expect([mergeHunkRange({ startLine: 12, endLine: 18 }), mergeHunkRange({ startLine: 7, endLine: 7 })]).toEqual(['12–18', '7'])
  })

  it('reads a result the screen does not know as the plain unknown key', () => {
    expect(['ai_error', 'check_failed', 'conflicts_left'].map(mergeAutoResultKey)).toEqual(['ai_error', 'check_failed', 'conflicts_left'])
    expect([null, undefined, '', 'provider_failed'].map(mergeAutoResultKey)).toEqual(['unknown', 'unknown', 'unknown', 'unknown'])
  })

  it('makes the reason line from the summary, else from the JSON verdict, else from the cut text', () => {
    expect(mergeAutoReason({ reason: MERGE_VERDICT, reasonSummary: ' 구문 검사 실패 ' })).toEqual({ line: '구문 검사 실패', raw: MERGE_VERDICT })
    expect(mergeAutoReason({ reason: MERGE_VERDICT, reasonSummary: null })).toEqual({ line: VERDICT_LINE, raw: MERGE_VERDICT })
    expect(mergeAutoReason({ reason: `verification_failed: ${MERGE_VERDICT}`, reasonSummary: null }).line).toBe(VERDICT_LINE)
    expect(mergeAutoReason({ reason: '충돌 표시가 남았습니다', reasonSummary: null })).toEqual({ line: '충돌 표시가 남았습니다', raw: null })
    const broken = `{"status": "failed", "failures": [{"path": "${'x'.repeat(200)}`
    const cut = mergeAutoReason({ reason: broken, reasonSummary: null })
    expect(cut.line.endsWith('…')).toBe(true)
    expect(cut.line.length).toBe(MERGE_REASON_MAX + 1)
    expect(cut.raw).toBe(broken)
    expect(mergeAutoReason({ reason: null, reasonSummary: null })).toEqual({ line: '', raw: null })
    expect(mergeVerdictLine({ check: 'pytest', file: 'tests/a.py', error: 'boom' })).toBe('pytest · tests/a.py · boom')
    expect(mergeVerdictLine({ status: 'failed', failures: [] })).toBeNull()
  })

  it('falls back to the no-count key when a sentence has no count', () => {
    expect([mergeCountKey('k', 2), mergeCountKey('k', 0), mergeCountKey('k', null), mergeCountKey('k', undefined)]).toEqual(['k', 'k_nocount', 'k_nocount', 'k_nocount'])
  })
})
