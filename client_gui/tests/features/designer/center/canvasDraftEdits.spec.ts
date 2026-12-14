import { useVueFlow } from '@testkit/seed/features/designer/vueFlowAccess'
import { beforeEach, describe, expect, it } from 'vitest'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'
import { DEFAULT_PALETTE_ITEMS, paletteItemDefinition, paletteNodeSpec, readPaletteDragData, writePaletteDragData } from '@/features/palette/paletteCatalog'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { dragTransfer } from '@testkit/seed/features/palette/dragTransfer'
import { draftGraph } from '@testkit/seed/features/designer/center/canvasGraphs'
import { measuredCanvas, mountCanvasScreen } from '@testkit/seed/features/designer/center/canvasScreen'

type SaveResult = { version: number; keyMap: Record<string, string> }

let saved: FlowDraftContent[]
let saveDraft: (version: number, content: FlowDraftContent) => Promise<SaveResult>

const readDrop = (transfer: DataTransfer) => {
  const definition = readPaletteDragData(transfer)
  return definition ? paletteNodeSpec(definition) : null
}

/** The Graph source of a draft: saves go through `saveDraft`, which each test may swap. */
function draftSource(): Partial<FlowGraphSource> {
  return {
    saveDraft: (_p, _f, version, content) => saveDraft(version, content),
    validateDraft: async () => ({
      confirmable: false,
      issues: [{ code: 'rule_undecided', structure: 'join', nodeIds: ['gn_b'], edgeIds: [], message: '합류 규칙 미정' }],
    }),
    confirmDraft: async () => 1,
    loadRevision: async () => ({ revisionNo: 1, content: { nodes: [], edges: [] } }),
  }
}

beforeEach(() => {
  measuredCanvas()
  saved = []
  saveDraft = async (version, content) => {
    saved.push(content)
    return { version: version + 1, keyMap: {} }
  }
})

describe('FlowCanvas editing a Graph draft', () => {
  async function refuseStorage(locale: 'ko' | 'en' | 'ja') {
    const screen = await mountCanvasScreen({ graph: draftGraph(), source: draftSource(), session: { readDrop }, locale })
    saveDraft = async () => { throw { code: 'document_storage_unwritable' } }
    expect(screen.center.connectNodes('f1', 'gn_a', 'gn_b')).toBe(true)
    await waitUntil(() => expect(screen.center.state.edits.f1.errorCode).toBe('document_storage_unwritable'))
    return screen
  }

  it.each(['ko', 'en', 'ja'] as const)('a storage refusal shows no notice over the Canvas and keeps the unsaved connection in %s', async (locale) => {
    const { wrapper, center } = await refuseStorage(locale)
    await settle(4)
    expect(wrapper.find('[data-test="designer-storage-error"]').exists()).toBe(false)
    expect([...wrapper.get('.designer-center-canvas-area').element.children].map((el) => el.getAttribute('data-test'))).toEqual(['designer-canvas'])
    const load = center.state.graphs.f1
    expect(load?.status === 'ready' && load.graph.edges.map((e) => [e.source, e.target])).toEqual([['gn_a', 'gn_b']])
  })

  it.each(['ko', 'en', 'ja'] as const)('a storage refusal keeps the unsaved connection and draft version in %s', async (locale) => {
    const { center } = await refuseStorage(locale)
    const load = center.state.graphs.f1
    expect(load?.status === 'ready' && load.graph.draft?.version).toBe(2)
    expect(load?.status === 'ready' && load.graph.edges).toHaveLength(1)
  })

  it('a Palette card dropped on the Canvas becomes a draft node and is saved', async () => {
    const { wrapper } = await mountCanvasScreen({ graph: draftGraph(), source: draftSource(), session: { readDrop } })
    const transfer = dragTransfer()
    const item = DEFAULT_PALETTE_ITEMS.find((i) => i.id === 'task')!
    writePaletteDragData(transfer as unknown as DataTransfer, paletteItemDefinition(item, '구현'))
    const canvas = wrapper.get('[data-test="designer-canvas"]')
    const over = new Event('dragover', { cancelable: true }) as DragEvent
    Object.defineProperty(over, 'dataTransfer', { value: transfer })
    canvas.element.dispatchEvent(over)
    expect(over.defaultPrevented).toBe(true)
    const drop = new Event('drop', { cancelable: true }) as DragEvent
    Object.defineProperties(drop, { dataTransfer: { value: transfer }, clientX: { value: 300 }, clientY: { value: 200 } })
    canvas.element.dispatchEvent(drop)
    await waitUntil(() => expect(saved).toHaveLength(1))
    expect(saved[0].nodes.map((n) => [n.docType, n.label, n.isNew])).toEqual([['R', '요구', false], ['D', '설계', false], ['T', '구현', true]])
  })

  it('a selected Palette card places through the existing draft drop path, and Escape cancels', async () => {
    const { wrapper, center } = await mountCanvasScreen({ graph: draftGraph(), source: draftSource(), session: { readDrop } })
    await wrapper.setProps({ placing: true })
    const pane = wrapper.get('.vue-flow__pane')
    await pane.trigger('click', { clientX: 300, clientY: 200 })
    const placed = wrapper.emitted('canvas-place')?.at(-1)
    expect(placed?.[0]).toBe('f1')
    expect(placed?.[1]).toBeTypeOf('number')
    expect(placed?.[2]).toBeTypeOf('number')

    const item = DEFAULT_PALETTE_ITEMS.find((i) => i.id === 'task')!
    const transfer = dragTransfer()
    writePaletteDragData(transfer as unknown as DataTransfer, paletteItemDefinition(item, '구현'))
    expect(center.dropOnCanvas('f1', transfer, placed![1] as number, placed![2] as number)).toBe(true)
    await waitUntil(() => expect(saved).toHaveLength(1))
    expect(saved[0].nodes.at(-1)).toMatchObject({ docType: 'T', label: '구현', isNew: true })

    await wrapper.get('[data-test="designer-canvas"]').trigger('keydown', { key: 'Escape' })
    expect(wrapper.emitted('cancel-placement')).toHaveLength(1)
  })

  it('shows nothing while an edit is saved, with nothing over the Canvas', async () => {
    const { wrapper, center } = await mountCanvasScreen({ graph: draftGraph(), source: draftSource(), session: { readDrop } })
    let release: () => void = () => {}
    saveDraft = (version) => new Promise((resolve) => {
      release = () => resolve({ version: version + 1, keyMap: {} })
    })
    expect(center.connectNodes('f1', 'gn_a', 'gn_b')).toBe(true)
    expect(center.state.edits.f1.status).toBe('pending')
    await waitUntil(() => expect(center.state.edits.f1.status).toBe('saving'))
    const area = wrapper.get('.designer-center-canvas-area')
    expect([...area.element.children].map((el) => el.getAttribute('data-test'))).toEqual(['designer-canvas'])
    expect(area.text()).not.toMatch(/저장|Saving|保存/)
    release()
    await waitUntil(() => expect(center.state.edits.f1.status).toBe('idle'))
    expect([...area.element.children].map((el) => el.getAttribute('data-test'))).toEqual(['designer-canvas'])
  })

  it('a version conflict rebases the unsaved edge on the latest draft and retries it without covering the Canvas', async () => {
    const clock = fakeClock()
    const loads: number[] = []
    const { wrapper, center } = await mountCanvasScreen({
      graph: () => {
        loads.push(1)
        return draftGraph()
      },
      source: draftSource(),
      session: { readDrop },
    })
    const stored = saveDraft
    let attempts = 0
    saveDraft = async (version, content) => {
      attempts += 1
      if (attempts === 1) throw Object.assign(new Error('refused'), { code: 'draft_version_conflict' })
      return stored(version, content)
    }
    const before = loads.length
    expect(center.connectNodes('f1', 'gn_a', 'gn_b')).toBe(true)
    await clock.advance(1)
    await waitUntil(() => expect(loads.length).toBe(before + 1))
    expect(attempts).toBe(1)
    const load = center.state.graphs.f1
    expect(load?.status === 'ready' && load.graph.edges.map((e) => [e.source, e.target])).toEqual([['gn_a', 'gn_b']])
    await clock.advance(1000)
    await waitUntil(() => expect(center.state.edits.f1.status).toBe('idle'))
    expect(attempts).toBe(2)
    expect(saved).toHaveLength(1)
    expect(saved[0].edges.map((e) => [e.source, e.target])).toEqual([['gn_a', 'gn_b']])
    expect([...wrapper.get('.designer-center-canvas-area').element.children].map((el) => el.getAttribute('data-test'))).toEqual(['designer-canvas'])
    expect(wrapper.text()).not.toMatch(/저장|다시 불러오기/)
  })

  it('connect, Delete and Ctrl+Z go through the draft commands', async () => {
    const { wrapper, center } = await mountCanvasScreen({ graph: draftGraph(), source: draftSource(), session: { readDrop } })
    const flow = useVueFlow('designer-canvas:f1')
    flow.emits.connect({ source: 'gn_a', target: 'gn_b', sourceHandle: null, targetHandle: null })
    flow.emits.connect({ source: 'doc:r', target: 'gn_b', sourceHandle: null, targetHandle: null }) // refused: not a draft node
    await settle(4)
    const load = center.state.graphs.f1
    expect(load?.status === 'ready' && load.graph.edges.map((e) => [e.source, e.target])).toEqual([['gn_a', 'gn_b']])
    center.selectNode('f1', 'gn_b')
    await settle(4)
    const canvas = wrapper.get('[data-test="designer-canvas"]')
    await canvas.trigger('keydown', { key: 'Delete' })
    expect(center.state.graphs.f1?.status === 'ready' && (center.state.graphs.f1 as { graph: FlowGraph }).graph.nodes.map((n) => n.id)).toEqual(['doc:r', 'gn_a'])
    await canvas.trigger('keydown', { key: 'z', ctrlKey: true })
    expect((center.state.graphs.f1 as { graph: FlowGraph }).graph.nodes.map((n) => n.id).sort()).toEqual(['doc:r', 'gn_a', 'gn_b'])
  })

  it('validation issues only mark their node, which names the problem on hover', async () => {
    const { wrapper, center } = await mountCanvasScreen({ graph: draftGraph(), source: draftSource(), session: { readDrop } })
    expect(center.activeCanValidate.value).toBe(true)
    await center.validateDraft('f1')
    await settle(4)
    // No result box over the Canvas.
    expect(wrapper.find('[data-test="designer-draft-check"]').exists()).toBe(false)
    expect([...wrapper.get('.designer-center-canvas-area').element.children].map((el) => el.getAttribute('data-test'))).toEqual(['designer-canvas'])
    const cards = wrapper.findAll('[data-test="designer-canvas-node"]')
    const issueCard = cards.find((c) => c.attributes('data-node-id') === 'gn_b')!
    expect(issueCard.attributes('data-issue')).toBe('true')
    expect(issueCard.attributes('title')).toBe('합류 규칙 미정')
    expect(cards.find((c) => c.attributes('data-node-id') === 'gn_a')!.attributes('title')).toBeUndefined()
    // The next edit clears the mark.
    expect(center.connectNodes('f1', 'gn_a', 'gn_b')).toBe(true)
    await settle(4)
    expect(wrapper.findAll('[data-test="designer-canvas-node"]').find((c) => c.attributes('data-node-id') === 'gn_b')!.attributes('data-issue')).toBe('false')
  })
})
