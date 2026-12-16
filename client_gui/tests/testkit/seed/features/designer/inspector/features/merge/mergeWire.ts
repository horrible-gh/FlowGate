// The merge state of one card as the server sends it, and the parts of its automatic conflict resolution.

/** The card every merge spec looks at, and the attempt its merge state names. */
export const MERGE_NODE = 'gn_4'
export const MERGE_ATTEMPT = 'att_4'

/** One AI the server names (the card's default one, and a second one to pick). */
export const MERGE_CLAUDE = { id: 'aip_x', name: 'Claude' }
export const MERGE_CODEX = { id: 'aip_y', name: 'Codex' }

/**
 * A merge state read as the server sends it: a conflict the person has to choose in, with two open files. `over`
 * replaces fields. There is no `flow_id`; the decoder then takes the flow the read asked about.
 */
export function mergeWire(over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    node_key: MERGE_NODE,
    attempt_id: MERGE_ATTEMPT,
    state: 'needs_choice',
    integration_status: 'conflict',
    reason: 'conflict_deferred',
    blocked_by: null,
    files: [{ path: 'a.ts', resolved: false }, { path: 'b.ts', resolved: false }],
    session: null,
    resolving: null,
    default_provider: MERGE_CLAUDE,
    actions: ['ai_resolve', 'pick', 'discard_rerun'],
    ...over,
  }
}

/** One automatic try as the server sends it; a running one by default. */
export function mergeAttempt(no: number, over: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    no,
    mode: 'ai',
    provider: MERGE_CLAUDE,
    result: 'running',
    reason: null,
    started_at: '2026-11-25T08:00:00+09:00',
    ended_at: null,
    ...over,
  }
}

/** The automatic resolution after three failed tries, with two files it could not settle. */
export type MergeWireAuto = Record<string, unknown> & { attempts: Record<string, unknown>[] }

export function mergeExhausted(over: Record<string, unknown> = {}): MergeWireAuto {
  return {
    state: 'exhausted',
    attempt: 3,
    max_attempts: 3,
    attempts: [
      mergeAttempt(1, { result: 'conflicts_left', reason: '충돌 표시가 남았습니다', ended_at: 'x' }),
      mergeAttempt(2, { mode: 'rebase_ai', result: 'check_failed', reason: 'test_upload_queue 실패', ended_at: 'x' }),
      mergeAttempt(3, { mode: 'switch_ai', provider: MERGE_CODEX, result: 'ai_error', reason: 'AI 실행 오류', ended_at: 'x' }),
    ],
    unresolved: [
      { path: 'src/queue.ts', hunks: [{ start_line: 12, end_line: 18 }, { start_line: 40, end_line: 40 }] },
      { path: 'src/other.ts', hunks: [] },
    ],
    ...over,
  } as MergeWireAuto
}

/** The merge state while the second automatic try runs (the card is catching up, no button is offered). */
export function mergeRunning(over: Record<string, unknown> = {}): Record<string, unknown> {
  return mergeWire({
    state: 'catching_up',
    integration_status: 'integrating',
    actions: [],
    files: [{ path: 'a.ts', resolved: false }],
    auto_resolve: {
      state: 'running',
      attempt: 2,
      max_attempts: 3,
      attempts: [
        mergeAttempt(1, { result: 'conflicts_left', reason: '충돌 표시가 남았습니다', ended_at: 'x' }),
        mergeAttempt(2, { mode: 'rebase_ai', provider: MERGE_CODEX }),
      ],
      unresolved: [],
    },
    ...over,
  })
}

/** A merge state of a card whose merge is done. */
export function mergeDone(over: Record<string, unknown> = {}): Record<string, unknown> {
  return mergeWire({ state: 'hidden', integration_status: 'integrated', actions: [], ...over })
}

/** A check verdict as the server writes it into a failed try's reason: two failures, the first one is named. */
export const MERGE_VERDICT = JSON.stringify({
  status: 'failed',
  checked: 2,
  failure_count: 2,
  warnings: [],
  preexisting: 0,
  skipped: 0,
  failures: [
    { path: 'server/app/queue.py', checker: 'python_ast', line: 42, message: 'invalid syntax' },
    { path: 'server/app/other.py', checker: 'python_ast', line: 7, message: 'unexpected indent' },
  ],
})
