import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import type { FlowGraphCardDocument, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { closeAllDocumentWindows, documentIoForget, documentIoGuarded, documentIoUpload, documentWindowList } from '@/features/documentWindow'
import { downloadCapture } from '@testkit/browser/downloadCapture'
import { cardLine, cardNode } from '@testkit/seed/features/designer/inspector/cardLineFixtures'
import {
  docIoDoc,
  docIoMountFrame,
  docIoServer,
  type DocIoServer,
} from '@testkit/seed/features/designer/inspector/DesignerInspector/docIoServer'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import { cardContext } from '@testkit/seed/features/documentWindow/cardDocumentReplies'
import { settle } from '@testkit/time/settle'

// The card's document lines carry the upload and download group of the line's own document, and the presses go through the coordinator for that id.

let server: DocIoServer

function reset(): void {
  closeAllDocumentWindows()
  documentIoForget()
}

beforeEach(() => {
  installInspectorFeatureMessages()
  reset()
  server = docIoServer()
})

afterEach(reset)

/** A task card whose bound document is the instruction; each line still acts on its own document. */
const taskCard = (lines: FlowGraphCardDocument[]): FlowGraphNode =>
  cardNode('gn_t', 'T', lines, {
    structureEditable: true,
    document: { docId: docIoDoc('0009', 'T'), typeCode: 'T', seq: null, title: '지시', docReviewStatus: null, status: 'draft', supersedes: [] },
  })

const rows = (wrapper: VueWrapper) => wrapper.findAll('[data-test="designer-inspector-body"] [data-test="inspector-slot"]')

describe('card document lines in the Frame', () => {
  it('gives each document line the group of its own document before its buttons, and a line without a document none', async () => {
    const wrapper = await docIoMountFrame(taskCard([cardLine('instruction', 'T', docIoDoc('0009', 'T')), cardLine('report', 'TR', null)]))
    const [instruction, report] = rows(wrapper)
    expect(instruction.get('[data-test="document-io"]').attributes('data-doc')).toBe(docIoDoc('0009', 'T'))
    expect(instruction.findAll('button').map((button) => button.attributes('data-test'))).toEqual([
      'inspector-slot-name',
      'document-io-upload',
      'document-io-download',
      'inspector-slot-action',
      'inspector-slot-edit',
      'inspector-slot-history',
      'inspector-slot-open',
      'inspector-document-decision',
    ])
    expect(report.attributes('data-empty')).toBe('true')
    expect(report.find('[data-test="document-io"]').exists()).toBe(false)
  })

  it("makes the report line act on the report, not on the card's bound document", async () => {
    const report = docIoDoc('0010', 'TR')
    const saved = downloadCapture()
    const wrapper = await docIoMountFrame(taskCard([cardLine('instruction', 'T', docIoDoc('0009', 'T')), cardLine('report', 'TR', report)]))
    const row = rows(wrapper)[1]
    expect(row.get('[data-test="document-io"]').attributes('data-doc')).toBe(report)
    await row.get('[data-test="document-io-download"]').trigger('click')
    await settle()
    expect(server.downloads().map((request) => request.path)).toEqual([`/api/v1/document/${report}/download`])
    expect(saved.downloads).toHaveLength(1)
  })

  it("gives the requirement card's AI delegation line, a result line, no group", async () => {
    const node = cardNode('gn_r', 'R', [cardLine('requirement', 'R', docIoDoc('0001', 'R')), cardLine('delegation', 'M', docIoDoc('0002', 'M'))], {
      document: { docId: docIoDoc('0001', 'R'), typeCode: 'R', seq: null, title: 'R', docReviewStatus: null, status: 'draft', supersedes: [] },
    })
    const wrapper = await docIoMountFrame(node)
    const [requirement, delegation] = rows(wrapper)
    expect(requirement.find('[data-test="document-io"]').exists()).toBe(true)
    expect(delegation.attributes('data-kind')).toBe('result')
    expect(delegation.find('[data-test="document-io"]').exists()).toBe(false)
  })

  it('opens the window in the view on ✎ while an upload guards the document, and in the editor after the release', async () => {
    const id = docIoDoc('0009', 'T')
    const wrapper = await docIoMountFrame(taskCard([cardLine('instruction', 'T', id)]))
    let finishRead: (text: string) => void = () => {}
    const run = documentIoUpload(id, {
      card: cardContext(id),
      pick: async () => new File(['x'], 'x.md'),
      read: () => new Promise((resolve) => (finishRead = resolve)),
    })
    await settle()
    expect(documentIoGuarded(id)).toBe(true)
    const row = rows(wrapper)[0]
    expect(row.get('[data-test="document-io-upload"]').attributes('title')).toBe('업로드 처리 중')
    await row.get('[data-test="inspector-slot-edit"]').trigger('click')
    expect(documentWindowList().map((win) => [win.docId, win.mode])).toEqual([[id, 'view']])
    finishRead('   ')
    await run
    closeAllDocumentWindows()
    await row.get('[data-test="inspector-slot-edit"]').trigger('click')
    expect(documentWindowList().map((win) => [win.docId, win.mode])).toEqual([[id, 'edit']])
  })
})
