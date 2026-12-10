import { beforeEach, describe, expect, it } from 'vitest'
import type { FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'
import { SELECTIONS } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { documentsMountFrame, documentsResetWindows } from '@testkit/seed/features/designer/inspector/features/documents/documentsScreen'
import {
  documentsGraphId,
  documentsSequenceId,
  documentsServer,
  type DocumentsServer,
} from '@testkit/seed/features/designer/inspector/features/documents/documentsServer'

// The real registry puts the card slots on the document tab and no documents section beneath them.

let server: DocumentsServer

beforeEach(() => {
  documentsResetWindows()
  server = documentsServer()
})

describe('the documents tab inside the Frame', () => {
  it.each([
    ['sequence', SELECTIONS.sequence, documentsSequenceId],
    ['graph', SELECTIONS.graph, documentsGraphId],
    ['unassigned', SELECTIONS.unassigned, 'flowgate.v02.0050.0001-R'],
    ['conflict', SELECTIONS.conflict, 'flowgate.v02.0051.0003-D'],
  ])('%s document Node: the document tab shows the card slots only, not the documents section beneath them', async (_label, selection: FlowGraphSelection, docId) => {
    const { wrapper } = await documentsMountFrame(selection)
    const tabLabels = wrapper.findAll('[data-test="designer-inspector-tabs"] [role="tab"]').map((tab) => tab.text())
    expect(tabLabels).toContain('문서')
    expect(wrapper.find('[data-test="designer-inspector-section"][data-key="documents"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="inspector-documents"]').exists()).toBe(false)
    expect(wrapper.findAll('[data-test="inspector-slot"]').map((line) => line.attributes('data-doc'))).toContain(docId)
    expect(wrapper.text()).not.toContain('현재 문서')
    expect(wrapper.text()).not.toContain('v0.1 문서 화면에서 합니다')
  })

  it.each([
    ['sequence slot without a document', SELECTIONS.sequenceNoDocument],
    ['graph gate', SELECTIONS.graphGate],
  ])('%s: no documents section, the header only, and no document read', async (_label, selection: FlowGraphSelection) => {
    const { wrapper } = await documentsMountFrame(selection)
    expect(wrapper.find('[data-test="designer-inspector-section"][data-key="documents"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="inspector-documents"]').exists()).toBe(false)
    expect(server.reads(documentsSequenceId)).toEqual([])
    expect(server.reads(documentsGraphId)).toEqual([])
  })
})
