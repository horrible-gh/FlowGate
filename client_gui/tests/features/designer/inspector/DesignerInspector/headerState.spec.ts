import { describe, expect, it } from 'vitest'
import DesignerInspector from '@/features/designer/inspector/DesignerInspector.vue'
import { mountApp } from '@testkit/mount/mountApp'
import {
  SERVER_GRAPH_CANVAS,
  SERVER_GRAPH_FLOW,
  SERVER_SEQUENCE_CANVAS,
  SERVER_SEQUENCE_FLOW,
  SERVER_PROJECT,
  openFlowReady,
  serverSession,
} from '@testkit/seed/features/designer/inspector/serverCanvasReads'
import { byTest } from '@testkit/seed/features/designer/inspector/frameFixtures'

const REQUIREMENT_KEY = `doc:${SERVER_SEQUENCE_FLOW}.0001-R`

describe('DesignerInspector header after a server Canvas read', () => {
  it('shows the review status of the bound document, the slot Node title and kind in a sequence Flow', async () => {
    const center = serverSession({ [SERVER_SEQUENCE_FLOW]: SERVER_SEQUENCE_CANVAS })
    await openFlowReady(center, SERVER_SEQUENCE_FLOW)
    center.selectNode(SERVER_SEQUENCE_FLOW, 'slot_t1')
    expect(center.activeSelection.value).toMatchObject({ projectId: SERVER_PROJECT, graph: { flowId: SERVER_SEQUENCE_FLOW, ownership: 'v01' }, node: { id: 'slot_t1' } })
    const { wrapper: w } = await mountApp(DesignerInspector, { props: { selection: center.activeSelection.value } })
    expect(byTest(w, 'designer-inspector-kind').text()).toBe('작업')
    expect(byTest(w, 'designer-inspector-title').text()).toBe('T#1 결과')
    // One pill: the raw values sit in the tooltip and the data attributes. The Canvas `blocked` of a rejected document is
    // named as the rejection, not as the Canvas word; the Canvas value stays in the hidden state span.
    const pill = byTest(w, 'designer-inspector-pill')
    expect(byTest(w, 'designer-inspector-pill-label').text()).toBe('반려됨')
    expect(pill.attributes('data-tone')).toBe('danger')
    expect(byTest(w, 'designer-inspector-state').text()).toBe('보류')
    expect(byTest(w, 'designer-inspector-state').attributes('hidden')).toBeDefined()
    expect(pill.find('[data-test="designer-inspector-pill-sub"]').exists()).toBe(false)
    expect(pill.attributes('title')).toBe('문서 상태: 반려됨 (rejected) / 실행 상태: —')
    expect(byTest(w, 'designer-inspector-doc-status').attributes('data-value')).toBe('rejected')
    expect(byTest(w, 'designer-inspector-state').attributes('data-value')).toBe('blocked')
    expect(w.find('[data-test="designer-inspector-run-status"]').exists()).toBe(false)

    center.selectNode(SERVER_SEQUENCE_FLOW, REQUIREMENT_KEY)
    await w.setProps({ selection: center.activeSelection.value })
    expect(byTest(w, 'designer-inspector-doc-status').attributes('data-value')).toBe('approved')
    expect(byTest(w, 'designer-inspector-pill').attributes('title')).toContain('문서 상태: 승인됨 (approved)')
  })

  it('shows the bound document status and the node run status in a Graph Flow; a gate shows neither', async () => {
    const center = serverSession({ [SERVER_GRAPH_FLOW]: SERVER_GRAPH_CANVAS })
    await openFlowReady(center, SERVER_GRAPH_FLOW)
    center.selectNode(SERVER_GRAPH_FLOW, 'gn_tr')
    const { wrapper: w } = await mountApp(DesignerInspector, { props: { selection: center.activeSelection.value } })
    expect(byTest(w, 'designer-inspector-title').text()).toBe('구현 레포트')
    expect(byTest(w, 'designer-inspector-doc-status').attributes('data-value')).toBe('pending_review')
    expect(byTest(w, 'designer-inspector-run-status').attributes('data-value')).toBe('waiting_review')
    // A run status without a display name never shows as text: tooltip only.
    const pill = byTest(w, 'designer-inspector-pill')
    expect(pill.text()).not.toContain('waiting_review')
    expect(pill.attributes('title')).toBe('문서 상태: 검수 대기 (pending_review) / 실행 상태: waiting_review')

    center.selectNode(SERVER_GRAPH_FLOW, 'gn_gate')
    await w.setProps({ selection: center.activeSelection.value })
    expect(byTest(w, 'designer-inspector-title').text()).toBe('확인')
    expect(w.find('[data-test="designer-inspector-doc-status"]').exists()).toBe(false)
    expect(w.find('[data-test="designer-inspector-run-status"]').exists()).toBe(false)
  })

  it('words a workflow value plainly, never as wf_* text, and in the language of the screen', async () => {
    const requirement = SERVER_SEQUENCE_CANVAS.nodes[0]!
    const workflow = { ...SERVER_SEQUENCE_CANVAS, nodes: [{ ...requirement, document: { ...requirement.document, doc_review_status: 'wf_done' } }] }
    const first = serverSession({ [SERVER_SEQUENCE_FLOW]: workflow })
    await openFlowReady(first, SERVER_SEQUENCE_FLOW)
    first.selectNode(SERVER_SEQUENCE_FLOW, REQUIREMENT_KEY)
    const { wrapper: ko } = await mountApp(DesignerInspector, { props: { selection: first.activeSelection.value } })
    expect(byTest(ko, 'designer-inspector-doc-status').attributes('data-value')).toBe('wf_done')
    expect(byTest(ko, 'designer-inspector-pill').text()).not.toContain('wf_done')
    expect(byTest(ko, 'designer-inspector-pill').attributes('title')).toContain('문서 상태: 완료 (wf_done)')

    const second = serverSession({ [SERVER_SEQUENCE_FLOW]: SERVER_SEQUENCE_CANVAS })
    await openFlowReady(second, SERVER_SEQUENCE_FLOW)
    second.selectNode(SERVER_SEQUENCE_FLOW, 'slot_t1')
    const { wrapper: en } = await mountApp(DesignerInspector, { props: { selection: second.activeSelection.value }, locale: 'en' })
    expect(byTest(en, 'designer-inspector-pill').attributes('title')).toBe('Document status: Rejected (rejected) / Run status: —')
  })
})
