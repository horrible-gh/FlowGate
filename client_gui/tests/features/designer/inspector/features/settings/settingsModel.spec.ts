import { describe, expect, it } from 'vitest'
import {
  SETTINGS_OPERATION_CLASS,
  settingsAvailability,
  settingsBlockedBy,
  settingsChanged,
  settingsDraftOf,
  settingsDraftWith,
  settingsErrorKey,
  settingsFailureKey,
  settingsProviderOptions,
  settingsReviewCountKey,
  settingsReviewCountOptions,
  settingsRowFor,
  settingsRowPhase,
  settingsRowState,
  type SettingsInput,
  type SettingsRowFacts,
} from '@/features/designer/inspector/features/settings/settingsModel'
import messages from '@/features/ai/cardSettings/messages'
import { SELECTIONS, targetOf } from '@testkit/seed/features/designer/inspector/inspectorSelections'

const ROW: SettingsRowFacts = {
  itemId: 126,
  itemSeq: 6,
  type: 'T',
  label: '작업지시',
  status: 'pending',
  protected: false,
  providerId: 'aip_haiku',
  providerDisplayName: 'Claude Haiku',
  providerRegistered: true,
  reviewCount: 2,
  reviewerProviderId: 'aip_sonnet',
  reviewerProviderDisplayName: 'Claude Sonnet',
}

const BASE: SettingsInput = {
  ownership: 'v01',
  readOnly: null,
  groupDisposed: false,
  aiRunning: false,
  blocked: null,
  row: 'editable',
  reviewCount: 2,
  changed: true,
  busy: false,
}

type Cell = [visible: boolean, enabled: boolean, reason: string | null]
const cell = (item: { visible: boolean; enabled: boolean; reason: string | null }): Cell => [item.visible, item.enabled, item.reason]
const H: Cell = [false, false, null]
const ON: Cell = [true, true, null]
const off = (reason: string): Cell => [true, false, reason]

describe('settings model: availability table', () => {
  // [name, input change, provider, reviewCount, reviewer, save]
  it.each<[string, Partial<SettingsInput>, Cell, Cell, Cell, Cell]>([
    // Ownership kinds: the v0.1 Node settings exist on a v0.1 Flow only.
    ['a v01 row not started and changed offers every control', {}, ON, ON, ON, ON],
    ['a graph Flow shows no settings', { ownership: 'graph' }, H, H, H, H],
    ['an unassigned Flow shows no settings', { ownership: 'unassigned' }, H, H, H, H],
    ['a conflict Flow shows no settings', { ownership: 'conflict', readOnly: 'conflict' }, H, H, H, H],
    ['a card with no ownership shows no settings', { ownership: null }, H, H, H, H],
    // Read-only rows: graph / unassigned in a revision or draft, and conflict in a revision, are hidden, so no reason.
    ['a graph Flow in a revision shows no settings and no reason', { ownership: 'graph', readOnly: 'revision' }, H, H, H, H],
    ['a graph Flow in a draft shows no settings', { ownership: 'graph', readOnly: null }, H, H, H, H],
    ['an unassigned Flow in a revision shows no settings', { ownership: 'unassigned', readOnly: 'revision' }, H, H, H, H],
    ['an unassigned Flow in a draft shows no settings', { ownership: 'unassigned', readOnly: null }, H, H, H, H],
    ['a conflict Flow in a revision shows no settings', { ownership: 'conflict', readOnly: 'conflict' }, H, H, H, H],
    // The read-only reasons and their order, on the shown v0.1 settings.
    ['a read-only conflict on a v01 row gives the conflict reason', { readOnly: 'conflict' }, off('reason.read_only_conflict'), off('reason.read_only_conflict'), off('reason.read_only_conflict'), off('reason.read_only_conflict')],
    ['a read-only revision on a v01 row gives the revision reason', { readOnly: 'revision' }, off('reason.read_only_revision'), off('reason.read_only_revision'), off('reason.read_only_revision'), off('reason.read_only_revision')],
    ['a revision outranks a running AI', { readOnly: 'revision', aiRunning: true }, off('reason.read_only_revision'), off('reason.read_only_revision'), off('reason.read_only_revision'), off('reason.read_only_revision')],
    ['a revision outranks a disposed group', { readOnly: 'revision', groupDisposed: true }, off('reason.read_only_revision'), off('reason.read_only_revision'), off('reason.read_only_revision'), off('reason.read_only_revision')],
    ['a conflict outranks a disposed group and a running AI', { readOnly: 'conflict', groupDisposed: true, aiRunning: true }, off('reason.read_only_conflict'), off('reason.read_only_conflict'), off('reason.read_only_conflict'), off('reason.read_only_conflict')],
    // Common facts, then this feature's own.
    ['a disposed group gives the disposed reason', { groupDisposed: true }, off('reason.disposed'), off('reason.disposed'), off('reason.disposed'), off('reason.disposed')],
    ['a running AI gives the AI running reason', { aiRunning: true }, off('reason.ai_running'), off('reason.ai_running'), off('reason.ai_running'), off('reason.ai_running')],
    ['a disposed group outranks a running AI', { groupDisposed: true, aiRunning: true }, off('reason.disposed'), off('reason.disposed'), off('reason.disposed'), off('reason.disposed')],
    ['a write refused as disposed gives the disposed reason', { blocked: 'disposed' }, off('reason.disposed'), off('reason.disposed'), off('reason.disposed'), off('reason.disposed')],
    ['a write refused as running gives the AI running reason', { blocked: 'running' }, off('reason.ai_running'), off('reason.ai_running'), off('reason.ai_running'), off('reason.ai_running')],
    ['a running AI outranks a started row', { aiRunning: true, row: 'started' }, off('reason.ai_running'), off('reason.ai_running'), off('reason.ai_running'), off('reason.ai_running')],
    ['a started row gives the started reason', { row: 'started' }, off('reason.started'), off('reason.started'), off('reason.started'), off('reason.started')],
    ['a row missing from the read gives the no-row reason', { row: null }, off('reason.no_row'), off('reason.no_row'), off('reason.no_row'), off('reason.no_row')],
    ['a save in flight gives the busy reason', { busy: true }, off('reason.busy'), off('reason.busy'), off('reason.busy'), off('reason.busy')],
    ['a started row outranks a save in flight', { row: 'started', busy: true }, off('reason.started'), off('reason.started'), off('reason.started'), off('reason.started')],
    // The reviewer is off with no review; saving needs a change.
    ['a review count of zero turns the reviewer off', { reviewCount: 0 }, ON, ON, off('reason.review_off'), ON],
    ['a review count of -1 keeps the reviewer on', { reviewCount: -1 }, ON, ON, ON, ON],
    ['a review count of one keeps the reviewer on', { reviewCount: 1 }, ON, ON, ON, ON],
    ['nothing changed turns save off', { changed: false }, ON, ON, ON, off('reason.unchanged')],
    ['nothing changed with a review count of zero turns the reviewer and save off', { changed: false, reviewCount: 0 }, ON, ON, off('reason.review_off'), off('reason.unchanged')],
    ['a running AI outranks the review-off and unchanged reasons', { aiRunning: true, changed: false, reviewCount: 0 }, off('reason.ai_running'), off('reason.ai_running'), off('reason.ai_running'), off('reason.ai_running')],
  ])('%s', (_name, change, provider, reviewCount, reviewer, save) => {
    const result = settingsAvailability({ ...BASE, ...change })
    expect([cell(result.provider), cell(result.reviewCount), cell(result.reviewer), cell(result.save)]).toEqual([provider, reviewCount, reviewer, save])
    expect(cell(result.read)).toEqual(ON)
  })

  it('reading is a query; setting and saving are changes', () => {
    expect(SETTINGS_OPERATION_CLASS).toEqual({ read: 'query', provider: 'change', reviewCount: 'change', reviewer: 'change', save: 'change' })
  })

  it.each(['sequence', 'sequenceNoDocument', 'graph', 'graphGate', 'unassigned', 'conflict'] as const)(
    'the %s selection takes its read-only state and ownership from the target',
    (name) => {
      const target = targetOf(SELECTIONS[name])
      const result = settingsAvailability({ ...BASE, ownership: target.ownership, readOnly: target.readOnly })
      expect(result.save.visible).toBe(target.ownership === 'v01')
      if (target.ownership === 'v01') expect(result.save.enabled).toBe(target.readOnly === null)
    },
  )
})

describe('settings model: the row', () => {
  const rows: SettingsRowFacts[] = [
    { ...ROW, itemId: 124, itemSeq: 4, status: 'done', protected: true },
    { ...ROW, itemId: 125, itemSeq: 5, type: 'TR', status: 'pending', protected: true },
    ROW,
    { ...ROW, itemId: 127, itemSeq: 7, status: 'in_progress', protected: true },
  ]

  it.each<[string, { itemId: number } | null, number | null]>([
    ['a slot naming a started row finds that row', { itemId: 124 }, 124],
    ['a slot naming a protected pending report finds that row', { itemId: 125 }, 125],
    ['a slot naming a row not started finds that row', { itemId: 126 }, 126],
    ['a slot the read does not hold finds no row', { itemId: 9999 }, null],
    ['no slot (free document) finds no row', null, null],
  ])('%s', (_name, slot, itemId) => {
    expect(settingsRowFor(rows, slot)?.itemId ?? null).toBe(itemId)
  })

  it('no row is found before the rows are read', () => {
    expect(settingsRowFor(null, { itemId: 126 })).toBeNull()
  })

  it.each<[string, string, string]>([
    ['pending', 'pending', 'editable'],
    ['in_progress', 'in_progress', 'started'],
    ['done', 'done', 'started'],
    ['unknown status', 'archived', 'started'],
  ])('row state: %s -> %s', (_name, status, state) => {
    expect(settingsRowState({ status })).toBe(state)
  })

  it('a protected pending report row is editable because the server saves it in place', () => {
    expect(settingsRowState(rows[1])).toBe('editable')
  })

  // The server derives status from the result document:
  // none -> pending, approved -> done, anything else (running, in review, rejected) -> in_progress.
  it.each<[string, string]>([
    ['pending', 'pending'],
    ['in_progress', 'in_progress'],
    ['done', 'done'],
    ['archived', 'in_progress'],
  ])('the row status %s reads as phase %s, and only done reads as done', (status, phase) => {
    expect(settingsRowPhase({ status })).toBe(phase)
  })
})

describe('settings model: draft and choices', () => {
  const providers = [
    { id: 'aip_opus', name: 'Claude Opus' },
    { id: 'aip_sonnet', name: 'Claude Sonnet' },
  ]

  it('the draft starts as the row and nothing is changed', () => {
    const draft = settingsDraftOf(ROW)
    expect(draft).toEqual({ providerId: 'aip_haiku', providerDisplayName: 'Claude Haiku', reviewCount: 2, reviewerProviderId: 'aip_sonnet', reviewerProviderDisplayName: 'Claude Sonnet' })
    expect(settingsChanged(ROW, draft)).toBe(false)
    expect(settingsChanged(ROW, null)).toBe(false)
  })

  it.each<[string, 'provider' | 'reviewCount' | 'reviewer', string, Partial<ReturnType<typeof settingsDraftOf>>, boolean]>([
    ['choosing an offered run AI takes its name', 'provider', 'aip_opus', { providerId: 'aip_opus', providerDisplayName: 'Claude Opus' }, true],
    ['choosing the default run AI clears the name', 'provider', '', { providerId: null, providerDisplayName: null }, true],
    ['choosing the stored run AI again is not a change', 'provider', 'aip_haiku', { providerId: 'aip_haiku', providerDisplayName: 'Claude Haiku' }, false],
    ['a review count of -1 is a change', 'reviewCount', '-1', { reviewCount: -1 }, true],
    ['a review count of zero is a change', 'reviewCount', '0', { reviewCount: 0 }, true],
    ['a review count that is not a number keeps the draft', 'reviewCount', 'x', {}, false],
    ['choosing the default reviewer clears the reviewer', 'reviewer', '', { reviewerProviderId: null, reviewerProviderDisplayName: null }, true],
    ['choosing an offered reviewer AI takes its name', 'reviewer', 'aip_opus', { reviewerProviderId: 'aip_opus', reviewerProviderDisplayName: 'Claude Opus' }, true],
  ])('%s', (_name, field, value, expected, changed) => {
    const draft = settingsDraftWith(settingsDraftOf(ROW), field, value, providers)
    expect(draft).toEqual({ ...settingsDraftOf(ROW), ...expected })
    expect(settingsChanged(ROW, draft)).toBe(changed)
  })

  it('the AI options start with the default, then the offered AIs, and a stored AI no longer offered stays marked', () => {
    expect(settingsProviderOptions(providers, { id: 'aip_haiku', name: 'Claude Haiku' })).toEqual([
      { value: '', key: 'option.default', params: {}, label: null },
      { value: 'aip_opus', key: null, params: {}, label: 'Claude Opus' },
      { value: 'aip_sonnet', key: null, params: {}, label: 'Claude Sonnet' },
      { value: 'aip_haiku', key: 'option.missing', params: { name: 'Claude Haiku' }, label: null },
    ])
    expect(settingsProviderOptions(providers, { id: null, name: null }).map((option) => option.value)).toEqual(['', 'aip_opus', 'aip_sonnet'])
    expect(settingsProviderOptions(providers, { id: 'aip_sonnet', name: 'x' }).map((option) => option.value)).toEqual(['', 'aip_opus', 'aip_sonnet'])
    expect(settingsProviderOptions([], { id: 'aip_x', name: null })[1]).toEqual({ value: 'aip_x', key: 'option.missing', params: { name: 'aip_x' }, label: null })
  })

  it('the review count options are the server set, and a stored count outside it is kept and marked', () => {
    expect(settingsReviewCountOptions([-1, 0, 1, 2, 3, 4], 2).map((option) => [option.value, option.key])).toEqual([
      ['-1', 'count.until_pass'],
      ['0', 'count.none'],
      ['1', 'count.times'],
      ['2', 'count.times'],
      ['3', 'count.times'],
      ['4', 'count.times'],
    ])
    expect(settingsReviewCountOptions([-1, 0, 1, 2, 3], 7).at(-1)).toEqual({ value: '7', key: 'count.out_of_range', params: { n: 7 }, label: null })
    expect([-1, 0, 3].map(settingsReviewCountKey)).toEqual(['count.until_pass', 'count.none', 'count.times'])
  })
})

describe('settings model: refusals and keys', () => {
  it.each<[string, 'disposed' | 'running' | null]>([
    ['disposed', 'disposed'],
    ['running', 'running'],
    ['owner', null],
    ['stale', null],
    ['not_decided', null],
    ['invalid', null],
    ['forbidden', null],
    ['not_found', null],
    ['network', null],
    ['other', null],
  ])('refusal %s blocks as %s', (kind, blocked) => {
    expect(settingsBlockedBy(kind as Parameters<typeof settingsBlockedBy>[0])).toBe(blocked)
    expect(settingsFailureKey(kind as Parameters<typeof settingsFailureKey>[0])).toBe(`failure.${kind}`)
  })

  it.each([
    ['forbidden', 'error.forbidden'],
    ['not_found', 'error.not_found'],
    ['network', 'error.network'],
    ['not_decided', 'error.not_decided'],
    ['stale', 'error.other'],
    ['other', 'error.other'],
  ])('read error %s gives key %s', (kind, key) => {
    expect(settingsErrorKey(kind as Parameters<typeof settingsErrorKey>[0])).toBe(key)
  })

  it('every key the rules produce has a ko / en / ja string; no undecided item is worded', () => {
    const keys = [
      ...['read_only_conflict', 'read_only_revision', 'disposed', 'ai_running', 'no_row', 'started', 'busy', 'review_off', 'unchanged'].map((key) => `reason.${key}`),
      ...['disposed', 'running', 'owner', 'stale', 'not_decided', 'invalid', 'forbidden', 'not_found', 'network', 'other'].map((key) => `failure.${key}`),
      ...['not_decided', 'forbidden', 'not_found', 'network', 'other'].map((key) => `error.${key}`),
      'option.default', 'option.missing', 'count.until_pass', 'count.none', 'count.times', 'count.out_of_range',
    ]
    for (const locale of ['ko', 'en', 'ja'] as const) {
      for (const key of keys) {
        const value = key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages[locale])
        expect(typeof value, `${locale} ${key}`).toBe('string')
      }
    }
    // The v7 row's use / omit instruction and the RUN card's instruction AI are worded; a v0.1 step's off reason is no_place.
    for (const key of ['instruction.label', 'instruction.use', 'instruction.omit', 'instruction_ai.label', 'instruction_ai.hint', 'reason.no_place']) {
      for (const locale of ['ko', 'en', 'ja'] as const) {
        const value = key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages[locale])
        expect(typeof value, `${locale} ${key}`).toBe('string')
      }
    }
    const text = JSON.stringify(messages.ko)
    for (const word of ['재시작', '제한 시간', '검수 기준']) expect(text).not.toContain(word)
    // No save button, saved line, row title or running hop wording is left.
    for (const key of ['save', 'saved', 'hint', 'title', 'state', 'hop', 'no_slot', 'no_row', 'unconnected', 'policy']) {
      for (const locale of ['ko', 'en', 'ja'] as const) expect(messages[locale], `${locale} ${key}`).not.toHaveProperty(key)
    }
  })
})
