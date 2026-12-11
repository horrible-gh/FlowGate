import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { cardStateView } from '@/features/designer/center/graph/cardStateView'
import { createServerFlowGraphSource, type FlowCanvasLoaders } from '@/features/designer/center/graph/serverFlowGraphSource'
import InspectorHeader from '@/features/designer/inspector/InspectorHeader.vue'
import { toFlowRun } from '@/features/project/flowRunApi'
import { mountApp } from '@testkit/mount/mountApp'
import {
  GRAPH_GRAPH,
  GRAPH_TEST_NODE,
  installInspectorFeatureMessages,
  selectionOf,
  targetOf,
} from '@testkit/seed/features/designer/inspector/inspectorSelections'

registerAppMessages(i18n)
installInspectorFeatureMessages()

describe('intervention presentation replaces automatic approval failure', () => {
  it.each(['review_not_passed:review_count_exhausted', 'run_not_clean:timeout', 'issuer_lacks_approve', 'unknown'])('uses the recorded intervention reason: %s', reason => {
    expect(cardStateView({ status: 'review', intervention: { kind: 'needs_intervention', reason } })).toMatchObject({ key: 'needs_intervention', tone: 'warning', reason, approvable: false })
  })
  it.each(['issuer_missing', 'approval_refused', 'review_not_started', 'review_result_unknown', 'assignment_unreadable', 'stage_not_person'])('shows automatic path failures as system error: %s', reason => {
    expect(cardStateView({ status: 'open', stage: 'instruction', intervention: { kind: 'system_error', reason } })).toMatchObject({ key: 'system_error', tone: 'danger', reason, approvable: false })
  })
  it('a done node stays complete even if an older intervention is present', () => {
    expect(cardStateView({ status: 'done', intervention: { kind: 'system_error', reason: 'old' } })?.key).toBe('approved')
  })
  it.each(['ko', 'en', 'ja'] as const)('the Inspector names intervention and its reason without an approval action (%s)', async locale => {
    const node = { ...GRAPH_TEST_NODE, nodeRun: { status: 'review', openedAt: null, finishedAt: null, resultDocId: 'result', intervention: { kind: 'needs_intervention', reason: 'review_not_passed:hold' } } }
    const graph = { ...GRAPH_GRAPH, nodes: [node] }
    const { wrapper } = await mountApp(InspectorHeader, { props: { target: targetOf(selectionOf(graph, node.id)) }, locale })
    expect(wrapper.get('[data-test="designer-inspector-intervention"]').attributes('aria-label')).toBe(i18n.global.t('gui.designer.center.card_states.needs_intervention'))
    expect(wrapper.get('[data-test="designer-inspector-pill"]').attributes('title')).toContain('review_not_passed:hold')
    expect(wrapper.find('[data-test="card-approval-approve"]').exists()).toBe(false)
  })
})

describe('the transport keeps the reason and the viewer only when sent', () => {
  const raw = (extra: Record<string, unknown> = {}) => ({
    run_id: 'run_1',
    flow_id: 'p.ui.graph',
    status: 'idle',
    node_runs: [{ node_key: 'gn_1', status: 'review', result_doc_id: 'd', awaiting_approval: true, approval_wait_reason: 'approval_refused' }],
    ...extra,
  })

  it('maps viewer.can_approve true / false and leaves it out when absent', () => {
    expect(toFlowRun(raw({ viewer: { can_approve: true } }))!.viewerCanApprove).toBe(true)
    expect(toFlowRun(raw({ viewer: { can_approve: false } }))!.viewerCanApprove).toBe(false)
    expect('viewerCanApprove' in toFlowRun(raw())!).toBe(false)
    expect('viewerCanApprove' in toFlowRun(raw({ viewer: { can_approve: 'yes' } }))!).toBe(false)
  })

  it('maps each node run’s approval_wait_reason', () => {
    expect(toFlowRun(raw())!.nodeRuns![0].approvalWaitReason).toBe('approval_refused')
    const none = toFlowRun({ ...raw(), node_runs: [{ node_key: 'gn_1', status: 'review' }] })!
    expect('approvalWaitReason' in none.nodeRuns![0]).toBe(false)
  })

  it('the server Graph source hands the viewer on with the run (absent stays absent)', async () => {
    const loaders = (run: ReturnType<typeof toFlowRun>) =>
      ({
        loadFlowCanvas: async () => {
          throw new Error('not read here')
        },
        saveFlowCanvasLayout: async () => ({ ignored: [] }),
        loadFlowRun: async () => run,
        startFlowRun: async () => run!,
        stopFlowRun: async () => run!,
        resumeFlowRun: async () => run!,
      }) as unknown as FlowCanvasLoaders
    const allowed = await createServerFlowGraphSource(loaders(toFlowRun(raw({ viewer: { can_approve: true } })))).loadRun!('p', 'p.ui.graph')
    expect(allowed!.viewerCanApprove).toBe(true)
    const older = await createServerFlowGraphSource(loaders(toFlowRun(raw()))).loadRun!('p', 'p.ui.graph')
    expect(older && 'viewerCanApprove' in older).toBe(false)
  })
})
