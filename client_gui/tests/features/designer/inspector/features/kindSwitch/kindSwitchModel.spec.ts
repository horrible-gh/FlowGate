import { describe, expect, it } from 'vitest'
import {
  KIND_SWITCH_OPERATIONS,
  KIND_SWITCH_OPERATION_CLASS,
  kindSwitchAvailability,
  kindSwitchFailureKey,
  kindSwitchRefreshesFlow,
  kindSwitchTarget,
  kindSwitchWaits,
  type KindSwitchFailureKind,
  type KindSwitchInput,
} from '@/features/designer/inspector/features/kindSwitch/kindSwitchModel'
import { INSPECTOR_CARD_DOC_TYPES, INSPECTOR_CARD_KINDS, type InspectorCardKind } from '@/features/designer/inspector/inspectorTarget'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const BASE: KindSwitchInput = {
  cardKind: 'requirement',
  docType: 'R',
  hasDocument: true,
  ownership: 'unassigned',
  readOnly: null,
  aiRunning: false,
  groupDisposed: false,
  busy: false,
}

const at = (fields: Partial<KindSwitchInput>) => kindSwitchAvailability({ ...BASE, ...fields }).switch

const HIDDEN = { visible: false, enabled: false, reason: null }
const ON = { visible: true, enabled: true, reason: null }
const OFF = (reason: string) => ({ visible: true, enabled: false, reason })

describe('the switch is a change operation', () => {
  it('has one operation, classed as change', () => {
    expect(KIND_SWITCH_OPERATIONS).toEqual(['switch'])
    expect(KIND_SWITCH_OPERATION_CLASS).toEqual({ switch: 'change' })
  })
})

describe('shown on the requirement or bug root of an unassigned or a Graph Flow', () => {
  const ownershipRows: readonly [string, string | null, string, object][] = [
    ['unassigned R', 'unassigned', 'R', ON],
    ['unassigned B', 'unassigned', 'B', ON],
    ['sequence R (the converter always refuses a sequence)', 'v01', 'R', HIDDEN],
    ['sequence B', 'v01', 'B', HIDDEN],
    ['graph R (a confirmed or running Flow)', 'graph', 'R', ON],
    ['graph B', 'graph', 'B', ON],
    ['conflict R', 'conflict', 'R', HIDDEN],
    ['no ownership', null, 'R', HIDDEN],
    ['an unknown ownership key', 'future_engine', 'R', HIDDEN],
  ]
  it.each(ownershipRows)('shows or hides the switch for %s', (_label, ownership, docType, expected) => {
    expect(at({ ownership, docType })).toEqual(expected)
  })

  const cardRows = INSPECTOR_CARD_KINDS.filter((kind) => kind !== 'requirement').flatMap((cardKind) => {
    const types = cardKind === 'other' ? ['M', null] : INSPECTOR_CARD_DOC_TYPES[cardKind as Exclude<InspectorCardKind, 'other'>]
    return types.map((docType) => [cardKind, docType] as const)
  })
  it.each(cardRows)('a %s card (%s) has no switch', (cardKind, docType) => {
    expect(at({ cardKind, docType })).toEqual(HIDDEN)
    expect(at({ cardKind, docType, ownership: 'graph' })).toEqual(HIDDEN)
  })

  it('hides the switch of a document the server judges not to be the start card', () => {
    expect(at({ ownership: 'graph', refusal: 'invalid' })).toEqual(HIDDEN)
  })

  it.each([
    ['no document bound (a Graph node before its run)', { hasDocument: false }],
    ['a requirement card without an R / B type', { docType: null }],
    ['a requirement card of another type', { docType: 'X' }],
  ] as const)('%s -> hidden', (_label, fields) => {
    expect(at(fields)).toEqual(HIDDEN)
  })

  it('reads the type case- and space-insensitively', () => {
    expect(at({ docType: ' b ' })).toEqual(ON)
  })
})

describe('read-only required rows', () => {
  it.each([
    // A revision view is open while it shows the Flow's latest revision, and locked on a past one.
    ['graph × latest revision view', { ownership: 'graph', readOnly: 'revision', viewsLatest: true }, ON],
    ['graph × past revision view', { ownership: 'graph', readOnly: 'revision', viewsLatest: false }, OFF('reason.read_only_revision')],
    ['graph × revision not known to be the latest', { ownership: 'graph', readOnly: 'revision' }, OFF('reason.read_only_revision')],
    ['graph × draft (readOnly null)', { ownership: 'graph', readOnly: null, viewsLatest: true }, ON],
    ['graph × archived, latest revision', { ownership: 'graph', readOnly: 'archived', viewsLatest: true }, OFF('reason.read_only_archived')],
    ['conflict (readOnly conflict)', { ownership: 'conflict', readOnly: 'conflict' }, HIDDEN],
    ['conflict × revision', { ownership: 'conflict', readOnly: 'conflict' }, HIDDEN],
    // Where the switch is shown, a read-only view disables it with the shared reason keys.
    ['unassigned × revision view', { readOnly: 'revision' }, OFF('reason.read_only_revision')],
    ['unassigned × conflict reason (as given)', { readOnly: 'conflict' }, OFF('reason.read_only_conflict')],
    ['unassigned × draft view', { readOnly: null }, ON],
  ] as const)('gives the read-only row %s its availability', (_label, fields, expected) => {
    expect(at(fields)).toEqual(expected)
  })
})

describe('one disabled reason, in a fixed order', () => {
  it.each([
    ['disposed', { groupDisposed: true }, 'reason.disposed'],
    ['AI running', { aiRunning: true }, 'reason.ai_running'],
    ['a switch in flight', { busy: true }, 'reason.busy'],
    ['conflict before everything', { readOnly: 'conflict', groupDisposed: true, aiRunning: true, busy: true }, 'reason.read_only_conflict'],
    ['revision before disposed', { readOnly: 'revision', groupDisposed: true, aiRunning: true }, 'reason.read_only_revision'],
    ['revision before AI running', { readOnly: 'revision', aiRunning: true }, 'reason.read_only_revision'],
    ['disposed before AI running', { groupDisposed: true, aiRunning: true, busy: true }, 'reason.disposed'],
    ['AI running before busy', { aiRunning: true, busy: true }, 'reason.ai_running'],
  ] as const)('gives the single reason of the row %s', (_label, fields, reason) => {
    expect(at(fields)).toEqual(OFF(reason))
  })

  it('never gives a hidden switch a reason', () => {
    expect(at({ ownership: 'v01', groupDisposed: true, aiRunning: true, busy: true })).toEqual(HIDDEN)
  })

  it('puts a judged refusal last, after the existing reasons', () => {
    const input = (refusal: KindSwitchFailureKind | null): KindSwitchInput => ({ ...BASE, refusal })
    expect(kindSwitchAvailability(input('superseded')).switch).toEqual({ visible: true, enabled: false, reason: 'failure.superseded' })
    expect(kindSwitchAvailability({ ...input('superseded'), groupDisposed: true }).switch.reason).toBe('reason.disposed')
    expect(kindSwitchAvailability(input(null)).switch).toEqual({ visible: true, enabled: true, reason: null })
  })

  it.each(['running', 'test_running', 'merging', 'question_open'] as const)('locks a confirmed Flow while the server judges %s', (refusal) => {
    expect(at({ ownership: 'graph', readOnly: 'revision', viewsLatest: true, refusal })).toEqual(OFF(`failure.${refusal}`))
  })
})

describe('the shared selections as targets', () => {
  it.each([
    ['unassigned R root', 'unassigned', ON],
    ['sequence TR', 'sequence', HIDDEN],
    ['sequence slot without a document', 'sequenceNoDocument', HIDDEN],
    ['graph TS', 'graph', HIDDEN],
    ['graph gate', 'graphGate', HIDDEN],
    ['conflict D', 'conflict', HIDDEN],
  ] as const)('gives the shared selection %s its availability', (_label, key, expected) => {
    const target = targetOf(SELECTIONS[key])
    expect(
      kindSwitchAvailability({
        cardKind: target.cardKind,
        docType: target.docType,
        hasDocument: !!target.docId,
        ownership: target.ownership,
        readOnly: target.readOnly,
        aiRunning: false,
        groupDisposed: false,
        busy: false,
      }).switch,
    ).toEqual(expected)
  })
})

describe('the kind a root switches to', () => {
  it.each([
    ['R', 'B'],
    ['B', 'R'],
    ['r', 'B'],
    [' B ', 'R'],
    ['N', null],
    ['', null],
    [null, null],
    [undefined, null],
  ] as const)('%s -> %s', (from, to) => {
    expect(kindSwitchTarget(from)).toBe(to)
  })
})

const FAILURES: readonly KindSwitchFailureKind[] = [
  'graph', 'ownership_conflict', 'decided', 'children', 'collision', 'disposed', 'running', 'test_running', 'merging', 'question_open',
  'conflict', 'invalid', 'forbidden', 'not_found', 'network', 'other',
]

describe('refusals', () => {
  it.each(FAILURES)('gives %s the message key failure.<kind>', (kind) => {
    expect(kindSwitchFailureKey(kind)).toBe(`failure.${kind}`)
  })

  it.each([
    ['graph', true],
    ['ownership_conflict', true],
    ['decided', true],
    ['children', true],
    ['collision', true],
    ['conflict', true],
    ['not_found', true],
    ['disposed', false],
    ['running', false],
    ['test_running', false],
    ['merging', false],
    ['question_open', false],
    ['invalid', false],
    ['forbidden', false],
    ['network', false],
    ['other', false],
  ] as const)('%s reads the Canvas again: %s', (kind, refresh) => {
    expect(kindSwitchRefreshesFlow(kind)).toBe(refresh)
  })

  it('tells the refusals that hold only while work goes on from the others', () => {
    expect(FAILURES.filter(kindSwitchWaits)).toEqual(['running', 'test_running', 'merging', 'question_open'])
  })

  it('reads the Canvas again for a superseded root only among the body, identity and attachment refusals', () => {
    expect(kindSwitchRefreshesFlow('superseded')).toBe(true)
    for (const kind of ['body_unreadable', 'identity_unsafe', 'attachment'] as const) expect(kindSwitchRefreshesFlow(kind)).toBe(false)
  })
})
