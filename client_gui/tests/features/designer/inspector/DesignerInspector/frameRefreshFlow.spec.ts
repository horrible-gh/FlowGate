import { describe, expect, it } from 'vitest'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { mountFrame } from '@testkit/seed/features/designer/inspector/inspectorFrame'
import { SELECTIONS } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

async function open(selection: Parameters<typeof mountFrame>[0], props: Record<string, unknown> = {}) {
  const clock = fakeClock()
  const frame = await mountFrame(selection, props)
  const passWindow = async () => {
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle()
  }
  const refreshes = () => (frame.wrapper.emitted('host') ?? []).filter(([intent]) => (intent as { kind: string }).kind === 'refresh-flow').length
  return { ...frame, passWindow, refreshes }
}

describe('the Frame asking for refresh-flow from the events of its target', () => {
  it('asks once per window for each event name of the header', async () => {
    const { frames, passWindow, refreshes } = await open(SELECTIONS.sequence)
    const docId = SELECTIONS.sequence.node.document!.docId
    for (const type of ['doc_review_status_changed', 'ai_invoke_finished', 'document_explorer_refresh']) {
      frames.emit(type, { docId })
      await passWindow()
    }
    expect(refreshes()).toBe(3)
  })

  it('listens to the frames of the document of a Graph Node, and to Flow-level frames only for a gate without a document', async () => {
    const { wrapper, frames, passWindow, refreshes } = await open(SELECTIONS.graph)
    frames.emit('doc_review_status_changed', { docId: SELECTIONS.graph.node.document!.docId })
    await passWindow()
    expect(refreshes()).toBe(1)

    await wrapper.setProps({ selection: SELECTIONS.graphGate })
    await settle()
    frames.emit('doc_review_status_changed', { docId: SELECTIONS.graph.node.document!.docId })
    await passWindow()
    expect(refreshes()).toBe(1)
    frames.emit('ai_invoke_finished', { groupId: SELECTIONS.graphGate.graph.flowId })
    await passWindow()
    expect(refreshes()).toBe(2)
  })

  it('asks nothing for other events, with no selection, when unselected, or after a reconnect', async () => {
    const { wrapper, frames, passWindow, refreshes } = await open(SELECTIONS.sequence)
    frames.emit('qna_q_registered', { docId: SELECTIONS.sequence.node.document!.docId })
    frames.reconnect()
    await passWindow()
    expect(refreshes()).toBe(0)

    await wrapper.setProps({ selection: null })
    await settle()
    frames.emit('ai_invoke_finished', { groupId: SELECTIONS.sequence.graph.flowId })
    await passWindow()
    await wrapper.setProps({ selection: SELECTIONS.sequence, unselected: true })
    await settle()
    frames.emit('doc_review_status_changed', { docId: SELECTIONS.sequence.node.document!.docId })
    await passWindow()
    expect(refreshes()).toBe(0)
  })

  it('drops a pending request for the previous Node when another Node is selected', async () => {
    const { wrapper, frames, passWindow, refreshes } = await open(SELECTIONS.sequence)
    frames.emit('doc_review_status_changed', { docId: SELECTIONS.sequence.node.document!.docId })
    await wrapper.setProps({ selection: SELECTIONS.unassigned })
    await passWindow()
    expect(refreshes()).toBe(0)
  })

  it('leaves the project stream when the Frame is unmounted', async () => {
    const { wrapper, frames } = await open(SELECTIONS.sequence)
    expect(frames.connections()).toHaveLength(1)
    wrapper.unmount()
    expect(frames.connections()).toHaveLength(0)
  })
})
