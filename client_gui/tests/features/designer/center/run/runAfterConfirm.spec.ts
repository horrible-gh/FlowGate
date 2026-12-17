// One Run all / Next step click confirms the drawn draft AND starts the run.
//
// Reported on an earlier change: the draft was confirmed, but the run started only on a second click. The confirmation
// re-reads the Canvas, and every Canvas read re-reads the archive state (unknown = read only until it answers). The run
// control then asked `canProceed` once, got false for "not answered yet" and dropped the click with no word. "Not answered
// yet" is not "may not run": the click waits for the answer and goes on. It stops only on a real no (archived, a run
// started elsewhere, the tab closed). F181-3: a known answer stays while it is read again, so the click goes at once and
// the server refuses a run of a Flow archived meanwhile.
import { describe, expect, it, onTestFinished, vi } from 'vitest'
import { reactive } from 'vue'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphSource, FlowRunCommand, FlowRunInfo } from '@/features/designer/center/graph/flowGraphSource'
import { fixtureFlowGraphSource } from '@/features/designer/center/graph/fixtureFlowGraphSource'
import { createFlowRunControl, type FlowRunState } from '@/features/designer/center/run/flowRunControl'
import { fakeClock, scheduleOnFakeClock, type FakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const P = 'flowgate'
const F = 'flowgate.v02test.0026'
const BUG = 'gn_bug'
const GATE = 'gn_gate'
const ARCHIVE_MS = 100
// Long enough for every delayed save and archive answer the session starts in these tests to finish.
const DRAIN_MS = 20_000

const card = (id: string, kind: string, nodeType: string, docType: string | null, paletteItemId: string | null, label: string, x: number): FlowGraphNode => ({
  id, kind, title: label, x, y: 0, movable: true, structureEditable: true,
  definition: { nodeType, docType, paletteItemId, label, assignee: null },
})

/** The reported shape: bug -> check, a drawn draft (version 3), no revision, no run yet. */
const reportedFlow = (): FlowGraph => ({
  flowId: F,
  ownership: 'unassigned',
  viewMode: 'draft',
  draft: { version: 3, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
  nodes: [card(BUG, 'bug', 'document', 'B', null, '버그', 0), card(GATE, 'approval', 'gate', null, 'confirm', '확인', 300)],
  edges: [{ id: 'ge_1', source: BUG, target: GATE, edgeClass: 'execution', editable: true }],
  run: null,
} as FlowGraph)

function server() {
  const calls: string[] = []
  let revision: number | null = null
  let current: FlowRunInfo | null = null
  const source: FlowGraphSource = {
    isSample: false,
    loadGraph: vi.fn(async () => { calls.push('canvas'); return reportedFlow() }),
    saveLayout: vi.fn(async () => ({ ignoredNodeIds: [] })),
    saveDraft: vi.fn(async (_p: string, _f: string, version: number) => ({ version: version + 1, keyMap: {} })),
    validateDraft: vi.fn(async () => ({ confirmable: true, issues: [] })),
    confirmDraft: vi.fn(async (_p: string, _f: string, version: number) => { calls.push(`confirm ${version}`); revision = 1; return revision }),
    loadRun: vi.fn(async () => current),
    startRun: vi.fn(async (_p: string, _f: string, mode?: FlowRunCommand): Promise<FlowRunInfo> => {
      calls.push(`run ${mode}`)
      if (revision === null) throw Object.assign(new Error('no revision'), { code: 'revision_not_found', status: 404 })
      current = { runId: 'run_1', status: 'running', openNodeKeys: [GATE] }
      return current
    }),
    stopRun: vi.fn(async (_p: string, runId: string): Promise<FlowRunInfo> => ({ runId, status: 'stopping', openNodeKeys: [] })),
    resumeRun: vi.fn(async (_p: string, runId: string): Promise<FlowRunInfo> => ({ runId, status: 'running', openNodeKeys: [] })),
  }
  return { source, calls }
}

/** The production archive read: answers over the network, so never within the click's own microtasks. */
function archiveRead(server: { archived: boolean; silent?: boolean } = { archived: false }) {
  return vi.fn((_flowId: string) => new Promise<{ archived: boolean }>((resolve) => {
    const archived = server.archived
    if (!server.silent) scheduleOnFakeClock(() => resolve({ archived }), ARCHIVE_MS)
  }))
}

async function open(source: FlowGraphSource, readArchive: ReturnType<typeof archiveRead>) {
  const clock: FakeClock = fakeClock()
  const session = createDesignerCenterSession({ source, readArchive, draftSaveDelayMs: 50, layoutSaveDelayMs: 50 })
  onTestFinished(() => session.dispose())
  session.setProject(P)
  session.openFlow({ projectId: P, flowId: F, flowName: '버그 확인' })
  await clock.advance(DRAIN_MS)
  await settle(2)
  return { session, clock }
}

describe('one run click confirms the draft and starts the run', () => {
  it.each([['all', 'full'], ['next', 'step']] as const)(
    '[%s] the Canvas and archive re-read of the confirmation does not drop the click: startRun goes once',
    async (mode, command) => {
      const { source, calls } = server()
      const readArchive = archiveRead()
      const { session, clock } = await open(source, readArchive)
      expect(session.isFlowReadOnly(F)).toBe(false)
      expect(session.state.runs[F]?.readState).toBe('read')
      calls.length = 0
      const archiveReadsBefore = readArchive.mock.calls.length

      const going = session.runFlow(F, mode)
      await clock.advance(DRAIN_MS)

      expect(await going).toBe(true)
      expect(calls.filter((c) => c !== 'canvas')).toEqual(['confirm 3', `run ${command}`])
      expect(source.startRun).toHaveBeenCalledTimes(1)
      // The confirmation's re-read did ask the archive again (that is what used to drop the click).
      expect(readArchive.mock.calls.length).toBeGreaterThan(archiveReadsBefore)
      expect(session.state.runs[F]).toMatchObject({ run: { runId: 'run_1', status: 'running' }, error: null, action: null })
    },
  )

  it('a Flow archived meanwhile is refused by the server, and the re-read then locks the tab', async () => {
    const { source, calls } = server()
    const archive = { archived: false }
    const { session, clock } = await open(source, archiveRead(archive))
    calls.length = 0
    // Archived elsewhere meanwhile: the re-read keeps the last answer until it answers; the server refuses the run.
    archive.archived = true
    vi.mocked(source.startRun!).mockImplementation(async (_p: string, _f: string, mode?: FlowRunCommand) => {
      calls.push(`run ${mode}`)
      throw Object.assign(new Error('archived'), { code: 'flow_archived', status: 409 })
    })

    const going = session.runFlow(F, 'all')
    await clock.advance(DRAIN_MS)

    expect(await going).toBe(false)
    expect(calls.filter((c) => c !== 'canvas')).toEqual(['confirm 3', 'run full'])
    expect(session.isFlowReadOnly(F)).toBe(true)
  })

  it('an archive re-read that never answers keeps the last answer: the click goes on', async () => {
    const { source, calls } = server()
    const archive: { archived: boolean; silent?: boolean } = { archived: false }
    const { session, clock } = await open(source, archiveRead(archive))
    calls.length = 0
    archive.silent = true

    const going = session.runFlow(F, 'all')
    await clock.advance(DRAIN_MS)

    expect(await going).toBe(true)
    expect(calls.filter((c) => c !== 'canvas')).toEqual(['confirm 3', 'run full'])
    expect(source.startRun).toHaveBeenCalledTimes(1)
    expect(session.isFlowReadOnly(F)).toBe(false)
  })
})

describe('run control: an unconfirmed run status after the confirmation is read, not taken as a no', () => {
  function control(run: FlowRunInfo | null) {
    const runs = reactive<Record<string, FlowRunState>>({})
    const loadRun = vi.fn(async () => run)
    const startRun = vi.fn(async (): Promise<FlowRunInfo> => ({ runId: 'run_9', status: 'running', openNodeKeys: [] }))
    const source = { ...fixtureFlowGraphSource, loadRun, startRun, stopRun: startRun, resumeRun: startRun } as FlowGraphSource
    const ctl = createFlowRunControl({
      source, projectId: () => P, isOpen: () => true, prepare: () => true, refresh: vi.fn(),
      // The session's gate: a run command goes only on a confirmed run status of an unlocked run.
      canProceed: (flowId) => runs[flowId]?.readState === 'read' && !(runs[flowId]?.run && runs[flowId]!.run!.status !== 'idle'),
    }, runs)
    // A run read was going when the button was clicked (every Canvas read starts one); the action drops its answer.
    runs[F] = { run: null, readState: 'reading', action: null, approving: null, holding: null, error: null }
    return { ctl, runs, loadRun, startRun }
  }

  it('reads the run itself and starts it in the same click', async () => {
    const { ctl, runs, loadRun, startRun } = control(null)
    expect(await ctl.run(F, 'all')).toBe(true)
    expect(loadRun).toHaveBeenCalled()
    expect(startRun).toHaveBeenCalledTimes(1)
    expect(runs[F]).toMatchObject({ run: { runId: 'run_9' }, readState: 'read', error: null })
  })

  it('a run that reads as started elsewhere is a real no: nothing is sent', async () => {
    const { ctl, startRun } = control({ runId: 'run_other', status: 'running', openNodeKeys: [] })
    expect(await ctl.run(F, 'all')).toBe(false)
    expect(startRun).not.toHaveBeenCalled()
  })
})
