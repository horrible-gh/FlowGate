// A run command whose draft confirmation the server refused for its issues (rule 4: a cycle in the saved draft).
// Before, the command ended with no word: no POST /runs went out and only the cards showed the issue border.
// It is now the command's refusal: the run error holds graph_validation_failed, and the issues stay on the draft.
// Any other refused confirmation keeps its old behaviour (a notice, no run error).
import { describe, expect, it, onTestFinished, vi } from 'vitest'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphSource, FlowRunCommand, FlowRunInfo } from '@/features/designer/center/graph/flowGraphSource'
import { fakeClock } from '@testkit/time/fakeClock'

const P = 'test2'
const F = 'test2.default.0117'
const A = 'gn_a'
const B = 'gn_b'
// Long enough for every delayed draft save and read the session starts when the Flow opens.
const DRAIN_MS = 20_000
const ISSUES = [{ code: 'cycle', structure: null, nodeIds: [A, B], edgeIds: ['ge_ab', 'ge_ba'], message: '' }]

const card = (id: string, label: string, x: number): FlowGraphNode => ({
  id, kind: 'task', title: label, x, y: 0, movable: true, structureEditable: true,
  definition: { nodeType: 'document', docType: 'T', paletteItemId: 'task', label, assignee: null },
} as FlowGraphNode)

/** A Flow whose saved draft (v3) holds a visible two-card cycle: the server refuses its confirmation (rule 4). */
function cycleServer(confirmError: Record<string, unknown> = { code: 'graph_validation_failed', issues: ISSUES }) {
  const calls: string[] = []
  const graph = (): FlowGraph => ({
    flowId: F, ownership: 'unassigned', viewMode: 'draft',
    draft: { version: 3, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
    nodes: [card(A, 'Task A', 0), card(B, 'Task B', 300)],
    edges: [
      { id: 'ge_ab', source: A, target: B, edgeClass: 'execution', editable: true },
      { id: 'ge_ba', source: B, target: A, edgeClass: 'execution', editable: true },
    ],
  } as FlowGraph)
  const source: FlowGraphSource = {
    isSample: false,
    loadGraph: vi.fn(async () => graph()),
    saveLayout: vi.fn(async () => ({ ignoredNodeIds: [] })),
    saveDraft: vi.fn(async () => { calls.push('save'); return { version: 4, keyMap: {} } }),
    validateDraft: vi.fn(async () => ({ confirmable: false, issues: ISSUES })),
    confirmDraft: vi.fn(async (_p: string, _f: string, version: number) => {
      calls.push(`confirm ${version}`)
      throw Object.assign(new Error('refused'), confirmError)
    }),
    loadRun: vi.fn(async () => null),
    startRun: vi.fn(async (_p: string, _f: string, mode?: FlowRunCommand): Promise<FlowRunInfo> => {
      calls.push(`run ${mode}`)
      return { runId: 'run_1', status: 'running', openNodeKeys: [A] }
    }),
    stopRun: vi.fn(async (_p: string, runId: string): Promise<FlowRunInfo> => ({ runId, status: 'stopping', openNodeKeys: [] })),
    resumeRun: vi.fn(async (_p: string, runId: string): Promise<FlowRunInfo> => ({ runId, status: 'running', openNodeKeys: [] })),
  }
  return { source, calls }
}

describe('a run whose draft confirmation is refused for its issues says why', () => {
  async function open(source: FlowGraphSource): Promise<DesignerCenterSession> {
    const clock = fakeClock()
    const session = createDesignerCenterSession({ source, draftSaveDelayMs: 50, layoutSaveDelayMs: 50 })
    onTestFinished(() => session.dispose())
    session.setProject(P)
    session.openFlow({ projectId: P, flowId: F, flowName: 'cycle' })
    await clock.advance(DRAIN_MS)
    return session
  }

  it.each([['next', 'step'], ['all', 'full']] as const)('[%s] is refused as graph_validation_failed: no run command, issues kept', async (mode, command) => {
    const { source, calls } = cycleServer()
    const session = await open(source)
    calls.length = 0
    expect(await session.runFlow(F, mode)).toBe(false)
    expect(calls).toEqual(['confirm 3'])
    expect(calls).not.toContain(`run ${command}`)
    expect(session.state.runs[F]?.error).toMatchObject({ kind: 'run', code: 'graph_validation_failed' })
    expect(session.state.edits[F]?.check).toEqual({ confirmable: false, issues: ISSUES })   // the cards still show them
  })

  it('[validate] tells no run refusal: its issues show on the cards as before', async () => {
    const { source } = cycleServer()
    const session = await open(source)
    await session.validateDraft(F)
    expect(session.state.edits[F]?.check).toEqual({ confirmable: false, issues: ISSUES })
    expect(session.state.runs[F]?.error ?? null).toBeNull()
  })

  it('another refused confirmation (no issues) stays as it was: no run command and no new refusal', async () => {
    const { source, calls } = cycleServer({ code: 'server_error' })
    const session = await open(source)
    calls.length = 0
    expect(await session.runFlow(F, 'all')).toBe(false)
    expect(calls).toEqual(['confirm 3'])
    expect(session.state.runs[F]?.error ?? null).toBeNull()
    expect(session.state.edits[F]?.notice).toEqual({ kind: 'error', code: 'server_error' })
  })
})
