import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { windowOpenCapture, type WindowOpenCapture } from '@testkit/browser/windowOpenCapture'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'
import {
  documentsFind,
  documentsMountTab,
  documentsOpened,
  documentsResetWindows,
} from '@testkit/seed/features/designer/inspector/features/documents/documentsScreen'
import {
  documentsPreviousId,
  documentsSequenceId,
  documentsServer,
  type DocumentsServer,
} from '@testkit/seed/features/designer/inspector/features/documents/documentsServer'
import type { FlowGraphSelection } from '@/features/designer/center/graph/flowGraph'

// The open button of a document line puts the document in its in-page window; a browser tab is never opened.

let server: DocumentsServer
let tabs: WindowOpenCapture

beforeEach(() => {
  documentsResetWindows()
  tabs = windowOpenCapture()
  server = documentsServer()
})

afterEach(() => {
  expect(tabs.calls).toEqual([])
  expect(server.writes()).toEqual([])
})

describe('opening a document from the documents tab', () => {
  it('opens the current and a previous document in one window each, and brings a window back instead of opening a second', async () => {
    const { wrapper } = await documentsMountTab(targetOf(SELECTIONS.sequence))
    await documentsFind(wrapper, 'documents-open').trigger('click')
    expect(documentsOpened()).toEqual([[documentsSequenceId, 'view']])
    await documentsFind(wrapper, 'documents-previous-open').trigger('click')
    expect(documentsOpened()).toEqual([[documentsSequenceId, 'view'], [documentsPreviousId, 'view']])
    await documentsFind(wrapper, 'documents-open').trigger('click')
    expect(documentsOpened()).toEqual([[documentsSequenceId, 'view'], [documentsPreviousId, 'view']])
  })

  it('opens a graph run result that is not the bound document', async () => {
    const selection: FlowGraphSelection = {
      ...SELECTIONS.graph,
      node: { ...SELECTIONS.graph.node, nodeRun: { status: 'completed', openedAt: null, finishedAt: null, resultDocId: 'flowgate.v02.0049.0008-TSR' } },
    }
    const { wrapper } = await documentsMountTab(targetOf(selection))
    await documentsFind(wrapper, 'documents-run-open').trigger('click')
    expect(documentsOpened()).toEqual([['flowgate.v02.0049.0008-TSR', 'view']])
  })

  it.each([
    ['conflict (read only)', SELECTIONS.conflict],
    ['graph revision view (read only)', { ...SELECTIONS.graph, graph: { ...SELECTIONS.graph.graph, viewMode: 'revision' as const } }],
    ['unassigned', SELECTIONS.unassigned],
  ])('%s: the open button stays enabled, since it only views', async (_label, selection) => {
    const { wrapper } = await documentsMountTab(targetOf(selection))
    const button = documentsFind(wrapper, 'documents-open')
    expect(button.attributes('disabled')).toBeUndefined()
    await button.trigger('click')
    expect(documentsOpened()).toEqual([[targetOf(selection).docId!, 'view']])
  })
})
