// Work cards the project's chat or a pull made, and join cards: their marks, the button that opens their reflection, their
// panel line, the reflection window, the rewind item of their menu, and what a copy of one is.
import { afterEach, beforeEach, describe, expect, it, onTestFinished } from 'vitest'
import FlowNodeCard from '@/features/designer/center/canvas/FlowNodeCard.vue'
import cardStyles from '@/features/designer/center/canvas/flowNodeCard.css?inline'
import { toVueFlowNodes } from '@/features/designer/center/canvas/vueFlowMapping'
import { setGitTabActivity } from '@/features/designer/center/gitTabActivity'
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import type { FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'
import { flowCardMenu, type FlowCardMenuInput } from '@/features/designer/center/run/flowCardMenu'
import { inspectorRegistry } from '@/features/designer/inspector/inspectorRegistry'
import { toInspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { openCardReflection } from '@/features/designer/inspector/openDocument'
import { toFlowRun } from '@/features/project/flowRunApi'
import { closeAllReflectionWindows, ReflectionWindows } from '@/features/reflectionWindow'
import { commonStubs } from '@testkit/mount/commonStubs'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { card, draftGraph, graphOf, mountHarness } from '@testkit/seed/features/designer/contextMenu/attach/attachHarness'
import { item, rightClick } from '@testkit/seed/features/designer/contextMenu/menuDom'
import { mountOnRegistry, sectionKeys } from '@testkit/seed/features/designer/inspector/frameFixtures'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { settle } from '@testkit/time/settle'

const LIST = 'GET /api/v1/flows/:flow/nodes/:node/reflections'
const SUMMARY = `${LIST}/summary`

const run = (status: string, more: Record<string, unknown> = {}) => ({ status, openedAt: null, finishedAt: null, resultDocId: null, ...more })
const made = (id: string, no: number, paletteItemId: string, more: Partial<FlowGraphNode> = {}): FlowGraphNode => ({
  id, kind: 'task', title: `Card ${no}`, docType: 'T', x: no * 200, y: 0,
  definition: { nodeType: 'document', docType: 'T', paletteItemId, label: `Card ${no}`, assignee: null },
  cardRef: { cardNo: no, local: `#${no}`, short: `F1-${no}`, moduleRef: `m.F1-${no}`, full: `p.m.F1-${no}` },
  cardDocuments: [{ slot: 'report', docType: 'TR', author: 'run', docId: `p.m.f1.000${no}-TR`, title: `Report ${no}`, status: 'open', docReviewStatus: 'approved' }],
  nodeRun: run('done'), ...more,
} as FlowGraphNode)
const join = (status: string | null): FlowGraphNode => made('gn_join', 4, 'join', {
  kind: 'join', docType: null, cardDocuments: [], nodeRun: status ? run(status, { integrationStatus: 'integrated' }) as FlowGraphNode['nodeRun'] : null,
  definition: { nodeType: 'join', docType: null, paletteItemId: 'join', label: 'Join', assignee: null },
})
const graphWith = (joinStatus: string | null = 'done'): FlowGraph => ({
  flowId: 'f1', ownership: 'graph', viewMode: 'draft', edges: [],
  nodes: [made('gn_chat', 1, 'chat_work'), made('gn_pull', 2, 'base_pull'), made('gn_task', 3, 'task'), join(joinStatus)],
})

async function drawn(id: string, graph = graphWith(), locale?: 'ko' | 'en' | 'ja') {
  const data = toVueFlowNodes(graph, null).find((node) => node.id === id)!.data
  return (await mountApp(FlowNodeCard, { props: { id, data }, stubs: commonStubs, locale })).wrapper
}

const summaryBody = (more: Record<string, unknown>) => ({
  in_source: true, commit_count: 3, work_count: 0, merge_count: 0, conflict_count: 0, revert_count: 0, file_count: 0,
  counts: { M: 0, A: 0, D: 0 }, unrecorded_count: 0, store_available: true, rewinds: [], ...more,
})

afterEach(() => closeAllReflectionWindows())

describe('the Canvas card', () => {
  it.each([
    ['gn_chat', 'chat', { ko: '채팅', en: 'Chat', ja: 'チャット' }],
    ['gn_pull', 'pull', { ko: '받아오기', en: 'Pull', ja: '取り込み' }],
  ] as const)('marks %s right before its done check and names the mark on hover', async (id, source, names) => {
    for (const locale of ['ko', 'en', 'ja'] as const) {
      const mark = (await drawn(id, graphWith(), locale)).get('[data-test="designer-canvas-node-source"]')
      expect([mark.attributes('data-source'), mark.attributes('title'), mark.text()]).toEqual([source, names[locale], ''])
      expect(mark.element.nextElementSibling?.getAttribute('data-test')).toBe('designer-canvas-node-card-state')
    }
  })

  it.each(['gn_chat', 'gn_pull', 'gn_join'])('has one footer button on %s, which asks for its reflection', async (id) => {
    const w = await drawn(id)
    const buttons = w.findAll('.flow-node-footer button')
    expect(buttons.map((button) => [button.attributes('title'), button.classes('is-empty'), button.text()])).toEqual([['반영결과 보기', false, '']])
    await buttons[0].trigger('click')
    expect(w.emitted('open-document')).toEqual([[{ nodeId: id, docId: '', reflection: true }]])
  })

  it('draws the button of a join that has not run as an empty document button', async () => {
    for (const status of [null, 'pending']) {
      const button = (await drawn('gn_join', graphWith(status))).get('[data-test="designer-canvas-node-reflection"]')
      expect([button.classes('is-empty'), button.attributes('disabled')]).toEqual([true, undefined])
    }
  })

  it('keeps the dashed frame of that button in the default theme, and of no other empty button', async () => {
    const sheet = document.createElement('style')
    sheet.textContent = cardStyles
    document.head.append(sheet)
    document.documentElement.setAttribute('data-flowgate-theme', '')
    onTestFinished(() => {
      sheet.remove()
      document.documentElement.removeAttribute('data-flowgate-theme')
    })
    const graph = graphWith('pending')
    const unwritten = made('gn_empty', 5, 'task', { cardDocuments: [{ slot: 'report', docType: 'TR', author: 'run', docId: 'p.m.f1.0005-TR', title: 'Report 5', status: 'open', docReviewStatus: null, hasBody: false }] as unknown as FlowGraphNode['cardDocuments'] })
    const frameOf = async (id: string, test: string) => {
      const { wrapper } = await mountApp(FlowNodeCard, { props: { id, data: toVueFlowNodes({ ...graph, nodes: [...graph.nodes, unwritten] }, null).find((node) => node.id === id)!.data }, stubs: commonStubs })
      const button = wrapper.get(`[data-test="${test}"]`)
      expect(button.classes('is-empty')).toBe(true)
      return getComputedStyle(button.element).getPropertyValue('border-top-style')
    }
    expect(await frameOf('gn_join', 'designer-canvas-node-reflection')).toBe('dashed')
    expect(await frameOf('gn_empty', 'designer-canvas-node-document')).toBe('solid')
  })

  it('leaves an ordinary work card with its documents alone', async () => {
    const w = await drawn('gn_task')
    expect(w.find('[data-test="designer-canvas-node-source"]').exists()).toBe(false)
    expect(w.findAll('.flow-node-footer button').map((button) => button.attributes('data-test'))).toEqual(['designer-canvas-node-document'])
  })
})

describe('the panel and the reflection window', () => {
  beforeEach(() => {
    installInspectorFeatureMessages()
    answerReadsNotFound()
  })

  async function panel(id: string, body: Record<string, unknown>) {
    apiFake.on(SUMMARY, apiFake.ok(summaryBody(body)))
    const graph = graphWith()
    const w = await mountOnRegistry({ selection: { projectId: 'p', graph, node: graph.nodes.find((node) => node.id === id)! } }, inspectorRegistry)
    await settle(3)
    return w
  }
  const lines = (w: Awaited<ReturnType<typeof panel>>) => w.findAll('[data-test="designer-inspector-body"] [data-test="inspector-slot-name"]').map((name) => name.text())
  const words = (w: Awaited<ReturnType<typeof panel>>) => w.get('[data-test="inspector-reflection-line"] [data-test="inspector-slot-summary"]').text()

  it('shows the reflection line alone on a chat card, with its two buttons side by side', async () => {
    const w = await panel('gn_chat', { work_count: 2, merge_count: 1, file_count: 4, counts: { M: 3, A: 1, D: 0 } })
    expect(lines(w)).toEqual(['반영결과'])
    expect(words(w)).toMatch(/^작업 2 · 4파일\s*M3\s*A1$/)
    expect(w.findAll('[data-test="inspector-reflection-line"] .inspector-slot-buttons button').map((button) => button.attributes('data-test')))
      .toEqual(['inspector-reflection-download', 'inspector-reflection-open'])
  })

  it('says a rewound pull card is not in the source and shows no change numbers', async () => {
    const w = await panel('gn_pull', { in_source: false, file_count: 0, rewinds: [{ operation_id: 'op', removed_at: '2026-12-26T20:00:00', commits: [] }] })
    expect(lines(w)).toEqual(['반영결과'])
    expect(words(w)).toBe('되돌렸음 · 지금 소스에 없음')
  })

  it('shows the reflection line of a join below its merge line', async () => {
    const w = await panel('gn_join', { merge_count: 2, conflict_count: 1, file_count: 6, counts: { M: 6, A: 0, D: 0 } })
    expect(sectionKeys(w)).toEqual(['merge', 'joinReflection'])
    expect(lines(w)).toEqual(['병합', '반영결과'])
    expect(words(w)).toMatch(/^머지 2 · 충돌 해결 1 · 6파일\s*M6$/)
  })

  it('names a join by its number and each of its merges by the line it brought in', async () => {
    const commit = (sha: string, kind: string, line: number, source: string) =>
      ({ commit_sha: sha.repeat(40), commit_kind: kind, subject: 'raw subject', recorded: true, files: [], line_no: line, source_node_key: source })
    apiFake.on(LIST, apiFake.ok({
      summary: summaryBody({ merge_count: 1, conflict_count: 1, file_count: 6, counts: { M: 6, A: 0, D: 0 } }),
      commits: [commit('a', 'conflict_resolution', 3, 'gn_gone'), commit('b', 'merge', 2, 'gn_task'), { ...commit('c', 'revert', 0, ''), subject: 'Revert "x"' }],
    }))
    const graph = graphWith()
    const { wrapper } = await mountApp(ReflectionWindows, { stubs: { teleport: true } })
    openCardReflection(toInspectorTarget({ projectId: 'p', graph, node: graph.nodes[3]! })!)
    await settle(3)
    expect(wrapper.get('.reflection-heading-card').text()).toBe('합류 #4')
    expect(wrapper.get('[data-test="reflection-summary"]').text()).toMatch(/^머지 1 · 충돌 해결 1 · 6파일\s*M6$/)
    expect(wrapper.findAll('[data-test="reflection-commit"]').map((row) => [row.get('[data-test="reflection-kind"]').text(), row.get('[data-test="reflection-subject"]').text()]))
      .toEqual([['충돌 해결 커밋', '라인 3'], ['머지 커밋', '라인 2 · 작업 #3'], ['되돌리기 커밋', 'Revert "x"']])
  })

  // A join and a pull are rewound by moving the branch: no revert commit is in the list, only the time on what was taken out.
  const REWOUND_AT = '2026-12-26T20:00:00'
  const merge = (sha: string, more: Record<string, unknown> = {}) =>
    ({ commit_sha: sha.repeat(40), commit_kind: 'merge', subject: `merge ${sha}`, recorded: true, files: [], in_source: true, undoes: false, removed_at: null, ...more })
  const rewoundMerge = (sha: string, more: Record<string, unknown> = {}) => merge(sha, { in_source: false, removed_at: REWOUND_AT, removed_operation_id: 'op', ...more })
  const rewindOf = (...shas: string[]) =>
    [{ operation_id: 'op', removed_at: REWOUND_AT, commits: shas.map((sha) => ({ commit_sha: sha.repeat(40), commit_kind: 'merge', subject: `merge ${sha}` })) }]

  async function openWindow(id: string, answer: Record<string, unknown>, locale: 'ko' | 'en' | 'ja') {
    apiFake.on(LIST, apiFake.ok(answer))
    const graph = graphWith()
    const { wrapper } = await mountApp(ReflectionWindows, { stubs: { teleport: true }, locale })
    openCardReflection(toInspectorTarget({ projectId: 'p', graph, node: graph.nodes.find((node) => node.id === id)! })!)
    await settle(3)
    return {
      summary: wrapper.get('[data-test="reflection-summary"]').text(),
      rows: wrapper.findAll('[data-test="reflection-commit"]').map((row) => {
        const mark = row.find('[data-test="reflection-rewound"]')
        return [row.get('[data-test="reflection-subject"]').text(), row.attributes('data-rewound'), mark.exists() ? mark.text() : null]
      }),
    }
  }

  it.each([
    ['ko', '되돌렸음 · 12-26 20:00', '머지 2 · 0파일', '되돌렸음 · 지금 소스에 없음'],
    ['en', 'Rewound · 12-26 20:00', 'Merge 2 · 0 file(s)', 'Rewound · not in the source now'],
    ['ja', '取り消し済み · 12-26 20:00', 'マージ 2 · 0ファイル', '取り消し済み · 現在のソースにありません'],
  ] as const)('keeps what a rewind with no commit of its own took out in the list, and says when (%s)', async (locale, mark, joined, gone) => {
    const again = await openWindow('gn_join', {
      summary: summaryBody({ commit_count: 4, merge_count: 2, rewinds: rewindOf('b', 'a') }),
      commits: [merge('d'), merge('c'), rewoundMerge('b'), rewoundMerge('a')],
    }, locale)
    expect(again).toEqual({ summary: joined, rows: [['merge d', 'false', null], ['merge c', 'false', null], ['merge b', 'true', mark], ['merge a', 'true', mark]] })
    closeAllReflectionWindows()
    const pulled = await openWindow('gn_pull', {
      summary: summaryBody({ in_source: false, commit_count: 1, rewinds: rewindOf('e') }), commits: [rewoundMerge('e', { recorded: false })],
    }, locale)
    expect(pulled).toEqual({ summary: gone, rows: [['merge e', 'true', mark]] })
  })
})

describe('the card menu and a copy', () => {
  const base: FlowCardMenuInput = { nodeStatus: 'done', hold: false, stored: true, lock: null, run: { status: 'idle' }, known: true, ownership: 'graph', busy: false, canHold: true, canTimeMachine: true }
  const rewind = (change: Partial<FlowCardMenuInput> = {}) => flowCardMenu({ ...base, ...change }).find((entry) => entry.key === 'time_machine')

  it('turns the rewind off once the result is merged or pushed, whatever else would only delay it', () => {
    expect(rewind()).toMatchObject({ disabled: false, reason: null })
    expect(rewind({ alreadyPublished: true })).toMatchObject({ disabled: true, reason: 'already_published' })
    expect(rewind({ alreadyPublished: true, run: { status: 'running' }, busy: true })?.reason).toBe('already_published')
    expect(rewind({ alreadyPublished: true, known: false })?.reason).toBe('run_unknown')
    const read = toFlowRun({ run_id: 'r1', status: 'idle', node_runs: [{ node_key: 'a', status: 'done', already_published: true }, { node_key: 'b', status: 'done' }] })
    expect(read?.nodeRuns?.map((node) => node.alreadyPublished)).toEqual([true, undefined])
  })

  /** The three marked cards on a real Center, done; only the pull is merged into the target branch. */
  async function mountMarked() {
    answerReadsNotFound()
    const drawnGraph = draftGraph('f1')
    const nodes = graphWith().nodes.map((node) => ({ ...node, movable: true, structureEditable: true }))
    const server = { published: ['gn_pull'], reads: 0 }
    const source: Partial<FlowGraphSource> = {
      loadGraph: async () => ({ ...drawnGraph, ownership: 'graph', nodes, edges: [] }),
      loadRun: async () => {
        server.reads += 1
        return { runId: 'r1', status: 'idle', openNodeKeys: [], nodeRuns: nodes.map((node) => ({ nodeKey: node.id, status: 'done', alreadyPublished: server.published.includes(node.id) })) }
      },
    }
    return { ...(await mountHarness({ server: true, source })), server }
  }

  it('offers the rewind on a chat and a join card, and says under it why a merged pull has none', async () => {
    const { w } = await mountMarked()
    const label = '여기부터 되돌리기 (Graph Time Machine)'
    for (const [id, disabled, texts] of [['gn_chat', 'false', [label]], ['gn_join', 'false', [label]], ['gn_pull', 'true', [label, '이미 병합·푸시됨']]] as const) {
      rightClick(card(w, id))
      await settle(2)
      const entry = item('node.run.timeMachine')
      expect([entry.getAttribute('aria-disabled'), ...Array.from(entry.querySelectorAll('.designer-context-label, .designer-context-hint')).map((cell) => cell.textContent)]).toEqual([disabled, ...texts])
    }
  })

  it.each(['merge', 'push'] as const)('turns the rewind off without a reload once the %s of the open Flow ends', async (step) => {
    const { w, server } = await mountMarked()
    const rewindOf = async (id: string) => {
      rightClick(card(w, id))
      await settle(2)
      return item('node.run.timeMachine').getAttribute('aria-disabled')
    }
    expect(await rewindOf('gn_chat')).toBe('false')
    const reads = server.reads
    setGitTabActivity('f1', { state: 'running', step, code: null })
    await settle(2)
    expect(server.reads).toBe(reads)

    server.published = ['gn_chat', 'gn_pull', 'gn_task', 'gn_join']
    setGitTabActivity('f1', { state: 'done', step, code: null })
    await settle(3)

    expect(server.reads).toBe(reads + 1)
    expect(await rewindOf('gn_chat')).toBe('true')
  })

  it('pastes a copied chat or pull card as an ordinary work card', async () => {
    const { center } = await mountMarked()
    expect(center.copyNodes('f1', ['gn_chat', 'gn_pull', 'gn_task'])).toBe(true)
    expect(center.pasteNodes('f1')).toBe(true)
    const pasted = graphOf(center).nodes.filter((node) => node.id.startsWith('tmp_'))
    expect(pasted.map((node) => node.definition?.paletteItemId)).toEqual(['task', 'task', 'task'])
    expect(toVueFlowNodes(graphOf(center), null).filter((node) => node.id.startsWith('tmp_')).map((node) => node.data!.source)).toEqual([undefined, undefined, undefined])
  })
})
