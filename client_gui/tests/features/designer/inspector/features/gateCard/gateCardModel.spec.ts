import { describe, expect, it } from 'vitest'
import { gateActions, gateCardShape, gateCardSlots, gateFailureKey } from '@/features/designer/inspector/features/gateCard/gateCardModel'
import { NO_DOCUMENT, withFacts } from '@testkit/seed/features/designer/inspector/features/cardTargets'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const SEQUENCE_TR = targetOf(SELECTIONS.sequence)
const GATE = targetOf(SELECTIONS.graphGate)

describe('gate card rules', () => {
  it('gives a gate the result line without a document and shows the confirm action waiting for a running run', () => {
    expect(gateCardShape(GATE)).toBe('gate')
    expect(gateCardSlots(GATE)).toEqual([{ key: 'result', kind: 'result', id: null, empty: true, emptyKey: 'empty.before', state: null, focus: false, open: 'none' }])
    expect(gateActions(GATE)).toEqual({
      confirm: { visible: true, enabled: false, reason: 'reason.not_running' },
      reject: { visible: false, enabled: false, reason: null },
    })
  })

  it('lets a gate decide while it is open in a running run, and says why not for a stopped run, another turn, a decision in flight or a conflict', () => {
    const open = { status: 'running', nodes: [{ nodeKey: GATE.nodeId, status: 'open', gate: { can_decide: true } as never }] }
    expect(gateActions(GATE, open).confirm).toEqual({ visible: true, enabled: true, reason: null })
    expect(gateActions(GATE, open).reject.enabled).toBe(false)
    expect(gateActions(GATE, { ...open, status: 'stopped' }).confirm.reason).toBe('reason.not_running')
    expect(gateActions(GATE, { status: 'running', nodes: [{ nodeKey: GATE.nodeId, status: 'pending' }] }).confirm.reason).toBe('reason.not_open')
    expect(gateActions(GATE, { status: 'running', nodes: [] }).confirm.reason).toBe('reason.not_open')
    expect(gateActions(GATE, open, true).confirm.reason).toBe('reason.busy')
    expect(gateActions({ ...GATE, readOnly: 'conflict' }, open).confirm.reason).toBe('reason.read_only_conflict')
    // The revision view a run shows is the run's own view, so it does not stop the decision.
    expect(gateActions({ ...GATE, readOnly: 'revision' }, open).confirm.enabled).toBe(true)
  })

  it('names the reason of a refused gate decision by the server code, never the code itself', () => {
    const of = (code: string | null, status: number | null = 409, kind = 'conflict') => gateFailureKey({ kind, status, code })
    expect(of('run_not_running')).toBe('failure.not_running')
    expect(of('node_not_open')).toBe('failure.not_open')
    expect(of('run_policy_undecided')).toBe('failure.undecided')
    expect(of(null, 403, 'forbidden')).toBe('failure.forbidden')
    expect(of(null, null, 'network')).toBe('failure.network')
    expect(of('internal_error', 500, 'other')).toBe('failure.other')
  })

  it('gives an open-type document Node its one document line and a Node with nothing no line and no action', () => {
    const other = withFacts(SEQUENCE_TR, 'XX', { nodeType: null })
    expect(gateCardShape(other)).toBe('document')
    expect(gateCardSlots(other)[0]).toMatchObject({ key: 'document', id: SEQUENCE_TR.docId, open: 'enabled' })
    const none = withFacts(SEQUENCE_TR, null, { ...NO_DOCUMENT, nodeType: null })
    expect(gateCardShape(none)).toBe('none')
    expect(gateCardSlots(none)).toEqual([])
    expect(gateActions(none).confirm.visible).toBe(false)
  })

  it('gives a custom card instruction and report lines even before its documents are known', () => {
    const custom = withFacts(SEQUENCE_TR, null, { ...NO_DOCUMENT, nodeType: 'custom' })
    expect(gateCardShape(custom)).toBe('custom')
    expect(gateCardSlots(custom).map((line) => [line.key, line.empty, line.emptyKey])).toEqual([['instruction', true, null], ['report', true, 'empty.after_run']])
    expect(gateActions(custom).confirm.visible).toBe(false)
  })
})
