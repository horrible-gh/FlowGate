// The Canvas read of a sequence Flow (a requirement and a task slot) and the Designer centre column showing it with its task selected.
import type { VueWrapper } from '@vue/test-utils'
import { defineComponent, h } from 'vue'
import { onTestFinished } from 'vitest'
import { createDesignerCenterSession, type DesignerCenterSession } from '@/features/designer/center/designerCenterSession'
import { createServerFlowGraphSource } from '@/features/designer/center/graph/serverFlowGraphSource'
import DesignerCenterColumn from '@/features/designer/shell/DesignerCenterColumn.vue'
import { useProjectStore } from '@/features/project'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type RouteHandle } from '@testkit/network/apiFake'
import { answerReadsNotFound } from '@testkit/seed/features/designer/inspector/silentReads'
import { projectEventFrames, type ProjectEventFrames } from '@testkit/seed/features/project/projectEventFrames'
import { settle } from '@testkit/time/settle'

export const SEQUENCE_FLOW = 'flowgate.v02.0048'
export const SEQUENCE_TR = 'flowgate.v02.0048.0011-TR'
export const SEQUENCE_ROOT = 'flowgate.v02.0048.0001-R'
export const SEQUENCE_TASK_KEY = 'slot_t1'

/** The server shape of the Flow's Canvas with the task's report in the given review status and Canvas state. */
export function sequenceCanvasBody(trReviewStatus: string, trState = 'blocked') {
  return {
    flow_id: SEQUENCE_FLOW,
    project_id: 'flowgate',
    ownership: { state: 'v01', sequence_root_doc_id: SEQUENCE_ROOT, graph_revision_no: null, assigned_at: null },
    projection: 'sequence',
    view: null,
    graph: { draft: null, latest_revision_no: null, root_binding: null },
    nodes: [
      {
        node_key: `doc:${SEQUENCE_ROOT}`, identity_source: 'document', origin: 'document',
        kind: 'requirement', doc_type: 'R', title: '하단 인스펙터', state: 'done',
        position: { x: 0, y: 0, source: 'saved' }, editable: { move: true, structure: false },
        document: { doc_id: SEQUENCE_ROOT, type_code: 'R', seq: 1, title: '하단 인스펙터', doc_review_status: 'approved', status: 'closed', supersedes: [] },
        slot: null, graph_node: null, node_run: null,
      },
      {
        node_key: SEQUENCE_TASK_KEY, identity_source: 'sequence_slot', origin: 'sequence_slot',
        kind: 'task', doc_type: 'TR', title: 'T#1 결과', state: trState,
        position: { x: 260, y: 0, source: 'auto' }, editable: { move: true, structure: false },
        document: { doc_id: SEQUENCE_TR, type_code: 'TR', seq: 11, title: 'T#1 결과', doc_review_status: trReviewStatus, status: 'open', supersedes: [] },
        slot: { item_id: 4821, item_seq: 11, order: 4, type: 'TR', label: 'T#1 결과', derived_status: trState, protected: false, source_wp_card_id: 'c_t1' },
        graph_node: null, node_run: null,
      },
    ],
    edges: [],
    external_relations: [],
    viewport: null,
    run: null,
  }
}

export interface SequenceCanvasReplies {
  /** The route of the Canvas read; `canvas.requests` holds every read of the Flow. */
  canvas: RouteHandle
  /** From now on the server answers with the task's report in this review status and Canvas state. */
  change: (trReviewStatus: string, trState?: string) => void
}

/** Answer the Canvas read of any Flow with the sequence Flow's Canvas, which a test can change. */
export function serveSequenceCanvas(trReviewStatus: string, trState = 'blocked'): SequenceCanvasReplies {
  let body = sequenceCanvasBody(trReviewStatus, trState)
  return {
    canvas: apiFake.on('GET /api/v1/flows/:flow/canvas', () => apiFake.ok(body)),
    change: (status, state = 'blocked') => { body = sequenceCanvasBody(status, state) },
  }
}

export interface SequenceColumn extends SequenceCanvasReplies {
  wrapper: VueWrapper
  frames: ProjectEventFrames
  center: DesignerCenterSession
}

const WorkspaceStub = defineComponent({ name: 'DesignerWorkspace', render: () => h('section') })

/**
 * The Designer centre column on a server Graph source: the sequence Flow is opened and its task selected, so the Inspector
 * in the bottom dock shows the task (its report in review: Canvas state in progress). Its Workspace is left out.
 */
export async function openTaskInColumn(): Promise<SequenceColumn> {
  answerReadsNotFound()
  const served = serveSequenceCanvas('pending_review', 'in_progress')
  const frames = projectEventFrames()
  // The store is read when the column runs, after the mount has made its Pinia the active one.
  const store = () => useProjectStore()
  const source = createServerFlowGraphSource({
    loadFlowCanvas: (flowId, view, collapse) => store().loadFlowCanvas(flowId, view, collapse),
    saveFlowCanvasLayout: (flowId, input) => store().saveFlowCanvasLayout(flowId, input),
    subscribeFlowCanvasChanges: (projectId, handlers) => store().subscribeFlowCanvasChanges(projectId, handlers),
  })
  const center = createDesignerCenterSession({ source })
  onTestFinished(() => center.dispose())
  center.setProject('flowgate')
  const { wrapper } = await mountApp(DesignerCenterColumn, {
    props: { center, bottomHeight: 300 },
    stubs: { DesignerWorkspace: WorkspaceStub },
  })
  center.openFlow({ projectId: 'flowgate', flowId: SEQUENCE_FLOW, flowName: '0048' })
  await settle()
  center.selectNode(SEQUENCE_FLOW, SEQUENCE_TASK_KEY)
  await settle()
  frames.open()
  return { ...served, wrapper, frames, center }
}
