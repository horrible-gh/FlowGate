import { afterEach, describe, expect, it, vi } from 'vitest'
import { effectScope, type EffectScope } from 'vue'
import type { FlowAiActivity, ProjectGitStatus } from '@/features/project'
import { refreshFlowTabConflicts, useFlowTabConflicts } from '@/features/designer/center/flowTabConflicts'
import { settle } from '@testkit/time/settle'

const IDLE: FlowAiActivity = { active: false, runId: null, status: null, actionScope: null, conflictProgress: null }

function gitStatus(groups: string[]): ProjectGitStatus {
  return {
    enabled: true, baseBranch: 'main', slots: [],
    pending: groups.map((groupId) => ({ groupId, status: 'conflict', mergeId: 553, acDocId: null, reviewState: null, finalApprovalBound: false, plan: null })),
    baseDirty: { files: [], mergeInProgress: false, aiRun: false },
    baseUntracked: { files: [], truncated: false, total: null },
  }
}

const flush = () => settle(8)

let scope: EffectScope | null = null
afterEach(() => { scope?.stop(); scope = null })

describe('refreshFlowTabConflicts', () => {
  it('reads git/status again, so the mark of an aborted pull conflict goes without any event', async () => {
    const server = { status: gitStatus(['f86']) }
    const source = {
      loadStatus: vi.fn(async () => server.status),
      loadAiActivity: vi.fn(async () => IDLE),
      subscribe: vi.fn(() => () => {}),
    }
    scope = effectScope()
    const marks = scope.run(() => useFlowTabConflicts({ projectId: () => 'p', flows: () => ['f86', 'other'], graphConflicts: () => ({}), source }))!
    await flush()
    expect(marks.value).toEqual({ f86: { state: 'conflict' } })
    // The server closed the session; no event reaches this screen.
    server.status = gitStatus([])
    await flush()
    expect(marks.value).toEqual({ f86: { state: 'conflict' } })
    const reads = source.loadStatus.mock.calls.length
    refreshFlowTabConflicts('f86')
    await flush()
    expect(source.loadStatus.mock.calls.length).toBe(reads + 1)
    expect(marks.value).toEqual({})
  })

  it('after the tabs are gone it reads nothing', async () => {
    const source = { loadStatus: vi.fn(async () => gitStatus([])), loadAiActivity: vi.fn(async () => IDLE), subscribe: vi.fn(() => () => {}) }
    const own = effectScope()
    own.run(() => useFlowTabConflicts({ projectId: () => 'p', flows: () => ['a'], graphConflicts: () => ({}), source }))
    await flush()
    own.stop()
    const reads = source.loadStatus.mock.calls.length
    refreshFlowTabConflicts()
    await flush()
    expect(source.loadStatus.mock.calls.length).toBe(reads)
  })
})
