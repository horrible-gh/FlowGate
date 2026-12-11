import { afterEach, describe, expect, it } from 'vitest'
import type { FlowGraph, FlowGraphNode } from '@/features/designer/center/graph/flowGraph'
import { toInspectorTarget } from '@/features/designer/inspector/inspectorTarget'
import { openCardLineAction } from '@/features/designer/inspector/openDocument'
import { closeAllDocumentWindows, documentAiWindowList, slotWriteWindowList } from '@/features/documentWindow'
import { apiFake } from '@testkit/network/apiFake'
import { settle } from '@testkit/time/settle'

// A row action of a card line opens the write window of the line or the AI call window of its document. Both windows get the
// line's name and the key that name was made from, and stay keyed by the slot or the document, never by the key.

const KEY = 'gui.inspector.taskCard.slot.report'
const REPORT_ID = 'p.m.1.0002-TR'

const cardNode = (id: string): FlowGraphNode => ({
  id,
  kind: 'task',
  title: '카드 제목',
  docType: 'T',
  x: 0,
  y: 0,
  definition: { nodeType: 'document', docType: 'T', paletteItemId: null, label: '카드 제목', assignee: null, rootBound: false },
  cardDocuments: [{
    slot: 'report',
    docType: 'TR',
    author: 'run',
    docId: REPORT_ID,
    title: '레포트 원제목',
    status: null,
    docReviewStatus: null,
  }],
})

const targetOf = (id = 'gn_card') => toInspectorTarget({
  projectId: 'p',
  graph: { flowId: 'p.m.1', nodes: [cardNode(id)], edges: [], ownership: 'graph', viewMode: 'draft', draft: { version: 1 } } as FlowGraph,
  node: cardNode(id),
})!

const line = { name: '레포트', nameKey: KEY, cardSlot: 'report', id: REPORT_ID }

describe('openCardLineAction', () => {
  afterEach(() => closeAllDocumentWindows())

  it('opens one write window for the slot and hands it the name and its key', () => {
    openCardLineAction(targetOf(), line, 'write', null)

    expect(slotWriteWindowList()).toHaveLength(1)
    expect(slotWriteWindowList()[0]!.request).toMatchObject({
      flowId: 'p.m.1',
      projectId: 'p',
      nodeKey: 'gn_card',
      slot: 'report',
      docType: 'TR',
      name: '레포트',
      nameKey: KEY,
      cardTitle: '카드 제목',
    })
  })

  it('brings the same write window back with the newest request when the line has no key', () => {
    openCardLineAction(targetOf(), line, 'write', null)
    openCardLineAction(targetOf(), { ...line, nameKey: null }, 'write', null)

    expect(slotWriteWindowList()).toHaveLength(1)
    expect(slotWriteWindowList()[0]!.request).toMatchObject({ name: '레포트', nameKey: null, slot: 'report' })
  })

  it('opens the AI call window of the document with the name, its key and the document title', async () => {
    apiFake.on('GET /api/v1/ai-invoke/active', apiFake.ok({ active: false }))

    openCardLineAction(targetOf(), line, 'ai_invoke', null)
    await settle()

    expect(documentAiWindowList()).toHaveLength(1)
    expect(documentAiWindowList()[0]!.request).toMatchObject({
      docId: REPORT_ID,
      groupId: 'p.m.1',
      projectId: 'p',
      name: '레포트',
      nameKey: KEY,
      title: '레포트 원제목',
    })
    expect(slotWriteWindowList()).toHaveLength(0)
  })

  it.each([
    ['a write on a line without a slot', { ...line, cardSlot: null }, 'write', 'gn_card'],
    ['an AI call on a line without a document', { ...line, id: null }, 'ai_invoke', 'gn_card'],
    ['a write on a card that is not stored yet', line, 'write', 'tmp_card'],
    ['an action it does not know', line, 'upload', 'gn_card'],
  ])('opens nothing for %s', async (_name, pressed, action, nodeId) => {
    openCardLineAction(targetOf(nodeId), pressed, action, null)
    await settle()

    expect(slotWriteWindowList()).toHaveLength(0)
    expect(documentAiWindowList()).toHaveLength(0)
    expect(apiFake.sequence()).toEqual([])
  })
})
