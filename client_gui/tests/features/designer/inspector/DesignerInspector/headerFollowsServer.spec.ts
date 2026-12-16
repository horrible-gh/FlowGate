import { describe, expect, it } from 'vitest'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { openTaskInColumn, SEQUENCE_FLOW, SEQUENCE_ROOT, SEQUENCE_TR } from '@testkit/seed/features/designer/inspector/sequenceCanvasReplies'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// The Frame's refresh-flow and the Canvas' own card step read of one burst both go through the Center's Canvas read, which
// lets a read of a Flow and view wait for the one still out and then reads again (serverFlowGraphSource `readCanvas`): they
// are two requests, never one joined request, so every count below is exact.
describe('the header state after a document change event, through the Center session', () => {
  async function open() {
    const clock = fakeClock()
    const column = await openTaskInColumn()
    const passWindow = async () => {
      await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
      await settle(2)
    }
    const text = (test: string) => column.wrapper.get(`[data-test="${test}"]`).text()
    return { ...column, passWindow, text }
  }

  it('reads the Flow again after a review status change of the target document and shows the new status', async () => {
    const { canvas, change, frames, passWindow, text, wrapper } = await open()
    expect(text('designer-inspector-doc-status')).toBe('검수 대기')
    expect(text('designer-inspector-state')).toBe('진행 중')
    expect(canvas.requests).toHaveLength(1)

    change('approved', 'done')
    frames.emit('doc_review_status_changed', { docId: SEQUENCE_TR, groupId: SEQUENCE_FLOW, payload: { doc_review_status: 'approved' } })
    await settle()
    expect(text('designer-inspector-doc-status')).toBe('검수 대기')
    await passWindow()

    // The Frame's refresh-flow and the Canvas' own card step read: two more reads, one after the other.
    await waitUntil(() => { expect(canvas.requests).toHaveLength(3) })
    await settle(2)
    expect(canvas.requests).toHaveLength(3)
    const status = wrapper.get('[data-test="designer-inspector-doc-status"]')
    expect(status.text()).toBe('승인됨')
    expect(status.attributes('data-value')).toBe('approved')
    expect(text('designer-inspector-state')).toBe('완료')
  })

  it('reads once per burst, and asks nothing of the Frame for another document of the Flow', async () => {
    const { canvas, change, frames, passWindow, text } = await open()
    frames.emit('doc_review_status_changed', { docId: SEQUENCE_ROOT, groupId: SEQUENCE_FLOW })
    frames.emit('doc_review_status_changed', { docId: 'flowgate.v02.0049.0004-TR', groupId: 'flowgate.v02.0049' })
    await passWindow()
    // Another document of the Flow: the Canvas' card step read only (another Flow's: none).
    expect(canvas.requests).toHaveLength(2)

    change('rejected')
    frames.emit('ai_invoke_finished', { groupId: SEQUENCE_FLOW })
    frames.emit('document_explorer_refresh', { docId: SEQUENCE_TR, groupId: SEQUENCE_FLOW })
    frames.emit('doc_review_status_changed', { docId: SEQUENCE_TR, groupId: SEQUENCE_FLOW })
    await passWindow()
    // One for the Frame's burst and one for the Canvas' burst, never one per frame.
    await waitUntil(() => { expect(canvas.requests).toHaveLength(4) })
    await settle(2)
    expect(canvas.requests).toHaveLength(4)
    expect(text('designer-inspector-doc-status')).toBe('반려됨')
  })

  it('shares one project stream between the Canvas and the Inspector, each hearing its own events', async () => {
    const { canvas, change, frames, passWindow, text } = await open()
    expect(frames.connections()).toHaveLength(1)
    const [connection] = frames.connections()
    expect(frames.listened(connection, 'graph_canvas_changed')).toBe(1)
    expect(frames.listened(connection, 'doc_review_status_changed')).toBe(1)

    // A Canvas change is the Canvas' own read; the header follows it without an Inspector request.
    change('revised')
    frames.emit('graph_canvas_changed', { groupId: SEQUENCE_FLOW })
    await passWindow()
    expect(canvas.requests).toHaveLength(2)
    expect(text('designer-inspector-doc-status')).toBe('수정됨')
  })
})
