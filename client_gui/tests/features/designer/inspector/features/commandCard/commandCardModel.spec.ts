import { describe, expect, it } from 'vitest'
import { inspectorCardWorkReadOnly } from '@/features/designer/inspector/inspectorTarget'
import {
  commandCardFailure,
  commandCardViewLocked,
  commandClockSpan,
  commandDraftOf,
  commandDraftsUnchanged,
  commandFactsOf,
  commandLastLines,
  commandOneLine,
  commandOutputNote,
  commandProblem,
  commandResultView,
  commandRunBadge,
  commandRunLine,
  commandSeconds,
  commandWords,
  commandsMoved,
  commandsSummary,
} from '@/features/designer/inspector/features/commandCard/commandCardModel'
import { inspectorCardState } from '@/features/designer/inspector/inspectorTarget'

const run = (over: Record<string, unknown> = {}) => ({ status: 'succeeded', total: 3, succeeded: 3, stoppedAt: null, current: null, ...over })

describe('command card model', () => {
  it('summarizes the commands line', () => {
    expect(commandsSummary(0)).toBeNull()
    expect(commandsSummary(1)).toEqual({ key: 'commands.summary', params: { count: 1 } })
    expect(commandsSummary(3)).toEqual({ key: 'commands.summary', params: { count: 3 } })
  })

  it('gives the run history line one badge, without the run number, the time or the stop point', () => {
    expect(commandRunBadge(run({ total: 2, succeeded: 2 }))).toEqual({ key: 'badge.succeeded', params: { total: 2, succeeded: 2 }, tone: 'success' })
    expect(commandRunBadge(run({ status: 'running', succeeded: 1, current: 2 }))).toEqual({ key: 'badge.running', params: {}, tone: 'info' })
    expect(commandRunBadge(run({ status: 'partial', total: 2, succeeded: 1 }))).toMatchObject({ key: 'badge.partial', tone: 'warning' })
    expect(commandRunBadge(run({ status: 'failed', total: 2, succeeded: 1, stoppedAt: 2 }))).toEqual({ key: 'badge.failed', params: { total: 2, succeeded: 1 }, tone: 'danger' })
    expect(commandRunBadge(run({ status: 'interrupted' }))).toMatchObject({ key: 'badge.interrupted', tone: 'danger' })
  })

  it('names a run by how it ended', () => {
    expect(commandRunLine(run())).toMatchObject({ key: 'run.succeeded', tone: 'success' })
    expect(commandRunLine(run({ status: 'running', succeeded: 1, current: 2 }))).toMatchObject({ key: 'run.running', tone: 'info', params: { current: 2, total: 3 } })
    expect(commandRunLine(run({ status: 'partial', succeeded: 2 }))).toMatchObject({ key: 'run.partial', tone: 'warning' })
    expect(commandRunLine(run({ status: 'failed', succeeded: 0, stoppedAt: 1 }))).toMatchObject({ key: 'run.stopped', tone: 'danger', params: { stopped: 1 } })
    expect(commandRunLine(run({ status: 'interrupted' }))).toMatchObject({ key: 'run.interrupted', tone: 'danger' })
    expect(commandResultView('skipped')).toEqual({ key: 'result.skipped', tone: 'neutral' })
    expect(commandResultView('whatever')).toEqual({ key: 'result.failed', tone: 'danger' })
    expect(commandSeconds(null)).toBeNull()
    expect(commandSeconds(120)).toBe(1)
    expect(commandSeconds(25400)).toBe(25)
  })

  it('checks a command before it is sent', () => {
    const draft = commandDraftOf({ command: 'cp a b', cwd: '.', timeoutSeconds: 300, onFailure: 'stop' })
    expect(draft).toMatchObject({ command: 'cp a b', cwd: '', timeout: '300', onFailure: 'stop' })
    expect(commandProblem(draft)).toBeNull()
    expect(commandFactsOf(draft)).toEqual({ command: 'cp a b', cwd: '.', timeoutSeconds: 300, onFailure: 'stop' })
    expect(commandProblem({ ...draft, command: '  ' })).toBe('command_required')
    expect(commandProblem({ ...draft, command: 'x'.repeat(2001) })).toBe('command_too_long')
    expect(commandProblem({ ...draft, cwd: '/etc' })).toBe('cwd_invalid')
    expect(commandProblem({ ...draft, cwd: 'a/../b' })).toBe('cwd_invalid')
    expect(commandProblem({ ...draft, timeout: '0' })).toBe('timeout_range')
    expect(commandProblem({ ...draft, timeout: '1.5' })).toBe('timeout_range')
  })

  it('keeps a typed command on one line, cuts it at its spaces and keeps the last lines of an output', () => {
    expect(commandOneLine('cp a \\\r\n\tb')).toBe('cp a \\ b')
    expect(commandWords('cp  a b')).toEqual(['cp', '  ', 'a', ' ', 'b'])
    expect(commandWords('cp  a b').join('')).toBe('cp  a b')
    expect(commandLastLines('1\n2\n3\n4\n\n')).toBe('2\n3\n4')
    expect(commandLastLines('1')).toBe('1')
    expect(commandLastLines('\n')).toBe('')
  })

  it('names when a command ran, only its start while it runs', () => {
    const [from, to] = ['2026-01-02T03:04:05', '2026-01-02T03:04:07']
    expect(commandClockSpan(from, to)).toBe('03:04:05 ~ 03:04:07')
    expect(commandClockSpan(from, null)).toBe('03:04:05')
    expect(commandClockSpan(null, null)).toBe('')
  })

  it('tells a changed form from the stored list and moves a line', () => {
    const stored = [
      { command: 'a', cwd: '.', timeoutSeconds: 300, onFailure: 'stop' as const },
      { command: 'b', cwd: 'out', timeoutSeconds: 10, onFailure: 'continue' as const },
    ]
    const drafts = stored.map((facts) => commandDraftOf(facts))
    expect(commandDraftsUnchanged(drafts, stored)).toBe(true)
    expect(commandDraftsUnchanged(commandsMoved(drafts, 0, 1), stored)).toBe(false)
    expect(commandsMoved(['a', 'b', 'c'], 2, -1)).toEqual(['a', 'c', 'b'])
    expect(commandsMoved(['a', 'b'], 0, -1)).toEqual(['a', 'b'])
    drafts[0]!.timeout = '301'
    expect(commandDraftsUnchanged(drafts, stored)).toBe(false)
  })

  it('words a refusal and names the command it is about', () => {
    const base = { code: null, status: null, network: false, message: '', field: null, reason: null }
    expect(commandCardFailure({ ...base, network: true })).toMatchObject({ key: 'network' })
    expect(commandCardFailure({ ...base, code: 'commands_running', status: 409 })).toMatchObject({ key: 'commands_running' })
    expect(commandCardFailure({ ...base, code: 'token_kind_not_allowed', status: 403 })).toMatchObject({ key: 'forbidden' })
    expect(commandCardFailure({ ...base, code: 'invalid_request', status: 422, field: 'commands[2].command', reason: 'unbalanced_quote' }))
      .toEqual({ key: 'invalid', message: 'commands[2].command: unbalanced_quote', index: 2 })
  })

  it('keeps the card changeable while a Graph run waits on it, and locked where the view really is read only', () => {
    expect(commandCardViewLocked({ readOnly: null })).toBe(false)
    expect(commandCardViewLocked({ readOnly: 'revision', editLock: 'run' })).toBe(false)
    expect(commandCardViewLocked({ readOnly: 'revision', editLock: null })).toBe(true)
    expect(commandCardViewLocked({ readOnly: 'revision', editLock: 'unknown' })).toBe(true)
    expect(commandCardViewLocked({ readOnly: 'archived', editLock: 'run' })).toBe(true)
    expect(commandCardViewLocked({ readOnly: 'conflict', editLock: 'run' })).toBe(true)
    // The latest revision: confirmed and not run, a run stopped at this card with an error, or a run that ended.
    expect(commandCardViewLocked({ readOnly: 'revision', editLock: null, viewsLatest: true })).toBe(false)
    expect(commandCardViewLocked({ readOnly: 'revision', editLock: 'unknown', viewsLatest: true })).toBe(false)
    // A past revision outside a run, an archived Flow and an ownership conflict stay locked.
    expect(commandCardViewLocked({ readOnly: 'revision', editLock: null, viewsLatest: false })).toBe(true)
    expect(commandCardViewLocked({ readOnly: 'archived', editLock: null, viewsLatest: true })).toBe(true)
    expect(commandCardViewLocked({ readOnly: 'conflict', editLock: null, viewsLatest: true })).toBe(true)
    expect(commandCardViewLocked(null)).toBe(false)
  })

  it('locks exactly where the test card locks (inspectorCardWorkReadOnly)', () => {
    for (const readOnly of [null, 'revision', 'archived', 'conflict'] as const) {
      for (const editLock of [undefined, null, 'run', 'unknown', 'archived'] as const) {
        for (const viewsLatest of [undefined, true, false]) {
          const target = { readOnly, editLock, viewsLatest }
          expect(commandCardViewLocked(target)).toBe(inspectorCardWorkReadOnly(target) !== null)
        }
      }
    }
  })

  it('words the server note of a command that had no work folder to run in', () => {
    expect(commandOutputNote('worktree_unavailable: provision_failed')).toEqual({ key: 'window.output_worktree', params: { reason: 'provision_failed' } })
    expect(commandOutputNote('worktree_unavailable')).toEqual({ key: 'window.output_worktree', params: { reason: 'worktree_missing' } })
    expect(commandOutputNote('ssh: worktree_unavailable')).toBeNull()
    expect(commandOutputNote('')).toBeNull()
  })

  it('gives a command card no AI card state while a document card with the same run has one', () => {
    const nodeRun = { status: 'done', nodeRunning: false, openedAt: null, finishedAt: null, resultDocId: null }
    expect(inspectorCardState({ nodeType: 'exec', nodeId: 'gn_1', nodeRun: null })).toBeNull()
    expect(inspectorCardState({ nodeType: 'exec', nodeId: 'gn_1', nodeRun })).toBeNull()
    expect(inspectorCardState({ nodeType: 'document', nodeId: 'gn_1', nodeRun })).not.toBeNull()
  })
})
