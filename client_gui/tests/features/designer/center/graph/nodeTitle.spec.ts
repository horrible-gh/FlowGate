import { describe, expect, it } from 'vitest'
import { TITLE_FLOW, card, graphOf, ts } from '@testkit/seed/features/designer/center/graph/nodeTitleGraphs'
import { toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import { NO_RUN_MARKS } from '@/features/designer/center/run/flowRunLock'
import type { FlowGraphNode, FlowGraphTitleState } from '@/features/designer/center/graph/flowGraph'
import type { FlowRunNodeInfo } from '@/features/designer/center/graph/flowGraphSource'
import {
  NODE_TITLE_MAX_CHARS,
  acceptsTitleState,
  applyTitleState,
  checkNodeTitle,
  nodeRunsNow,
  nodeTitleEdit,
  nodeTitleLength,
  normalizeNodeTitle,
  takeTitleStates,
} from '@/features/designer/center/graph/nodeTitle'

describe('the title text rules of the server', () => {
  it('normalizes like the server: NFC, control characters and separators to one space, no zero width space or BOM, trimmed', () => {
    expect(normalizeNodeTitle('  로그인   개선 요구 정리 ')).toBe('로그인 개선 요구 정리')
    expect(normalizeNodeTitle('a\tb\nc\u00a0d\u2028e\u2029f\u3000g')).toBe('a b c d e f g')
    expect(normalizeNodeTitle('\u200bA\ufeffB\u200b')).toBe('AB')
    // Decomposed Hangul jamo become one syllable each.
    expect(normalizeNodeTitle('\u1112\u1161\u11ab')).toBe('한')
  })

  it('counts NFC code points: 30 Korean syllables pass, 31 do not, only spaces is empty, and a raw text over 200 is refused as it is', () => {
    const thirty = '가'.repeat(30)
    expect(checkNodeTitle(thirty)).toEqual({ value: thirty, length: 30, refusal: null })
    expect(checkNodeTitle(`${thirty}나`).refusal).toBe('title_too_long')
    expect(checkNodeTitle('   \t ').refusal).toBe('title_empty')
    expect(checkNodeTitle('\u200b\u200b').refusal).toBe('title_empty')
    expect(checkNodeTitle(` ${'가'.repeat(29)} `)).toMatchObject({ length: 29, refusal: null })
    expect(checkNodeTitle(`${'a'.repeat(10)}${' '.repeat(191)}`)).toMatchObject({ length: 201, refusal: 'title_too_long' })
    expect(checkNodeTitle(`${'a'.repeat(10)}${' '.repeat(190)}`)).toMatchObject({ length: 10, refusal: null })
    expect(nodeTitleLength('\u1112\u1161\u11ab'.repeat(30))).toBe(NODE_TITLE_MAX_CHARS)
  })
})

describe('the version order of title states', () => {
  it('takes a bundle only above the shown version', () => {
    expect(acceptsTitleState(undefined, ts(null, 0))).toBe(true)
    expect(acceptsTitleState(ts('A', 2), ts('B', 3))).toBe(true)
    expect(acceptsTitleState(ts('B', 3), ts('A', 2))).toBe(false)
    expect(acceptsTitleState(ts('B', 3), ts('B', 3))).toBe(false)
  })

  it('keeps the shown title for a read older than it and shows a newer or the same read as read', () => {
    const known = new Map([['n_a', ts('B 제목', 3)], ['n_b', ts('예전', 1)]])
    const read = graphOf([
      card('n_a', { title: 'A 제목', titleState: ts('A 제목', 2) }),
      card('n_b', { title: '새 제목', titleState: ts('새 제목', 2, 'ai') }),
      card('n_c'),
      card('doc:free', { titleState: null, title: '자유 문서' }),
    ])
    const shown = takeTitleStates(read, known)
    expect(shown.nodes.map((n) => [n.id, n.title, n.titleState?.version ?? null])).toEqual([
      ['n_a', 'B 제목', 3],
      ['n_b', '새 제목', 2],
      ['n_c', '요구사항', 0],
      ['doc:free', '자유 문서', null],
    ])
    expect([...known.entries()].map(([k, v]) => [k, v.version])).toEqual([['n_a', 3], ['n_b', 2], ['n_c', 0]])
    // Nothing kept: the same graph.
    expect(takeTitleStates(read, new Map())).toBe(read)
  })

  it('puts a save answer onto its node only when newer, with title, source and version together', () => {
    const known = new Map<string, FlowGraphTitleState>([['n_a', ts(null, 0)]])
    const graph = graphOf([card('n_a'), card('n_b')])
    const next = applyTitleState(graph, 'n_a', ts('로그인 개선', 1), known)!
    expect(next.nodes[0]).toMatchObject({ title: '로그인 개선', titleState: ts('로그인 개선', 1) })
    expect(next.nodes[1]).toBe(graph.nodes[1])
    expect(applyTitleState(next, 'n_a', ts('늦은 응답', 1), known)).toBeNull()
    // A node that is not shown: nothing to draw, the known version still moves on.
    expect(applyTitleState(next, 'n_gone', ts('X', 5), known)).toBeNull()
    expect(known.get('n_gone')?.version).toBe(5)
  })
})

describe('which card titles open', () => {
  const open = { editable: true, lock: null }
  const closed = { editable: false, lock: null }
  const running = { editable: false, lock: 'running' }

  it('opens the title of document, custom and gate graph cards that have a title state, and never of a card without one', () => {
    const graph = graphOf([])
    expect(nodeTitleEdit(graph, card('n_a'))).toEqual(open)
    expect(nodeTitleEdit(graph, card('n_c', {}, 'custom'))).toEqual(open)
    expect(nodeTitleEdit(graph, card('n_g', {}, 'gate'))).toEqual(open)
    expect(nodeTitleEdit(graph, card('doc:free', { titleState: null, definition: null }))).toEqual(closed)
    // An older server sends none.
    const { titleState: _none, ...older } = card('n_old')
    expect(nodeTitleEdit(graph, older)).toEqual(closed)
  })

  it('never opens on an old-version or conflict Flow and on a past revision view, and opens on the latest revision and an unassigned draft', () => {
    expect(nodeTitleEdit(graphOf([], { ownership: 'v01' }), card('n_a'))).toEqual(closed)
    expect(nodeTitleEdit(graphOf([], { ownership: 'conflict' }), card('n_a'))).toEqual(closed)
    expect(nodeTitleEdit(graphOf([], { viewMode: 'revision', latestRevisionNo: 3, viewRevisionNo: 2, draft: null }), card('n_a'))).toEqual(closed)
    expect(nodeTitleEdit(graphOf([], { viewMode: 'revision', latestRevisionNo: 3, viewRevisionNo: 3, draft: null }), card('n_a'))).toEqual(open)
    expect(nodeTitleEdit(graphOf([], { ownership: 'unassigned', latestRevisionNo: null }), card('n_a'))).toEqual(open)
  })

  type Facts = Partial<NonNullable<FlowGraphNode['nodeRun']>>
  const nodeRun = (facts: Facts) => ({ openedAt: null, finishedAt: null, resultDocId: 'R-1', status: null, ...facts })
  const runCard = (facts: Facts) => card('n_a', { nodeRun: nodeRun(facts) })

  it('locks by the node_running of the server, which a title save is refused by, and never by the approval state', () => {
    const graph = graphOf([])
    expect(nodeTitleEdit(graph, runCard({ status: 'open', awaitingApproval: false, nodeRunning: true }))).toEqual(running)
    // In review while the AI review of the card works.
    expect(nodeTitleEdit(graph, runCard({ status: 'review', awaitingApproval: false, nodeRunning: true }))).toEqual(running)
    // In review waiting for the approval of a person.
    expect(nodeTitleEdit(graph, runCard({ status: 'review', awaitingApproval: true, nodeRunning: false }))).toEqual(open)
    // In review with no AI review, waiting only for its result integration: it awaits no approval and still is not
    // running, the server takes its title, so the screen opens it.
    expect(nodeTitleEdit(graph, runCard({ status: 'review', awaitingApproval: false, integrationStatus: 'pending', nodeRunning: false }))).toEqual(open)
    expect(nodeTitleEdit(graph, runCard({ status: 'review', awaitingApproval: false, integrationStatus: 'conflict', nodeRunning: false }))).toEqual(open)
    expect(nodeTitleEdit(graph, runCard({ status: 'done', awaitingApproval: false, nodeRunning: false }))).toEqual(open)
    expect(nodeTitleEdit(graph, runCard({ status: 'pending', awaitingApproval: false, nodeRunning: false }))).toEqual(open)
    // An older server without node_running: only an open node is locked on screen (the server still judges the save).
    expect(nodeTitleEdit(graph, runCard({ status: 'open' }))).toEqual(running)
    expect(nodeTitleEdit(graph, runCard({ status: 'review', awaitingApproval: false }))).toEqual(open)
    expect(nodeRunsNow(null)).toBe(false)
  })

  it('decides by the node run of the run read as one bundle, and by the node run of the Canvas only when the run read has none', () => {
    const graph = graphOf([])
    // A draft view: its nodes carry no node run; the run read says the card waits for its approval, so it opens.
    expect(nodeTitleEdit(graph, card('n_a'), { status: 'review', nodeRunning: false })).toEqual(open)
    // The Canvas said awaiting approval; the run read says the AI review started: locked, nothing taken from the Canvas.
    const awaiting = runCard({ status: 'review', awaitingApproval: true, nodeRunning: false })
    expect(nodeTitleEdit(graph, awaiting, { status: 'review', nodeRunning: true })).toEqual(running)
    // And the other way round: the Canvas said running, the run read says it is done.
    expect(nodeTitleEdit(graph, runCard({ status: 'open', nodeRunning: true }), { status: 'done', nodeRunning: false })).toEqual(open)
    // No node run in the run read: the node run of the Canvas as a whole.
    expect(nodeTitleEdit(graph, awaiting, undefined)).toEqual(open)
    expect(nodeTitleEdit(graph, runCard({ status: 'review', nodeRunning: true }), null)).toEqual(running)
  })

  it('carries no title edit state in the Canvas mapping, so that a card only shows its title', () => {
    const graph = graphOf([card('n_a'), card('n_b', { nodeRun: { status: 'open', openedAt: null, finishedAt: null, resultDocId: null, nodeRunning: true } }), card('doc:free', { titleState: null })])
    const marks = { ...NO_RUN_MARKS, nodeRuns: new Map([['n_a', { nodeKey: 'n_a', status: 'review', nodeRunning: false } as FlowRunNodeInfo]]) }
    for (const n of toVueFlowNodes(graph, null, new Map(), { marks })) {
      expect(n.data, n.id).not.toHaveProperty('titleEditable')
      expect(n.data, n.id).not.toHaveProperty('titleLock')
    }
    expect(graph.flowId).toBe(TITLE_FLOW)
  })
})
