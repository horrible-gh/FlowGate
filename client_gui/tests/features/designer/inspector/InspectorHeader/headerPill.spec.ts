import { describe, expect, it } from 'vitest'
import InspectorHeader from '@/features/designer/inspector/InspectorHeader.vue'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { mountApp } from '@testkit/mount/mountApp'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const SEQUENCE = targetOf(SELECTIONS.sequence)
const GRAPH = targetOf(SELECTIONS.graph)

async function mountPill(target: InspectorTarget) {
  const { wrapper } = await mountApp(InspectorHeader, { props: { target } })
  return {
    wrapper,
    pill: () => wrapper.get('[data-test="designer-inspector-pill"]'),
    label: () => wrapper.get('[data-test="designer-inspector-pill-label"]').text(),
    sub: () => wrapper.find('[data-test="designer-inspector-pill-sub"]'),
  }
}

const run = (status: string) => ({ status, openedAt: null, finishedAt: null, resultDocId: null })

describe('the status pill', () => {
  it('shows the Canvas state once, with a document state that says something else as the sub', async () => {
    const view = await mountPill(SEQUENCE)
    expect(view.label()).toBe('진행 중')
    expect(view.sub().text()).toBe('· 검수 대기')
    expect(view.pill().attributes('data-tone')).toBe('info')
    expect(view.pill().attributes('data-doc-status')).toBe('pending_review')
    expect(view.pill().attributes('title')).toBe('문서 상태: 검수 대기 (pending_review) / 실행 상태: —')
  })

  it('does not repeat a server state that means the Canvas state, and words a run status plainly', async () => {
    const view = await mountPill(GRAPH)
    expect(view.label()).toBe('완료')
    expect(view.sub().exists()).toBe(false)
    expect(view.pill().attributes('data-run-status')).toBe('completed')
    expect(view.pill().attributes('title')).toBe('문서 상태: 승인됨 (approved) / 실행 상태: 완료 (completed)')
    expect(view.pill().text()).not.toContain('completed')
  })

  it('never shows an internal workflow value as text', async () => {
    const view = await mountPill({ ...SEQUENCE, canvasState: 'in_progress', docReviewStatus: 'wf_in_progress' })
    expect(view.label()).toBe('진행 중')
    expect(view.sub().exists()).toBe(false)
    expect(view.pill().text()).not.toContain('wf_in_progress')
    expect(view.wrapper.get('[data-test="designer-inspector-doc-status"]').attributes('data-value')).toBe('wf_in_progress')
  })

  it('lets the document state lead without a Canvas state, and keeps a value without a display name in the tooltip', async () => {
    const view = await mountPill({ ...SEQUENCE, canvasState: null, docReviewStatus: 'wf_done', nodeRun: run('odd') })
    expect(view.label()).toBe('완료')
    expect(view.pill().attributes('data-tone')).toBe('success')
    expect(view.sub().exists()).toBe(false)
    expect(view.pill().attributes('title')).toBe('문서 상태: 완료 (wf_done) / 실행 상태: odd')
  })

  // The Canvas state `blocked` is the server's word for a rejection.
  it('reads a rejected document on a blocked Canvas state as rejected, never as held, and keeps the raw values', async () => {
    const view = await mountPill({ ...SEQUENCE, canvasState: 'blocked', docReviewStatus: 'rejected', nodeRun: null })
    expect(view.label()).toBe('반려됨')
    expect(view.sub().exists()).toBe(false)
    expect(view.pill().attributes('data-tone')).toBe('danger')
    expect(view.pill().attributes('data-state')).toBe('blocked')
    const state = view.wrapper.get('[data-test="designer-inspector-state"]')
    expect(state.text()).toBe('보류')
    expect(state.attributes('hidden')).toBeDefined()
    expect(state.attributes('data-value')).toBe('blocked')
    expect(view.pill().attributes('title')).toBe('문서 상태: 반려됨 (rejected) / 실행 상태: —')
    expect(view.wrapper.get('[data-test="designer-inspector-doc-status"]').attributes('data-value')).toBe('rejected')
  })

  it('reads a rejected Graph node run on a blocked Canvas state as rejected as well', async () => {
    const view = await mountPill({ ...GRAPH, canvasState: 'blocked', docReviewStatus: null, nodeRun: run('rejected') })
    expect(view.label()).toBe('반려됨')
    expect(view.sub().exists()).toBe(false)
    expect(view.pill().attributes('data-tone')).toBe('danger')
    expect(view.pill().attributes('title')).toBe('문서 상태: — / 실행 상태: 반려됨 (rejected)')
  })

  it('keeps the Canvas word for a blocked state with no rejection behind it', async () => {
    const view = await mountPill({ ...SEQUENCE, canvasState: 'blocked', docReviewStatus: null, nodeRun: null })
    expect(view.label()).toBe('보류')
  })

  it('does not show a document under review as rejected or held', async () => {
    const view = await mountPill({ ...SEQUENCE, canvasState: 'review', docReviewStatus: 'pending_review', nodeRun: null })
    expect(view.label()).toBe('검토 중')
    expect(view.pill().text()).not.toContain('반려')
    expect(view.pill().text()).not.toContain('보류')
  })

  it('draws no pill with no state at all', async () => {
    const { wrapper } = await mountApp(InspectorHeader, { props: { target: { ...SEQUENCE, canvasState: null, docReviewStatus: null, nodeRun: null } } })
    expect(wrapper.find('[data-test="designer-inspector-pill"]').exists()).toBe(false)
  })
})
