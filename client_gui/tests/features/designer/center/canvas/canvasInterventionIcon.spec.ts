import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { apiFake } from '@testkit/network/apiFake'
import { graphCanvasBody } from '@testkit/seed/features/designer/center/canvas/approvalCanvasReplies'
import { doubleClick, groupNode, mountDesignerShell } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { settle } from '@testkit/time/settle'

const FLOW = 'p.ui.graph'
const TR = `${FLOW}.0002-TR`

/** A task card whose result waits for approval in the run. */
const TASK_NODE = {
  node_key: 'gn_task',
  identity_source: 'graph_node',
  origin: 'graph_revision',
  kind: 'task',
  doc_type: 'TR',
  title: '구현 레포트',
  document: { doc_id: TR, type_code: 'TR', seq: 2, title: '구현 레포트', doc_review_status: 'pending_review', status: 'open', supersedes: [] },
  graph_node: { node_type: 'document', label: '구현 레포트', palette_item_id: 'doc_tr', assignee: null, root_bound: false },
  node_run: { status: 'review', opened_at: null, finished_at: null, result_doc_id: TR, awaiting_approval: true, stage: 'result' },
}

const RUN = {
  run_id: 'run_s',
  flow_id: FLOW,
  revision_no: 1,
  status: 'stopped',
  open_node_keys: [],
  last_event_seq: 3,
  pending_propagation_count: 0,
  pending_node_keys: [],
  node_runs: [{ node_key: 'gn_task', status: 'review', result_doc_id: TR, awaiting_approval: true, stage: 'result' }],
}

const TREES = {
  p: [
    groupNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Project' }),
    groupNode({ id: 'module:p:ui', parent_id: 'project:p', node_type: 'module', label: 'ui', title: 'UI 개선' }),
    groupNode({ id: FLOW, parent_id: 'module:p:ui', node_type: 'group', label: 'Graph', number: '0001' }),
  ],
}

/** Answer the reads of the Graph Flow with a Canvas that holds the task card and its run. */
function serveGraphFlow(): void {
  prepareShell({ trees: TREES })
  apiFake.on(`GET /api/v1/flows/${FLOW}/canvas`, apiFake.ok(graphCanvasBody(FLOW, TASK_NODE)))
  apiFake.on(`GET /api/v1/flows/${FLOW}/runs/current`, apiFake.ok({ ok: true, run: RUN }))
}

describe('intervention icon on a canvas card of the mounted shell', () => {
  it.each(['ko', 'en', 'ja'] as const)('renders an accessible intervention icon without an approval POST (%s)', async locale => {
    serveGraphFlow()
    const wrapper = await mountDesignerShell('p', locale)
    await doubleClick(wrapper, 'UI 개선')
    await doubleClick(wrapper, 'Graph')
    const card = wrapper.get('[data-test="designer-canvas-node"][data-node-id="gn_task"]')
    const state = card.get('[data-test="designer-canvas-node-card-state"]')
    expect(state.attributes('role')).toBe('img')
    const label = `${i18n.global.t('gui.designer.center.card_states.needs_intervention')} (completion_missing)`
    expect(state.attributes('aria-label')).toBe(label)
    expect(state.attributes('title')).toBe(label)
    expect(state.text()).toBe('')
    expect(card.find('[data-test="designer-canvas-node-approve"]').exists()).toBe(false)
    await settle(6)
    expect(apiFake.requests.filter((request) => request.method === 'POST')).toEqual([])
  })
})
