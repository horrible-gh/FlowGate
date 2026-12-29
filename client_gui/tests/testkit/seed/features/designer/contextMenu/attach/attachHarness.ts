// Mounts the Designer context menu connector over a real Center session with an editable draft Graph (fake source),
// the real Center, the real Palette and the real menu view; gives readers for the cards, lines and tabs.
import { serveIdleCanvasCompanions } from '@testkit/seed/features/designer/center/canvasCompanionReads'
import { defineComponent, h, onBeforeUnmount, ref, type PropType, type Ref } from 'vue'
import type { VueWrapper } from '@vue/test-utils'
import DesignerCenter from '@/features/designer/center/DesignerCenter.vue'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import type { FlowGraph } from '@/features/designer/center/graph/flowGraph'
import type { FlowDraftContent, FlowGraphSource, FlowRunInfo } from '@/features/designer/center/graph/flowGraphSource'
import DesignerContextMenu from '@/features/designer/contextMenu/DesignerContextMenu.vue'
import { useDesignerContextMenu } from '@/features/designer/contextMenu/attach/designerMenuConnector'
import { useCardKindSwitch } from '@/features/designer/inspector/features/kindSwitch/useChatKindChoice'
import PalettePanel from '@/features/designer/palette/PalettePanel.vue'
import { paletteNodeSpec, readPaletteDragData, type PaletteItemDefinition } from '@/features/palette/paletteCatalog'
import { DESIGNER_ARRANGE_GROUPS, isMenuCommandEnabled, type DesignerArrangeCommand } from '@/features/designer/top/designerTop'
import type { ArrangeKind } from '@/features/designer/center/arrange/arrangeNodes'
import { apiFake } from '@testkit/network/apiFake'
import { mountApp } from '@testkit/mount/mountApp'
import { prepareCanvasEnvironment } from '@testkit/seed/features/designer/contextMenu/attach/shellMount'
import { settle } from '@testkit/time/settle'

const definition = (label: string) => ({ nodeType: 'document', docType: 'T', paletteItemId: 'task', label, assignee: null })

/** gn_a (done) → gn_b (reached) is progressed; gn_b → gn_c is not. gn_lock cannot be removed. */
export function draftGraph(flowId: string): FlowGraph {
  return {
    flowId,
    ownership: 'unassigned',
    nodes: [
      // gn_a has a card number but no document; gn_b both; gn_c / gn_lock neither.
      { id: 'gn_a', kind: 'task', title: 'A', x: 0, y: 0, movable: true, structureEditable: true, definition: definition('A'), state: 'done',
        cardRef: { cardNo: 1, local: '#1', short: 'F1-1', moduleRef: 'm.F1-1', full: 'p.m.F1-1' } },
      { id: 'gn_b', kind: 'task', title: 'B', x: 300, y: 0, movable: true, structureEditable: true, definition: definition('B'), state: 'in_progress',
        document: { docId: 'p.m.f1.0002-T', typeCode: 'T', seq: 2, title: 'B', docReviewStatus: null, status: 'draft', supersedes: [] },
        cardRef: { cardNo: 2, local: '#2', short: 'F1-2', moduleRef: 'm.F1-2', full: 'p.m.F1-2' } },
      { id: 'gn_c', kind: 'task', title: 'C', x: 600, y: 0, movable: true, structureEditable: true, definition: definition('C') },
      { id: 'gn_lock', kind: 'task', title: 'L', x: 0, y: 220, movable: true, structureEditable: false, definition: definition('L') },
    ],
    edges: [
      { id: 'ge_ab', source: 'gn_a', target: 'gn_b', edgeClass: 'execution', editable: true },
      { id: 'ge_bc', source: 'gn_b', target: 'gn_c', edgeClass: 'execution', editable: true },
    ],
    draft: { version: 1, editable: true, confirmable: true, blockedReason: null, baseRevisionNo: null },
    viewMode: 'draft',
  } as unknown as FlowGraph
}

/** What a fake source records and the one thing a test may flip: whether the draft can be edited. */
export interface SourceState {
  editable: boolean
  holds: Array<[string, boolean]>
  drafts: FlowDraftContent[]
  runs: string[]
}

export function makeSource(editable = true, hold = false, server = false) {
  const state: SourceState = { editable, holds: [], drafts: [], runs: [] }
  const source: FlowGraphSource = {
    isSample: false,
    loadGraph: async (_p: string, flowId: string) => {
      const graph = server ? ({ ...draftGraph(flowId), ownership: 'graph' } as FlowGraph) : draftGraph(flowId)
      return state.editable ? graph : ({ ...graph, draft: { ...graph.draft!, editable: false } } as FlowGraph)
    },
    saveLayout: async () => ({ ignoredNodeIds: [] }),
    saveDraft: async (_p, _f, version, content) => {
      state.drafts.push(content)
      return { version: version + 1, keyMap: {} }
    },
  }
  // A source that keeps card Holds gives stored cards their run menu (Hold set / unset).
  if (hold || server) {
    source.writeCardHold = async (_p: string, _f: string, nodeKey: string, on: boolean) => {
      state.holds.push([nodeKey, on])
      return on
    }
  }
  // A server source with the run controls and the Graph Time Machine: an idle run, gn_a done.
  if (server) {
    const idle: FlowRunInfo = { runId: 'r1', status: 'idle', openNodeKeys: [], nodeRuns: [{ nodeKey: 'gn_a', status: 'done' }] }
    source.loadRun = async () => idle
    source.startRun = async () => {
      state.runs.push('start')
      return idle
    }
    source.stopRun = async () => {
      state.runs.push('stop')
      return idle
    }
    source.resumeRun = async () => {
      state.runs.push('resume')
      return idle
    }
    source.timeMachine = async () => {
      state.runs.push('timeMachine')
      throw new Error('not expected')
    }
  }
  return { source, state }
}

export interface Calls {
  selectAll: string[]
  groupCreate: number
  flowCreate: Array<[string, string]>
  palette: PaletteItemDefinition[]
  /** Alignment · layout / alignment reaching the Edit menu path (flowId, command). */
  arrange: Array<[string, string]>
  /** The card id copy reaching the Shell's copy (the id). */
  copied: string[]
}

export const noCalls = (): Calls => ({ selectAll: [], groupCreate: 0, flowCreate: [], palette: [], arrange: [], copied: [] })

let harnessMenu: ReturnType<typeof useDesignerContextMenu> | null = null
/** The connector the mounted Harness made (the areas' entry points and the menu's `request`). */
export const connector = () => harnessMenu!

const Harness = defineComponent({
  props: {
    center: { type: Object as PropType<DesignerCenterSession>, required: true },
    calls: { type: Object as PropType<Calls>, required: true },
    canSelectAll: { type: Function as PropType<() => boolean>, required: true },
    layout: { type: Object as PropType<Ref<string>>, required: true },
    kindSwitch: { type: Boolean, default: false },
  },
  setup(props) {
    onBeforeUnmount(() => props.center.dispose())
    // As the Designer Shell lends it.
    if (props.kindSwitch) props.center.setKindSwitch(useCardKindSwitch({
      request: (intent) => {
        if (intent.kind === 'refresh-flow' && intent.flowId) props.center.refreshFlow(intent.flowId, intent.originClientId ? { originClientId: intent.originClientId } : undefined)
      },
      flowWritable: (flowId) => (props.center.isFlowReadOnly(flowId) ? props.center.whenFlowWritable(flowId) : true),
    }))
    const menu = useDesignerContextMenu({
      center: props.center,
      projectId: () => props.center.state.projectId,
      canSelectAll: () => props.canSelectAll(),
      selectAll: (flowId) => {
        props.calls.selectAll.push(flowId)
        props.center.selectAll(flowId)
      },
      openGroupCreate: () => { props.calls.groupCreate += 1 },
      copyDocumentId: (docId) => { props.calls.copied.push(docId) },
      openFlowCreate: (projectId, groupId) => { props.calls.flowCreate.push([projectId, groupId]) },
      selectPalette: (picked) => { props.calls.palette.push(picked) },
      // The Shell's Edit menu alignment / layout as the Designer Shell lends it (rule: isMenuCommandEnabled with the open
      // Flow and its selected count; path: the Center's arrangeNodes).
      arrange: {
        groups: DESIGNER_ARRANGE_GROUPS,
        enabled: (command) => {
          const flowId = props.center.state.activeFlowId
          return isMenuCommandEnabled(command as DesignerArrangeCommand, 'idle', {
            project: true, group: false, flow: flowId !== null,
            selectedCount: flowId ? props.center.state.views[flowId]?.selectedNodeIds.length ?? 0 : 0,
          })
        },
        run: (flowId, command) => {
          props.calls.arrange.push([flowId, command])
          if (props.center.state.activeFlowId === flowId) props.center.arrangeNodes(flowId, command.slice('edit.'.length) as ArrangeKind)
        },
      },
      layout: () => props.layout.value,
    })
    harnessMenu = menu
    return () => h('div', [
      h(DesignerCenter, { center: props.center }),
      h('div', { class: 'harness-palette' }, [h(PalettePanel)]),
      h(DesignerContextMenu, { host: menu.host, onRequest: menu.run }),
    ])
  },
})

export interface HarnessOptions {
  editable?: boolean
  flows?: string[]
  canSelectAll?: boolean
  hold?: boolean
  server?: boolean
  saveDelay?: number
  /** Lend the card menus the start card's kind switch, as the Shell does. */
  kindSwitch?: boolean
  /** Further operations the source has when the session is made. */
  source?: Partial<FlowGraphSource>
}

export async function mountHarness(options: HarnessOptions = {}) {
  serveIdleCanvasCompanions()
  serveIdleCanvasCompanions('q')
  // F154: detail and copy/multi-settings can read the real settings endpoints. These fixture cards
  // have no stored overrides or assigned roles to copy.
  apiFake.on('GET /api/v1/ai-invoke/providers', apiFake.ok({ providers: [], default_provider_id: null }))
  apiFake.on('GET /api/v1/flows/:flow/nodes/:node/settings', apiFake.ok({
    card_kind: 'run', settings_version: 0, context: { run_id: null, graph_revision_no: null, draft_version: 1 },
    locked: false, node_running: false, settings_capability: { editable: true, reason: null },
    fields: {}, ai_roles: { options_state: 'ok', options: [], roles: {} },
  }))
  apiFake.on('GET /api/v1/groups/:group/git/execution', apiFake.ok({ ok: true, result: {} }))
  prepareCanvasEnvironment()
  const { source, state } = makeSource(options.editable ?? true, options.hold ?? false, options.server ?? false)
  Object.assign(source, options.source)
  const center = createDesignerCenterSession({
    source,
    // Saves wait unless a test lets them run (a save answered between two steps would re-key a restored card).
    draftSaveDelayMs: options.saveDelay ?? 60_000,
    layoutSaveDelayMs: options.saveDelay ?? 60_000,
    readDrop: (transfer) => {
      const read = readPaletteDragData(transfer)
      return read ? paletteNodeSpec(read) : null
    },
  })
  center.setProject('p')
  for (const flowId of options.flows ?? ['f1']) center.openFlow({ projectId: 'p', flowId, flowName: flowId.toUpperCase() })
  const calls = noCalls()
  const layout = ref('left:open')
  const { wrapper } = await mountApp(Harness, {
    props: { center, calls, canSelectAll: () => options.canSelectAll ?? true, layout, kindSwitch: options.kindSwitch ?? false },
  })
  await settle(3)
  return { w: wrapper, center, calls, state, source, layout }
}

/** Record the calls of the named session methods while still running them. */
export function watchCalls(center: DesignerCenterSession, names: readonly string[]): Record<string, unknown[][]> {
  const recorded: Record<string, unknown[][]> = {}
  const target = center as unknown as Record<string, (...args: unknown[]) => unknown>
  for (const name of names) {
    const original = target[name]!
    recorded[name] = []
    target[name] = (...args: unknown[]) => {
      recorded[name]!.push(args)
      return original.apply(center, args)
    }
  }
  return recorded
}

export const graphOf = (center: DesignerCenterSession, flowId = 'f1') => {
  const load = center.state.graphs[flowId]
  if (load?.status !== 'ready') throw new Error('graph not ready')
  return load.graph as FlowGraph
}

export const card = (w: VueWrapper, id: string) => w.get(`.vue-flow__node[data-id="${id}"]`).element
export const line = (w: VueWrapper, id: string) => w.get(`[data-test="designer-canvas-edge"][data-edge-id="${id}"]`).element
export const pane = (w: VueWrapper) => w.get('.vue-flow__pane').element
export const tabEl = (w: VueWrapper, flowId: string) => w.get(`[data-test="designer-flow-tab"][data-flow-id="${flowId}"]`).element

/** What a right click / an opened menu must never change. */
export function invariants(center: DesignerCenterSession, flowId = 'f1') {
  const view = center.state.views[flowId]
  const edit = center.state.edits[flowId]
  return JSON.stringify({
    active: center.state.activeFlowId,
    tabs: center.state.tabs.map((tab) => tab.flowId),
    selected: view?.selectedNodeIds,
    single: view?.selectedNodeId,
    mode: center.selectMode.value,
    viewport: view?.viewport,
    positions: graphOf(center, flowId).nodes.map((node) => [node.id, node.x, node.y]),
    undo: edit?.canUndo ?? null,
    redo: edit?.canRedo ?? null,
    status: edit?.status ?? null,
  })
}
