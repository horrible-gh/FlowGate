import { describe, expect, it, vi } from 'vitest'
import { settle } from '@testkit/time/settle'
import { parseDesignerSession } from '@/features/project/designerSessionStorage'
import { createRunResultWatch, runResultKey } from '@/features/ai/runResult/runResultWatch'
import { failed, httpError, idle, result, waiting } from '@testkit/seed/features/ai/runResultWatchFixtures'

describe('after a reload the watch comes back from the snapshot, and a shown result is never shown again', () => {
  it('a result already shown before the reload is not shown again; the watch ends', async () => {
    const before = createRunResultWatch({ load: vi.fn(async () => result()) })
    before.arm('f', idle(4))
    before.observe('f', idle(9))
    await settle()
    expect(before.state.resultOpen).toBe(true)
    const saved = before.persisted()
    expect(saved.seen).toEqual([{ flowId: 'f', keys: [runResultKey(result())] }])

    // The window was shown; the same command is armed again by a stale snapshot entry.
    const load = vi.fn(async () => result())
    const after = createRunResultWatch({ load })
    after.restore([{ flowId: 'f', runId: 'run_1', commandSeq: 5, afterSeq: 4 }], saved.seen)
    after.observe('f', idle(9))
    await settle()
    expect(load).toHaveBeenCalledWith('run_1', 5)                            // its own command, by its seq
    expect(after.state.resultOpen).toBe(false)
    expect(Object.keys(after.pending)).toEqual([])
  })

  it('a watch armed before the reload whose result was not shown opens it once after the reload', async () => {
    for (const final of [result(), failed()]) {
      const before = createRunResultWatch({ load: vi.fn(async () => waiting({ end_seq: 6 })) })
      before.arm('f', idle(4))
      before.observe('f', idle(6))
      await settle()
      const saved = before.persisted()
      expect(saved.watches).toEqual([{ flowId: 'f', runId: 'run_1', commandSeq: 5, afterSeq: 4 }])
      // Through the snapshot as sessionStorage keeps it.
      const snapshot = parseDesignerSession(JSON.stringify({
        v: 2, projectId: 'p', projects: [{ projectId: 'p', expandedGroupIds: [] }], explorer: { selection: null, expandedGroupIds: [] },
        tabs: [{ projectId: 'p', flowId: 'f', name: 'F', groupId: null }],
        activeFlowId: 'f', leftMode: 'project', rightTool: 'palette', runWatches: saved.watches, runSeen: saved.seen,
      }))!
      expect(snapshot.runWatches).toEqual(saved.watches)
      const load = vi.fn(async () => final)
      const after = createRunResultWatch({ load })
      after.restore(snapshot.runWatches!, snapshot.runSeen ?? [])
      after.observe('f', idle(9))
      await settle()
      expect(after.state.result?.state).toBe(final.state)
      expect(after.state.seq).toBe(1)
      after.observe('f', idle(10))
      expect(load).toHaveBeenCalledTimes(1)
    }
  })

  it('a watch armed before the command was known reads the latest command after the reload', async () => {
    const before = createRunResultWatch({ load: vi.fn() })
    before.arm('f', idle(4))
    const saved = before.persisted()
    expect(saved.watches).toEqual([{ flowId: 'f', runId: 'run_1', commandSeq: null, afterSeq: 4 }])
    const load = vi.fn(async () => result())
    const after = createRunResultWatch({ load })
    after.restore(saved.watches, [])
    after.observe('f', idle(4))                                              // the run as it was before the command
    expect(load).not.toHaveBeenCalled()
    after.observe('f', idle(9))
    await settle()
    expect(load).toHaveBeenCalledWith('run_1')
    expect(after.state.resultOpen).toBe(true)
  })

  it('a restored watch whose command is gone (404) or refused (403) ends with no window', async () => {
    for (const status of [404, 403]) {
      const load = vi.fn(async (..._args: unknown[]) => { throw httpError(status) })
      const after = createRunResultWatch({ load })
      after.restore([{ flowId: 'f', runId: 'run_1', commandSeq: 5, afterSeq: 4 }], [])
      after.observe('f', idle(9))
      await settle()
      expect(Object.keys(after.pending)).toEqual([])
      expect(after.state.resultOpen).toBe(false)
    }
  })

  it('the snapshot keeps only the entries that read, and the shown results stay bounded', async () => {
    const snapshot = parseDesignerSession(JSON.stringify({
      v: 2, projectId: 'p', projects: [{ projectId: 'p', expandedGroupIds: [] }], explorer: { selection: null, expandedGroupIds: [] }, tabs: [], activeFlowId: null,
      leftMode: 'project', rightTool: 'palette',
      runWatches: [{ flowId: 'f', runId: 'run_1', commandSeq: 5, afterSeq: 4 }, { flowId: '', runId: 'r' }, 'x',
        { flowId: 'g', runId: null, commandSeq: 3, afterSeq: 1 }],
      runSeen: [{ flowId: 'f', keys: ['a', 1] }, { flowId: 'h' }],
    }))!
    expect(snapshot).not.toBeNull()
    expect(snapshot.runWatches).toEqual([{ flowId: 'f', runId: 'run_1', commandSeq: 5, afterSeq: 4 }])
    expect(snapshot.runSeen).toEqual([{ flowId: 'f', keys: ['a'] }])
    const plain = parseDesignerSession(JSON.stringify({
      v: 2, projectId: 'p', projects: [{ projectId: 'p', expandedGroupIds: [] }], explorer: { selection: null, expandedGroupIds: [] }, tabs: [], activeFlowId: null,
      leftMode: 'project', rightTool: 'palette',
    }))!
    expect('runWatches' in plain).toBe(false)
    expect('runSeen' in plain).toBe(false)

    const watch = createRunResultWatch({ load: vi.fn() })
    watch.restore([], [{ flowId: 'f', keys: Array.from({ length: 30 }, (_, i) => `k${i}`) }])
    expect(watch.persisted().seen[0].keys).toHaveLength(20)
    expect(watch.persisted().seen[0].keys[19]).toBe('k29')
  })
})
