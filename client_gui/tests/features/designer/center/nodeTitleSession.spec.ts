import { describe, expect, it } from 'vitest'
import { deferred, type Deferred } from '@testkit/time/deferred'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { argsOf } from '@testkit/seed/features/designer/center/centerSessionFake'
import { TITLE_FLOW as F, card, graphOf, ts } from '@testkit/seed/features/designer/center/graph/nodeTitleGraphs'
import { recordCalls } from '@testkit/seed/features/git/gitSourceFake'
import { createDesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph, FlowGraphTitleState } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'
import { toInspectorTarget } from '@/features/designer/inspector/inspectorTarget'

const DELAY = 10

function setup(first: FlowGraph) {
  let current = first
  const answers: Array<Deferred<FlowGraphTitleState>> = []
  const recorded = recordCalls<FlowGraphSource>({
    isSample: false,
    loadGraph: async () => current,
    saveDraft: async (_p: string, _f: string, version: number, _content: FlowDraftContent) => ({ version: version + 1, keyMap: {} }),
    validateDraft: async () => ({ confirmable: true, issues: [] }),
    confirmDraft: async () => 2,
    saveNodeTitle: (_p: string, _flowId: string, _nodeKey: string, _title: string) => {
      const pending = deferred<FlowGraphTitleState>()
      answers.push(pending)
      return pending.promise
    },
  })
  const center = createDesignerCenterSession({ source: recorded.source, draftSaveDelayMs: DELAY, layoutSaveDelayMs: DELAY })
  center.setProject('p')
  center.openFlow({ projectId: 'p', flowId: F, flowName: 'F' })
  const shown = () => {
    const load = center.state.graphs[F]
    if (load?.status !== 'ready') throw new Error('not ready')
    return load.graph as FlowGraph
  }
  const nodeOf = (id: string) => shown().nodes.find((n) => n.id === id)!
  /** The next read of the Flow answers with `graph`. */
  const readNext = (graph: FlowGraph) => { current = graph }
  const saves = () => argsOf(recorded.calls, 'saveNodeTitle').map(([, flowId, nodeKey, title]) => ({ flowId, nodeKey, title }))
  return { center, calls: recorded.calls, answers, shown, nodeOf, readNext, saves }
}

const TWO = () => graphOf([
  card('n_2e7f', { x: 0 }),
  card('n_c0f2', { x: 300 }, 'custom'),
], { edges: [{ id: 'ge_1', source: 'n_2e7f', target: 'n_c0f2', edgeClass: 'execution', editable: true }] })

describe('the Center session saves a card title on its own', () => {
  it('puts the answer onto the shared graph at once with no draft save, no undo entry and the draft version as it was', async () => {
    const { center, calls, answers, saves, nodeOf, shown } = setup(TWO())
    await settle(4)
    expect(center.canEditNodeTitles).toBe(true)
    const before = { ...center.state.edits[F] }
    const pending = center.saveNodeTitle(F, 'n_c0f2', '  외부 승인 대기 현황 ')
    await settle()
    expect(saves()).toEqual([{ flowId: F, nodeKey: 'n_c0f2', title: '  외부 승인 대기 현황 ' }])
    // No optimistic title: nothing changes before the answer.
    expect(nodeOf('n_c0f2').title).toBe('외부 승인')
    answers[0].resolve(ts('외부 승인 대기 현황', 1))
    expect(await pending).toEqual({ ok: true, titleState: ts('외부 승인 대기 현황', 1) })
    expect(nodeOf('n_c0f2')).toMatchObject({ title: '외부 승인 대기 현황', titleState: ts('외부 승인 대기 현황', 1) })
    // The name of the custom card (label), the draft version and the history did not move.
    expect(nodeOf('n_c0f2').definition?.label).toBe('외부 승인')
    expect(shown().draft?.version).toBe(4)
    expect(center.state.edits[F]).toEqual(before)
    expect(center.state.edits[F].canUndo).toBe(false)
    expect(argsOf(calls, 'saveDraft')).toEqual([])
    // No read is held back or added by the save.
    expect(argsOf(calls, 'loadGraph')).toHaveLength(1)
  })

  it('shows the save of another tab, read again, in the Inspector selection too', async () => {
    const { center, readNext, nodeOf } = setup(TWO())
    await settle(4)
    center.selectNode(F, 'n_2e7f')
    readNext(graphOf([card('n_2e7f', { title: 'B 제목', titleState: ts('B 제목', 3) }), card('n_c0f2', {}, 'custom')]))
    center.refreshFlow(F)
    await settle(4)
    expect(nodeOf('n_2e7f').title).toBe('B 제목')
    expect(toInspectorTarget(center.activeSelection.value)?.title).toBe('B 제목')
  })

  it('never lets a late answer take back the newer title a read showed, nor an old read a newer answer', async () => {
    const { center, readNext, answers, nodeOf } = setup(TWO())
    await settle(4)
    // Tab 1 saves A (committed as version 2, answer late); the B of tab 2 (version 3) arrives through a read.
    const late = center.saveNodeTitle(F, 'n_2e7f', 'A 제목')
    readNext(graphOf([card('n_2e7f', { title: 'B 제목', titleState: ts('B 제목', 3) }), card('n_c0f2', {}, 'custom')]))
    center.refreshFlow(F)
    await settle(4)
    expect(nodeOf('n_2e7f').title).toBe('B 제목')
    answers[0].resolve(ts('A 제목', 2))
    expect(await late).toMatchObject({ ok: true })
    expect(nodeOf('n_2e7f')).toMatchObject({ title: 'B 제목', titleState: ts('B 제목', 3) })

    // The other way round: the answer of this tab (version 5) first, then a read taken at version 4.
    const mine = center.saveNodeTitle(F, 'n_2e7f', 'C 제목')
    await settle()
    answers[1].resolve(ts('C 제목', 5))
    await mine
    readNext(graphOf([card('n_2e7f', { title: 'D 제목', titleState: ts('D 제목', 4) }), card('n_c0f2', {}, 'custom')]))
    center.refreshFlow(F)
    await settle(4)
    expect(nodeOf('n_2e7f')).toMatchObject({ title: 'C 제목', titleState: ts('C 제목', 5) })
    // The same version read again is the same title.
    readNext(graphOf([card('n_2e7f', { title: 'C 제목', titleState: ts('C 제목', 5) }), card('n_c0f2', {}, 'custom')]))
    center.refreshFlow(F)
    await settle(4)
    expect(nodeOf('n_2e7f').title).toBe('C 제목')
  })

  it('names the code of the server on a refusal and changes nothing', async () => {
    const { center, answers, nodeOf } = setup(TWO())
    await settle(4)
    const pending = center.saveNodeTitle(F, 'n_2e7f', '수동 정리')
    await settle()
    answers[0].reject(Object.assign(new Error('실행 중인 카드의 제목은 바꿀 수 없습니다.'), { code: 'node_title_locked', status: 409 }))
    expect(await pending).toEqual({ ok: false, code: 'node_title_locked', message: '실행 중인 카드의 제목은 바꿀 수 없습니다.' })
    expect(nodeOf('n_2e7f')).toMatchObject({ title: '요구사항', titleState: ts(null, 0) })
  })

  it('keeps the title through structure edits and their undo and redo, and never carries it in the draft content', async () => {
    const clock = fakeClock()
    const { center, calls, answers, nodeOf, shown } = setup(TWO())
    await settle(4)
    const pending = center.saveNodeTitle(F, 'n_2e7f', '로그인 개선')
    await settle()
    answers[0].resolve(ts('로그인 개선', 1))
    await pending
    expect(center.removeEdge(F, 'ge_1')).toBe(true)
    expect(nodeOf('n_2e7f')).toMatchObject({ title: '로그인 개선', titleState: ts('로그인 개선', 1) })
    expect(center.undoEdit(F)).toBe(true)
    expect(shown().edges.map((e) => e.id)).toEqual(['ge_1'])
    expect(nodeOf('n_2e7f')).toMatchObject({ title: '로그인 개선', titleState: ts('로그인 개선', 1) })
    expect(center.redoEdit(F)).toBe(true)
    expect(nodeOf('n_2e7f').title).toBe('로그인 개선')
    // The undo history held the structure edit only: one more undo has nothing of the title to take back.
    expect(center.undoEdit(F)).toBe(true)
    expect(center.undoEdit(F)).toBe(false)
    expect(nodeOf('n_2e7f').title).toBe('로그인 개선')
    await clock.advance(DELAY * 4)
    await settle(4)
    for (const [, , , content] of argsOf(calls, 'saveDraft') as Array<[string, string, number, FlowDraftContent]>) {
      for (const node of content.nodes) {
        expect(Object.keys(node).sort()).toEqual(['assignee', 'docType', 'isNew', 'key', 'label', 'nodeType', 'paletteItemId'])
        expect(node.label).not.toBe('로그인 개선')
      }
    }
  })

  it('shows the stored title after a reread of the save, and drops a late answer once the tab is closed', async () => {
    const { center, readNext, answers, nodeOf } = setup(TWO())
    await settle(4)
    const pending = center.saveNodeTitle(F, 'n_2e7f', '로그인 개선')
    await settle()
    answers[0].resolve(ts('로그인 개선', 1))
    await pending
    readNext(graphOf([card('n_2e7f', { title: '로그인 개선', titleState: ts('로그인 개선', 1) }), card('n_c0f2', {}, 'custom')]))
    center.retryGraph(F)
    await settle(4)
    expect(nodeOf('n_2e7f').title).toBe('로그인 개선')

    const late = center.saveNodeTitle(F, 'n_2e7f', '늦은 저장')
    await settle()
    center.closeFlow(F)
    answers[1].resolve(ts('늦은 저장', 2))
    expect(await late).toMatchObject({ ok: true })
    expect(center.state.graphs[F]).toBeUndefined()
    // A closed Flow saves nothing more.
    expect(await center.saveNodeTitle(F, 'n_2e7f', 'x')).toEqual({ ok: false, code: null, message: '' })
  })

  it('opens no title for a source without titles', () => {
    const center = createDesignerCenterSession()
    expect(center.canEditNodeTitles).toBe(false)
  })

  it('says by the Canvas rule whether the title of the selected card opens now', async () => {
    const running = card('n_c0f2', { x: 300, nodeRun: { status: 'open', openedAt: null, finishedAt: null, resultDocId: null, nodeRunning: true } }, 'custom')
    const { center } = setup(graphOf([card('n_2e7f'), running]))
    await settle(4)
    center.selectNode(F, 'n_2e7f')
    expect(center.activeSelection.value?.titleEdit).toEqual({ editable: true, lock: null })
    center.selectNode(F, 'n_c0f2')
    expect(center.activeSelection.value?.titleEdit).toEqual({ editable: false, lock: 'running' })
    expect(toInspectorTarget(center.activeSelection.value)).toMatchObject({ canEditTitle: false, titleLock: 'running' })
  })
})
