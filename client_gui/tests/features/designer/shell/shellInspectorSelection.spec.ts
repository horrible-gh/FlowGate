import type { VueWrapper } from '@vue/test-utils'
import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { flowCanvasBody } from '@testkit/seed/features/designer/flowCanvasReplies'
import {
  byTest,
  doubleClick,
  groupNode,
  mountDesignerShell,
} from '@testkit/seed/features/designer/shell/designerShellScreen'
import { prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { settle } from '@testkit/time/settle'

const graphBase = flowCanvasBody('p.ui.graph', 'graph')
const graph = {
  ...graphBase,
  projection: 'graph',
  nodes: [
    {
      ...graphBase.nodes[0],
      node_key: 'gn_task',
      identity_source: 'graph_node',
      origin: 'graph_revision',
      kind: 'task',
      doc_type: 'TR',
      title: '구현 레포트',
      document: { doc_id: 'p.ui.graph.0001-TR', type_code: 'TR', seq: 1, title: '구현 레포트', doc_review_status: 'pending_review', status: 'open', supersedes: [] },
      graph_node: { node_type: 'document', label: '구현 레포트', palette_item_id: 'doc_tr', assignee: null, root_bound: false },
      node_run: { status: 'waiting_review', opened_at: null, finished_at: null, result_doc_id: 'p.ui.graph.0001-TR' },
    },
    {
      ...graphBase.nodes[1],
      node_key: 'gn_gate',
      identity_source: 'graph_node',
      origin: 'graph_revision',
      kind: 'approval',
      doc_type: null,
      title: '확인',
      document: null,
      graph_node: { node_type: 'gate', label: '확인', palette_item_id: 'gate', assignee: null, root_bound: false },
    },
  ],
  edges: [],
}

const legacyBase = flowCanvasBody('p.ui.legacy', 'v01')
const legacy = {
  ...legacyBase,
  nodes: [
    {
      ...legacyBase.nodes[0],
      title: '요구사항',
      document: { doc_id: 'p.ui.legacy.0001-R', type_code: 'R', seq: 1, title: '요구사항', doc_review_status: 'approved', status: 'open', supersedes: [] },
    },
    {
      ...legacyBase.nodes[1],
      kind: 'task',
      doc_type: 'T',
      title: '작업지시',
      document: { doc_id: 'p.ui.legacy.0002-T', type_code: 'T', seq: 2, title: '작업지시', doc_review_status: 'rejected', status: 'open', supersedes: [] },
    },
  ],
}

const TREES = {
  p: [
    groupNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Project' }),
    groupNode({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI 개선' }),
    groupNode({ id: 'p.ui.graph', parent_id: 'module:p:ui', node_type: 'group', label: 'Graph', number: '0001' }),
    groupNode({ id: 'p.ui.legacy', parent_id: 'module:p:ui', node_type: 'group', label: 'Legacy', number: '0002' }),
  ],
}

beforeEach(() => {
  prepareShell({ trees: TREES })
  apiFake.on('GET /api/v1/flows/p.ui.graph/canvas', apiFake.ok(graph))
  apiFake.on('GET /api/v1/flows/p.ui.graph/runs/current', apiFake.ok({ ok: true, run: null }))
  apiFake.on('GET /api/v1/flows/p.ui.legacy/canvas', apiFake.ok(legacy))
  apiFake.on('GET /api/v1/projects/:project/git/status', apiFake.ok({ ok: true, status: { enabled: false, slots: [] } }))
  apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ ok: true, active: false }))
  // the gate card's own settings, as kept for a card nothing was chosen on.
  apiFake.on(
    'GET /api/v1/flows/p.ui.graph/nodes/gn_gate/settings',
    apiFake.ok({ ok: true, flow_id: 'p.ui.graph', node_key: 'gn_gate', card_kind: 'check', locked: false, fields: {} }),
  )
})

async function openFlow(wrapper: VueWrapper, name: string) {
  await settle(6)
  const hasGraphRow = wrapper
    .findAll('[data-explorer-row]')
    .some((row) => row.find('[data-test="project-explorer-label"]').text() === 'Graph')
  if (!hasGraphRow) await doubleClick(wrapper, 'UI 개선')
  await doubleClick(wrapper, name)
}

async function selectNode(wrapper: VueWrapper, id: string) {
  await wrapper.get(`[data-test="designer-canvas-node"][data-node-id="${id}"]`).trigger('click')
  await settle(6)
}

const inspectorTabs = (wrapper: VueWrapper) => wrapper.findAll('[data-test="designer-inspector-tabs"] [role="tab"]')

async function chooseInspectorTab(wrapper: VueWrapper, name: string) {
  const match = inspectorTabs(wrapper).find((item) => item.text().startsWith(name))
  if (!match) throw new Error(`inspector tab not rendered: ${name}`)
  await match.trigger('click')
  await settle(6)
}

describe('DesignerShell with the Inspector', () => {
  it('keeps the Canvas, the Inspector, the Minimap and both side Docks together through Graph selection and clearing', async () => {
    const wrapper = await mountDesignerShell()
    await openFlow(wrapper, 'Graph')
    expect(byTest(wrapper, 'designer-inspector').attributes('data-selected')).toBe('false')

    await selectNode(wrapper, 'gn_task')
    expect(byTest(wrapper, 'designer-canvas').attributes('data-selected-node-id')).toBe('gn_task')
    expect(byTest(wrapper, 'designer-inspector-title').text()).toBe('구현 레포트')
    expect(byTest(wrapper, 'designer-inspector-doc-status').text()).toBe('검수 대기')
    // a run status without a display name is kept as the raw value only (data-value, tooltip) and never shown as text.
    expect(byTest(wrapper, 'designer-inspector-run-status').attributes('data-value')).toBe('waiting_review')
    expect(byTest(wrapper, 'designer-inspector-pill').text()).not.toContain('waiting_review')
    // This revision-view TR has no AI contribution; retain the common three tabs.
    expect(inspectorTabs(wrapper).map((item) => item.text())).toEqual(['문서', '설정', 'Q&A'])
    for (const area of ['designer-bottom-minimap', 'designer-left-dock', 'designer-right-dock', 'designer-workspace']) {
      expect(byTest(wrapper, area).exists()).toBe(true)
    }

    await selectNode(wrapper, 'gn_gate')
    expect(byTest(wrapper, 'designer-inspector-title').text()).toBe('확인')
    expect(wrapper.find('[data-test="designer-inspector-doc-status"]').exists()).toBe(false)
    // A check card shows its settings tab only; its documents and Q&A tabs are not drawn.
    expect(inspectorTabs(wrapper).map((item) => item.text())).toEqual(['설정'])
    expect(byTest(wrapper, 'designer-inspector-body').attributes('data-tab')).toBe('settings')
    expect(wrapper.find('[data-test="inspector-check-settings"]').exists()).toBe(true)

    await wrapper.get('.vue-flow__pane').trigger('click')
    await settle(6)
    expect(byTest(wrapper, 'designer-inspector').attributes('data-selected')).toBe('false')
    expect(byTest(wrapper, 'designer-canvas').attributes('data-selected-node-id')).toBe('')
  })

  it('follows a legacy document Node and keeps the chosen tab through Node and Flow changes', async () => {
    const wrapper = await mountDesignerShell()
    await openFlow(wrapper, 'Legacy')
    await selectNode(wrapper, 'doc:p.ui.legacy.0002-N')
    expect(byTest(wrapper, 'designer-inspector-title').text()).toBe('작업지시')
    expect(byTest(wrapper, 'designer-inspector-doc-status').text()).toBe('반려됨')
    await chooseInspectorTab(wrapper, '설정')
    await selectNode(wrapper, 'doc:p.ui.legacy.0001-R')
    expect(wrapper.find('[data-test="designer-inspector-title"]').exists()).toBe(false)
    expect(byTest(wrapper, 'designer-inspector-kind').text()).toBe('요구사항')
    expect(byTest(wrapper, 'designer-inspector-body').attributes('data-tab')).toBe('settings')

    await openFlow(wrapper, 'Graph')
    await selectNode(wrapper, 'gn_gate')
    expect(byTest(wrapper, 'designer-inspector-body').attributes('data-tab')).toBe('settings')
    // The gate settings show branch retention and Git reflection without a usage row.
    expect(byTest(wrapper, 'check-settings-keep-branch').attributes('aria-label')).toBe('브랜치 보관')
    expect(byTest(wrapper, 'inspector-check-settings').text()).not.toContain('용도')
    expect(byTest(wrapper, 'inspector-check-settings').text()).toContain('Git 반영')
  })
})
