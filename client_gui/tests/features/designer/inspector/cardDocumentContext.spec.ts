import { describe, expect, it } from 'vitest'
import { cardDocumentContext } from '@/features/designer/inspector/openDocument'
import type { InspectorTarget } from '@/features/designer/inspector/inspectorTarget'

// The card coordinates an opener hands to the document window: taken from the target and the pressed line's slot at the time of
// the press; a line that shares a document resolves to its owner; nothing is guessed.

const target = (cardDocuments: object[], nodeId = 'gn_a', nodeType: string | null = 'document') =>
  ({ projectId: 'flowgate', flowId: 'flowgate.v02.0127', nodeId, nodeType, cardDocuments }) as unknown as InspectorTarget
const line = (slot: string, docId: string | null) => ({ slot, docId, docType: 'TS', title: 't', author: 'human', status: 'open', docReviewStatus: null })

describe('cardDocumentContext', () => {
  it('takes the Flow, the node and the slot from the target and the pressed line', () => {
    const card = target([line('requirement', 'flowgate.v02.0127.0001-R'), line('instruction', 'flowgate.v02.0127.0002-N')])
    expect(cardDocumentContext(card, 'flowgate.v02.0127.0002-N')).toEqual({
      projectId: 'flowgate',
      flowId: 'flowgate.v02.0127',
      nodeKey: 'gn_a',
      ownerSlot: 'instruction',
      openedDocId: 'flowgate.v02.0127.0002-N',
    })
    expect(cardDocumentContext(card, 'flowgate.v02.0127.0002-N', 'requirement')?.ownerSlot).toBe('requirement')
  })

  it('edits the test card scenario line, which shares the instruction document, through the instruction line', () => {
    const ts = 'flowgate.v02.0127.0030-TS'
    expect(cardDocumentContext(target([line('instruction', ts), line('scenario', ts)]), ts, 'scenario')?.ownerSlot).toBe('instruction')
    expect(cardDocumentContext(target([line('scenario', ts)]), ts)?.ownerSlot).toBe('scenario')
  })

  it('gives no context for no target, a node without a stored card, a tmp_ card or a document no line carries', () => {
    expect(cardDocumentContext(null, 'd')).toBeNull()
    expect(cardDocumentContext(target([line('instruction', 'd')], 'gn_a', null), 'd')).toBeNull()
    expect(cardDocumentContext(target([line('instruction', 'd')], 'tmp_1'), 'd')).toBeNull()
    expect(cardDocumentContext(target([line('instruction', 'd')]), 'other')).toBeNull()
  })
})
