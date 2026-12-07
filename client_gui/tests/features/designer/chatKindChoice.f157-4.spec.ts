import { beforeEach, describe, expect, it, vi } from 'vitest'

// flowgate.v02test.0157 F157-4: the host of the chat's card kind choice row. It shows the row by the Inspector badge's
// rule (kindSwitchModel.kindSwitchAvailability) and switches with the same PATCH root-type call, reading the Canvas again.
const document = vi.hoisted(() => ({
  kindSwitchPreviewRead: vi.fn(),
  reviewActivityRead: vi.fn(),
  kindSwitchConvert: vi.fn(),
}))

vi.mock('@/features/document', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/features/document')>()
  return { ...actual, ...document }
})

import type { KindSwitchPreview, KindSwitchPreviewJudgement } from '@/features/document'
import {
  chatKindChoiceGate,
  useChatKindChoice,
  type ChatKindChoiceFlow,
} from '@/features/designer/inspector/features/kindSwitch/useChatKindChoice'

const DOC = 'p.m.0157.0002-R'
const FLOW = 'p.m.0157'

function preview(typeCode: string | null, options: { disposed?: boolean; conversion?: KindSwitchPreviewJudgement | null } = {}): KindSwitchPreview {
  return {
    record: {
      docId: DOC, projectId: 'p', groupId: FLOW, typeCode, seq: 2, title: '요구사항', status: 'draft', docReviewStatus: null,
      revisionNo: 1, rejectionReason: null, supersededBy: null, updatedAt: null,
    },
    groupDisposed: options.disposed === true,
    conversion: options.conversion ?? null,
    convertedFrom: null,
    liveRootDocId: null,
  }
}

const refusedBy = (code: string): KindSwitchPreviewJudgement => ({
  targetType: 'B', decision: 'refused', mode: null,
  refusal: { code, reason: null, mode: null, targetDocId: null, liveRootDocId: null },
  newDocId: null, newDocExact: false, childCount: 0, chained: false, liveRootDocId: null,
})

const unassigned: ChatKindChoiceFlow = { ownership: 'unassigned', viewMode: 'draft', archived: false }

describe('chatKindChoiceGate (the badge\'s rule)', () => {
  it('shows the row on a requirement / bug root of an unassigned Flow, nothing running', () => {
    expect(chatKindChoiceGate(preview('R'), unassigned, { active: false })).toEqual({ shown: true, kind: 'R' })
    expect(chatKindChoiceGate(preview('B'), unassigned, null)).toEqual({ shown: true, kind: 'B' })
  })

  it('hides it on a confirmed Flow (Graph / v0.1), a read only view, a disposed group or while an AI runs', () => {
    expect(chatKindChoiceGate(preview('R'), { ...unassigned, ownership: 'graph', viewMode: 'revision' }, null).shown).toBe(false)
    expect(chatKindChoiceGate(preview('R'), { ...unassigned, ownership: 'v01' }, null).shown).toBe(false)
    expect(chatKindChoiceGate(preview('R'), { ...unassigned, ownership: 'conflict' }, null).shown).toBe(false)
    expect(chatKindChoiceGate(preview('R'), { ...unassigned, viewMode: 'revision' }, null).shown).toBe(false)
    expect(chatKindChoiceGate(preview('R'), { ...unassigned, archived: true }, null).shown).toBe(false)
    expect(chatKindChoiceGate(preview('R', { disposed: true }), unassigned, null).shown).toBe(false)
    expect(chatKindChoiceGate(preview('R'), unassigned, { active: true }).shown).toBe(false)
  })

  it('hides it when the server judged the switch refused, and on a Flow the Canvas has not read or another kind', () => {
    expect(chatKindChoiceGate(preview('R', { conversion: refusedBy('decision_taken') }), unassigned, null).shown).toBe(false)
    expect(chatKindChoiceGate(preview('R'), null, null)).toEqual({ shown: false, kind: 'R' })
    expect(chatKindChoiceGate(preview('T'), unassigned, null)).toEqual({ shown: false, kind: null })
  })
})

describe('useChatKindChoice', () => {
  const flow = vi.fn((_flowId: string): ChatKindChoiceFlow | null => unassigned)
  const refresh = vi.fn()

  beforeEach(() => {
    document.kindSwitchPreviewRead.mockReset()
    document.reviewActivityRead.mockReset()
    document.kindSwitchConvert.mockReset()
    flow.mockClear()
    refresh.mockReset()
    document.kindSwitchPreviewRead.mockResolvedValue(preview('R'))
    document.reviewActivityRead.mockResolvedValue({ active: false, runId: null, status: null, docRef: null, actionScope: null, mutationLocked: false })
  })

  it('reads the document and the group activity, and the Flow from the open Canvas', async () => {
    const host = useChatKindChoice({ flow, refresh })
    await expect(host.gate(DOC)).resolves.toEqual({ shown: true, kind: 'R' })
    expect(document.kindSwitchPreviewRead).toHaveBeenCalledWith(DOC)
    expect(document.reviewActivityRead).toHaveBeenCalledWith(FLOW)
    expect(flow).toHaveBeenCalledWith(FLOW)
    document.kindSwitchPreviewRead.mockRejectedValueOnce(new Error('404'))
    await expect(host.gate(DOC)).resolves.toEqual({ shown: false, kind: null })
  })

  it('switches with root-type and reads the Canvas again with the switch\'s id', async () => {
    document.kindSwitchConvert.mockResolvedValue({ document: { ...preview('B').record, docId: 'p.m.0157.0002-B', typeCode: 'B' }, previousDocId: DOC, renamed: true, conversion: null })
    const host = useChatKindChoice({ flow, refresh })
    await expect(host.change(DOC, 'B')).resolves.toEqual({ ok: true })
    const [docId, kind, originClientId] = document.kindSwitchConvert.mock.calls[0]
    expect([docId, kind]).toEqual([DOC, 'B'])
    expect(refresh).toHaveBeenCalledWith(FLOW, originClientId)
  })

  it('answers the server\'s code of a refusal (the Canvas read again when the Flow moved)', async () => {
    const host = useChatKindChoice({ flow, refresh })
    await host.gate(DOC)
    document.kindSwitchConvert.mockRejectedValue({ response: { status: 409, data: { error: 'flow_owned_by_graph' } } })
    await expect(host.change(DOC, 'B')).resolves.toEqual({ ok: false, code: 'flow_owned_by_graph' })
    expect(refresh).toHaveBeenCalledWith(FLOW)
  })
})
