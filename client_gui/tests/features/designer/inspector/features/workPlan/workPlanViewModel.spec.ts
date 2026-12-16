import { describe, expect, it } from 'vitest'
import { toWorkPlanView } from '@/features/document'
import {
  WORK_PLAN_OPERATION_CLASS,
  workPlanAvailability,
  workPlanCards,
  workPlanErrorKey,
  workPlanProgress,
} from '@/features/designer/inspector/features/workPlan/workPlanModel'
import { INSPECTOR_CARD_KINDS, inspectorReadOnly } from '@/features/designer/inspector/inspectorTarget'
import { pairRows, stepRow, workPlanDocument } from '@testkit/seed/features/designer/inspector/features/workPlan/workPlanInspectorData'

const plan = (fields: Record<string, unknown> = {}, started?: readonly string[]) => toWorkPlanView(workPlanDocument(fields, started))

describe('workPlanCards', () => {
  it('gives one row per card in plan order: a pair is one card, providers by current name, review count, started', () => {
    expect(workPlanCards(plan({}, ['D#1', 'T#1']))).toEqual([
      { cardId: 'D#1', keys: ['D#1'], type: 'D', providers: ['Claude'], reviewCount: 0, locked: false, started: true },
      { cardId: 'D#2', keys: ['D#2'], type: 'D', providers: [], reviewCount: 0, locked: false, started: false },
      { cardId: 'T#1', keys: ['T#1', 'TR#1'], type: 'T', providers: ['Codex'], reviewCount: 1, locked: false, started: true },
      { cardId: 'T#2', keys: ['T#2', 'TR#2'], type: 'T', providers: ['Claude'], reviewCount: 0, locked: false, started: false },
    ])
  })

  it.each([
    ['different providers on a pair are both listed', pairRows('N', 'NR', 1).map((row, i) => ({ ...row, provider_id: i ? 'codex' : 'claude' })), ['Claude', 'Codex'], 0, false],
    ['the review count of the Step that asks for one', [pairRows('T', 'TR', 1)[0], { ...pairRows('T', 'TR', 1)[1], review_count: 2 }], [], 2, false],
    ['a server-assembled card', [stepRow('AC', 1, { locked: true, locked_reason: 'server_assembled', origin: 'system' })], [], 0, true],
    ['a pair with one assembled Step is not assembled', [pairRows('T', 'TR', 1)[0], { ...pairRows('T', 'TR', 1)[1], locked: true }], [], 0, false],
  ])('%s', (_name, steps, providers, reviewCount, locked) => {
    const [card] = workPlanCards(plan({ steps }, []))
    expect(card).toMatchObject({ providers, reviewCount, locked, started: false })
  })

  it('counts a card as started when any of its Steps did, so a half-marked pair still started', () => {
    const view = plan({ steps: pairRows('T', 'TR', 1) }, [])
    const halfStarted = { ...view, steps: [{ ...view.steps[0], started: true }, view.steps[1]] }
    expect(workPlanCards(halfStarted)[0].started).toBe(true)
    expect(workPlanProgress(halfStarted)).toEqual({ cards: 1, started: 1, steps: 2 })
  })

  it('keeps the order of the first Step of each card, also when a result Step comes later', () => {
    const [t1, tr1] = pairRows('T', 'TR', 1)
    const cards = workPlanCards(plan({ steps: [t1, stepRow('D', 1), tr1] }, []))
    expect(cards.map((card) => card.keys)).toEqual([['T#1', 'TR#1'], ['D#1']])
  })

  it('gives no rows without a view or without Steps', () => {
    expect(workPlanCards(null)).toEqual([])
    expect(workPlanCards(plan({ steps: [] }))).toEqual([])
  })
})

describe('workPlanProgress', () => {
  it.each<[string, readonly string[], number]>([
    ['nothing started', [], 0],
    ['one single card', ['D#1'], 1],
    ['a pair counts once', ['D#1', 'T#1'], 2],
    ['every card', ['D#1', 'D#2', 'T#1', 'T#2'], 4],
  ])('tallies %s', (_name, started, count) => {
    expect(workPlanProgress(plan({}, started))).toEqual({ cards: 4, started: count, steps: 6 })
  })

  it('tallies zero without a view', () => {
    expect(workPlanProgress(null)).toEqual({ cards: 0, started: 0, steps: 0 })
  })
})

describe('workPlanAvailability', () => {
  const OPEN = { visible: true, enabled: true, reason: null }
  const ownerships = ['v01', 'graph', 'unassigned', 'conflict'] as const
  const views = ['revision', 'draft', null] as const

  it('classes both operations as queries, so the section changes nothing', () => {
    expect(WORK_PLAN_OPERATION_CLASS).toEqual({ read: 'query', open: 'query' })
  })

  // The registration decides the card kind (plan only); the Model never disables a query.
  it.each(INSPECTOR_CARD_KINDS.flatMap((kind) => ownerships.map((ownership) => [kind, ownership] as const)))(
    '%s card × %s Flow: read and ↗ Open open',
    (_kind, ownership) => {
      const readOnly = inspectorReadOnly(ownership, ownership === 'graph' ? 'draft' : null)
      expect(workPlanAvailability({ readOnly, hasDocument: true })).toEqual({ read: OPEN, open: OPEN })
    },
  )

  // A Model with no change operation keeps one row where every operation stays enabled in a read-only view.
  it.each(ownerships.flatMap((ownership) => views.map((view) => [ownership, view] as const)))(
    'read-only rows: %s × view %s — every operation enabled, no reason',
    (ownership, view) => {
      const readOnly = inspectorReadOnly(ownership, view)
      expect(workPlanAvailability({ readOnly, hasDocument: true })).toEqual({ read: OPEN, open: OPEN })
    },
  )

  it('keeps open enabled for a Graph revision view and for a conflict', () => {
    expect(inspectorReadOnly('graph', 'revision')).toBe('revision')
    expect(workPlanAvailability({ readOnly: 'revision', hasDocument: true }).open).toEqual(OPEN)
    expect(workPlanAvailability({ readOnly: 'conflict', hasDocument: true }).open).toEqual(OPEN)
  })

  it('draws nothing without a document', () => {
    const hidden = { visible: false, enabled: false, reason: null }
    expect(workPlanAvailability({ readOnly: null, hasDocument: false })).toEqual({ read: hidden, open: hidden })
  })
})

describe('workPlanErrorKey', () => {
  it.each([
    ['unreadable', 'error.unreadable'],
    ['invalid', 'error.invalid'],
    ['forbidden', 'error.forbidden'],
    ['not_found', 'error.not_found'],
    ['network', 'error.network'],
    ['other', 'error.other'],
    ['conflict', 'error.other'],
  ])('maps a failed read of kind %s to %s', (kind, key) => {
    expect(workPlanErrorKey(kind)).toBe(key)
  })
})
