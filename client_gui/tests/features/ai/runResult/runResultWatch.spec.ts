import { describe, expect, it, vi } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { toFlowCommandResult } from '@/features/project/commandResultApi'
import { createRunResultWatch } from '@/features/ai/runResult/runResultWatch'
import RunResultWindow from '@/features/ai/runResult/RunResultWindow.vue'

function raw(over: Record<string, unknown> = {}) {
  return {
    run_id: 'run_1', flow_id: 'f', command_seq: 5, latest: true, scope: 'full', started_at: '2026-11-01T00:00:00.000+00:00',
    ended_at: '2026-11-01T00:00:01.000+00:00', ended: true, state: 'completed', idle_reason: 'completed', next_state: 'completed',
    counts: { done: 3, failed: 0, waiting: 0 },
    nodes: [1, 2, 3].map((i) => ({ node_key: `gn_${i}`, title: `작업 ${i}`, doc_type: 'T', status: 'done', outcome: 'done', stage: null, reason: null, detail: null })),
    failure: null, failures: [], roles: { instruction: [{ kind: 'person' }], execution: [{ kind: 'ai', ai_id: 'aip_x', ai_name: 'Claude' }], review: [] },
    message_count: 1,
    messages: [{ kind: 'event', event: 'node_state', code: 'review_approved', node_key: 'gn_1', title: '작업 1', from: 'open', to: 'done', at: '2026-11-01T00:00:00.500+00:00', error: false }],
    ...over,
  }
}

describe('when the first window opens', () => {
  it('shows review hold as a warning with its count and no raw reason in the summary', async () => {
    const result = toFlowCommandResult(raw({ state: 'waiting', next_state: 'needs_intervention',
      counts: { done: 0, failed: 0, waiting: 1 }, nodes: [{ node_key: 'gn_1', title: 'Review',
        status: 'review', outcome: 'waiting', reason: 'review_hold', detail: 'review_not_passed:review_verdict_hold' }] }))
    const watch = createRunResultWatch({ load: vi.fn(async () => result) })
    watch.arm('f', null)
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 1 })
    await settle()
    expect(watch.state.resultOpen).toBe(true)
    await mountApp(RunResultWindow, { props: { result, open: true } })
    await settle()
    const view = document.querySelector('[data-test="run-result"]')!
    expect(view.querySelector('.is-held')).not.toBeNull()
    expect(view.textContent).toContain('검토 보류')
    expect(view.textContent).toContain('보류 1')
    // the held state shows an orange triangle, done / held / failed, who acts next and the hold's own reason line
    expect(view.querySelector('[data-test="run-result-warning"] path')).not.toBeNull()
    expect(view.querySelector('[data-test="run-result-state"] .run-result-symbol')!.textContent?.trim()).toBe('')
    expect(view.querySelector('[data-test="run-result-counts"]')!.textContent?.replace(/\s+/g, ' ').trim()).toBe('완료 0 · 보류 1 · 실패 0')
    expect(view.textContent).toContain('완료 / 보류 / 실패')
    expect(view.querySelector('[data-test="run-result-next"]')!.textContent).toBe('사람 확인 대기')
    expect(view.querySelector('[data-test="run-result-steps"] li.is-held')!.textContent).toBe('Review · 검토 보류')
    expect(view.querySelector('[data-test="run-result-hold"]')!.textContent).toContain('보류 사유')
    expect(view.querySelector('[data-test="run-result-hold"]')!.textContent).toContain('확인 카드에서 직접 승인하거나 반려해 주세요')
    expect(view.querySelector('[data-test="run-result-failure"]')).toBeNull()
    expect(view.textContent).not.toContain('review_not_passed')
    expect(view.textContent).not.toContain('needs_intervention')
  })

  it.each([['completed', true], ['failed', true], ['waiting', false], ['stopped', false]])('a command that ends %s sets the window open: %s', async (state, shown) => {
    const load = vi.fn(async () => toFlowCommandResult(raw({ state })))
    const watch = createRunResultWatch({ load })
    watch.arm('f', { runId: 'run_1', status: 'idle', lastEventSeq: 4 })
    watch.observe('f', { runId: 'run_1', status: 'running', lastEventSeq: 6 })
    expect(load).not.toHaveBeenCalled()                                   // the run is not idle yet
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 9 })
    await settle()
    expect(load).toHaveBeenCalledWith('run_1')
    expect(watch.state.resultOpen).toBe(shown)
    expect(Object.keys(watch.pending)).toEqual([])
  })

  it('keeps watching an older command or one still going, and ignores the run as it was before the command', async () => {
    const answers = [raw({ command_seq: 3 }), raw({ ended: false, state: 'running' }), raw()]
    const load = vi.fn(async () => toFlowCommandResult(answers.shift()))
    const watch = createRunResultWatch({ load })
    watch.arm('f', { runId: 'run_1', status: 'idle', lastEventSeq: 4 })
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 4 })
    expect(load).not.toHaveBeenCalled()
    for (const seq of [5, 6, 7]) {
      watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: seq })
      await settle()
    }
    expect(load).toHaveBeenCalledTimes(3)
    expect(watch.state.resultOpen).toBe(true)
  })

  it('a gone or refused read (404 / 403) and another Project drop the watch with no window', async () => {
    // a read refused for good drops the watch with no window; a passing read failure keeps it, to be read again
    for (const status of [404, 403]) {
      const watch = createRunResultWatch({ load: vi.fn(async () => { throw Object.assign(new Error('x'), { status }) }) })
      watch.arm('f', null)
      watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 1 })
      await settle()
      expect(watch.state.resultOpen).toBe(false)
      expect(Object.keys(watch.pending)).toEqual([])
    }
    const watch = createRunResultWatch({ load: vi.fn(async () => { throw new Error('x') }) })
    watch.arm('f', null)
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 1 })
    await settle()
    expect(watch.state.resultOpen).toBe(false)
    expect(Object.keys(watch.pending)).toEqual(['f'])                       // a passing failure keeps it
    watch.arm('g', null)
    watch.clear()
    expect(Object.keys(watch.pending)).toEqual([])
  })
})

describe('a command that waits and may still go on', () => {
  const waiting = () => raw({ state: 'waiting', continues: true, idle_reason: 'waiting_approval', next_state: 'waiting_approval' })

  it('opens nothing while it waits, keeps watching its own command and opens once when the save completes it', async () => {
    const answers = [waiting(), raw()]
    const load = vi.fn(async () => toFlowCommandResult(answers.shift()))
    const watch = createRunResultWatch({ load })
    watch.arm('f', { runId: 'run_1', status: 'idle', lastEventSeq: 4 })
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 6 })     // the run-all command waits for manual writing
    await settle()
    expect(watch.state.resultOpen).toBe(false)
    expect(Object.keys(watch.pending)).toEqual(['f'])
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 6 })     // nothing new: no read
    expect(load).toHaveBeenCalledTimes(1)
    watch.observe('f', { runId: 'run_1', status: 'running', lastEventSeq: 8 })  // the person's save woke it
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 12 })    // and it completed
    await settle()
    expect(load).toHaveBeenLastCalledWith('run_1', 5)                           // its own command, by its seq
    expect(watch.state.resultOpen).toBe(true)
    expect(watch.state.result?.state).toBe('completed')
    expect(Object.keys(watch.pending)).toEqual([])
    watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 13 })
    expect(load).toHaveBeenCalledTimes(2)                                       // once only
  })

  it('a failure after it went on opens the window once', async () => {
    const failed = raw({
      state: 'failed', idle_reason: 'waiting_approval', next_state: 'waiting_approval', counts: { done: 0, failed: 1, waiting: 0 },
      failure: { node_key: 'gn_1', title: '작업 1', code: 'ai_unavailable', detail: 'inactive' },
    })
    const answers = [waiting(), waiting(), failed]
    const load = vi.fn(async () => toFlowCommandResult(answers.shift()))
    const watch = createRunResultWatch({ load })
    watch.arm('f', { runId: 'run_1', status: 'idle', lastEventSeq: 4 })
    for (const seq of [6, 7, 9]) {
      watch.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: seq })
      await settle()
    }
    expect(load).toHaveBeenCalledTimes(3)
    expect(watch.state.resultOpen).toBe(true)
    expect(watch.state.result?.state).toBe('failed')
    expect(watch.state.seq).toBe(1)
  })

  it('a waiting command that can no longer go on, another run, or the next command ends its watch with no window', async () => {
    const ended = createRunResultWatch({ load: vi.fn(async () => toFlowCommandResult(raw({ state: 'waiting', continues: false }))) })
    ended.arm('f', { runId: 'run_1', status: 'idle', lastEventSeq: 4 })
    ended.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 6 })
    await settle()
    expect(Object.keys(ended.pending)).toEqual([])
    expect(ended.state.resultOpen).toBe(false)

    const load = vi.fn(async () => toFlowCommandResult(waiting()))
    const moved = createRunResultWatch({ load })
    moved.arm('f', { runId: 'run_1', status: 'idle', lastEventSeq: 4 })
    moved.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 6 })
    await settle()
    moved.observe('f', { runId: 'run_2', status: 'idle', lastEventSeq: 1 })     // a Time Machine took the run away
    expect(Object.keys(moved.pending)).toEqual([])
    expect(load).toHaveBeenCalledTimes(1)

    const next = createRunResultWatch({ load: vi.fn(async () => toFlowCommandResult(waiting())) })
    next.arm('f', { runId: 'run_1', status: 'idle', lastEventSeq: 4 })
    next.observe('f', { runId: 'run_1', status: 'idle', lastEventSeq: 6 })
    await settle()
    next.arm('f', { runId: 'run_1', status: 'idle', lastEventSeq: 6 })          // the next command replaces the watch
    expect(next.pending.f.commandSeq).toBeNull()
  })
})
