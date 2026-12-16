import { beforeEach, describe, expect, it } from 'vitest'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowGraphSource } from '@/features/designer/center/graph/flowGraphSource'
import { readPaletteDragData, paletteNodeSpec } from '@/features/palette/paletteCatalog'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import { draftGraph } from '@testkit/seed/features/designer/center/canvasGraphs'
import { measuredCanvas, mountCanvasScreen } from '@testkit/seed/features/designer/center/canvasScreen'

let saved: FlowDraftContent[]
let confirms: number[]
let refuseConfirm: boolean

const readDrop = (transfer: DataTransfer) => {
  const definition = readPaletteDragData(transfer)
  return definition ? paletteNodeSpec(definition) : null
}

const ISSUE = { code: 'rule_undecided', structure: 'join', nodeIds: ['gn_b'], edgeIds: [], message: '합류 규칙 미정' }

/** The Graph source of a draft: a validation with one issue, and a confirmation that a test may refuse. */
function draftSource(): Partial<FlowGraphSource> {
  return {
    saveDraft: async (_p, _f, version, content) => {
      saved.push(content)
      return { version: version + 1, keyMap: {} }
    },
    validateDraft: async () => ({ confirmable: false, issues: [ISSUE] }),
    confirmDraft: async (...args) => {
      confirms.push(args[2])
      if (refuseConfirm) throw Object.assign(new Error('refused'), { code: 'graph_validation_failed', issues: [ISSUE] })
      return 1
    },
    loadRevision: async () => ({ revisionNo: 1, content: { nodes: [], edges: [] } }),
  }
}

/** The run view of a Graph Flow as the server sends it: its Graph nodes are not editable. */
const runView = (): FlowGraph => ({
  ...draftGraph(),
  ownership: 'graph',
  nodes: draftGraph().nodes.map((node) => (node.definition ? { ...node, state: 'done', structureEditable: false } : node)),
  draft: null,
  viewMode: 'revision',
  latestRevisionNo: 1,
  viewRevisionNo: 1,
})

beforeEach(() => {
  measuredCanvas()
  saved = []
  confirms = []
  refuseConfirm = false
})

describe('FlowCanvas draft modes and running a draft', () => {
  it('shows no draft name or draft buttons on the Canvas and marks draft nodes connectable', async () => {
    const { wrapper } = await mountCanvasScreen({ graph: draftGraph(), source: draftSource(), session: { readDrop } })
    // Nothing is laid over the Canvas: the canvas area holds the Canvas and nothing else.
    expect(wrapper.find('[data-test="designer-draft-toolbar"]').exists()).toBe(false)
    expect([...wrapper.get('.designer-center-canvas-area').element.children].map((el) => el.getAttribute('data-test'))).toEqual(['designer-canvas'])
    for (const gone of ['label', 'undo', 'validate', 'confirm', 'start', 'show-draft', 'show-revision']) {
      expect(wrapper.find(`[data-test="designer-draft-${gone}"]`).exists(), gone).toBe(false)
    }
    expect(wrapper.text()).not.toMatch(/초안|확정|개정/)
    expect(wrapper.get('[data-test="designer-canvas"]').attributes('data-editable')).toBe('true')
    const cards = wrapper.findAll('[data-test="designer-canvas-node"]')
    expect(cards.map((c) => [c.attributes('data-node-id'), c.attributes('data-connectable')])).toEqual([
      ['doc:r', 'false'], ['gn_a', 'true'], ['gn_b', 'true'],
    ])
  })

  it('running confirms the edited draft first and lets the run start', async () => {
    const { center } = await mountCanvasScreen({ graph: draftGraph(), source: draftSource(), session: { readDrop } })
    const ready = center.prepareRun('f1')
    expect(ready).toBeInstanceOf(Promise)
    await expect(ready).resolves.toBe(true)
    expect(confirms).toEqual([2])
  })

  it('a refused confirmation stops the run and marks its issues on the Canvas, nothing more', async () => {
    const { wrapper, center } = await mountCanvasScreen({ graph: draftGraph(), source: draftSource(), session: { readDrop } })
    refuseConfirm = true
    await expect(center.prepareRun('f1')).resolves.toBe(false)
    await settle(4)
    expect(wrapper.find('[data-test="designer-draft-check"]').exists()).toBe(false)
    const issueCard = wrapper.findAll('[data-test="designer-canvas-node"]').find((c) => c.attributes('data-node-id') === 'gn_b')!
    expect([issueCard.attributes('data-issue'), issueCard.attributes('title')]).toEqual(['true', '합류 규칙 미정'])
    expect(wrapper.text()).not.toMatch(/고친 뒤 실행하세요|문제 1건/)
  })

  it('lets the run start at once when there is nothing to confirm', async () => {
    const first = await mountCanvasScreen({
      graph: { ...draftGraph(), ownership: 'v01', draft: null, viewMode: null },
      source: draftSource(),
      session: { readDrop },
    })
    expect(first.center.prepareRun('f1')).toBe(true)
    expect(first.center.activeCanValidate.value).toBe(false)
    first.wrapper.unmount()
    const second = await mountCanvasScreen({
      graph: { ...draftGraph(), nodes: [], draft: { version: 0, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null } },
      source: draftSource(),
      session: { readDrop },
    })
    expect(second.center.prepareRun('f1')).toBe(true)
    expect(second.center.activeCanValidate.value).toBe(false)
    expect(confirms).toEqual([])
  })

  it('a Graph Flow showing its run has no edit button and is edited right on the Canvas', async () => {
    const { wrapper, center } = await mountCanvasScreen({ graph: runView(), source: draftSource(), session: { readDrop } })
    expect(wrapper.find('[data-test="designer-draft-edit"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-draft-finish"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-draft-toolbar"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="designer-canvas"]').attributes('data-editable')).toBe('true')
    // The Graph nodes take connections now.
    const card = wrapper.findAll('[data-test="designer-canvas-node"]').find((c) => c.attributes('data-node-id') === 'gn_a')!
    expect(card.attributes('data-connectable')).toBe('true')
    expect(center.connectNodes('f1', 'gn_a', 'gn_b')).toBe(true)
    await waitUntil(() => expect(saved).toHaveLength(1))
    await settle(4)
    // The first edit saves the whole revision (its keys kept) plus the edit as a new draft.
    expect(saved[0].nodes.map((n) => [n.key, n.isNew])).toEqual([['gn_a', false], ['gn_b', false]])
    expect(saved[0].edges.map((e) => [e.source, e.target])).toEqual([['gn_a', 'gn_b']])
    expect(wrapper.findAll('button').map((b) => b.text())).not.toContain('편집 마치기')
    // Running confirms it on top of the revision shown (no separate step).
    await expect(center.prepareRun('f1')).resolves.toBe(true)
    expect(confirms).toEqual([1])
  })

  it('a Graph Flow with a stored draft opens on the draft without a button', async () => {
    const views: Array<string | undefined> = []
    const { wrapper } = await mountCanvasScreen({
      graph: (view) => {
        views.push(view)
        return view === 'draft'
          ? { ...draftGraph(), ownership: 'graph', latestRevisionNo: 1, viewRevisionNo: null }
          : { ...runView(), draft: { version: 2, editable: false, confirmable: true, blockedReason: null, baseRevisionNo: 1 } }
      },
      source: draftSource(),
      session: { readDrop },
    })
    expect(views).toEqual([undefined, 'draft'])
    expect(wrapper.get('[data-test="designer-canvas"]').attributes('data-editable')).toBe('true')
    expect(wrapper.find('[data-test="designer-draft-toolbar"]').exists()).toBe(false)
    expect(wrapper.findAll('button').map((b) => b.text())).not.toContain('편집')
  })

  it('a v0.1 Flow offers no draft bar and no drop', async () => {
    const { wrapper } = await mountCanvasScreen({
      graph: { ...draftGraph(), ownership: 'v01', draft: null, viewMode: null },
      source: draftSource(),
      session: { readDrop },
    })
    expect(wrapper.find('[data-test="designer-draft-toolbar"]').exists()).toBe(false)
    expect(wrapper.get('[data-test="designer-canvas"]').attributes('data-editable')).toBe('false')
    const over = new Event('dragover', { cancelable: true })
    Object.defineProperty(over, 'dataTransfer', { value: { dropEffect: 'none' } })
    wrapper.get('[data-test="designer-canvas"]').element.dispatchEvent(over)
    expect(over.defaultPrevented).toBe(false)
  })
})
