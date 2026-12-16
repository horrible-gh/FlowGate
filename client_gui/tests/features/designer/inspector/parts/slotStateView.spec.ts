import { describe, expect, it } from 'vitest'
import {
  SLOT_ALWAYS_FILLED_TYPES,
  SLOT_WRITABLE_SLOTS,
  slotFill,
  slotLineCard,
  slotStateView,
} from '@/features/designer/inspector/parts/slotStateView'

describe('slot rules', () => {
  it('slotFill: no document is missing, no body is blank, else filled; M and WP are never blank; an unsent body flag is filled', () => {
    expect(slotFill(null)).toBe('missing')
    expect(slotFill({ slot: 'report', docType: 'TR', docId: null, hasBody: false })).toBe('missing')
    expect(slotFill({ slot: 'report', docType: 'TR', docId: 'd', hasBody: false })).toBe('blank')
    expect(slotFill({ slot: 'report', docType: 'TR', docId: 'd', hasBody: true })).toBe('filled')
    expect(slotFill({ slot: 'report', docType: 'TR', docId: 'd' })).toBe('filled')
    expect(SLOT_ALWAYS_FILLED_TYPES).toEqual(['M', 'WP'])
    expect(slotFill({ slot: 'plan', docType: 'WP', docId: 'd', hasBody: false })).toBe('filled')
    expect(slotFill({ slot: 'deploy', docType: 'm', docId: 'd', hasBody: false })).toBe('filled')
  })

  it('slotLineCard: write on a missing writable line of a changeable card; blank, history and AI call on the line of its document', () => {
    const changeable = { changeable: true, running: () => false }
    expect(SLOT_WRITABLE_SLOTS).toEqual(['requirement', 'delegation', 'plan', 'deploy', 'instruction', 'report'])
    expect(slotLineCard({ id: null, empty: true }, { slot: 'report', docType: 'TR', docId: null }, changeable)).toEqual({
      cardSlot: 'report',
      blank: false,
      historyCount: null,
      historyDetail: null,
      actions: [{ key: 'write', state: 'enabled' }],
    })
    // The scenario line shares the instruction document: no write action of its own.
    expect(slotLineCard({ id: null, empty: true }, { slot: 'scenario', docType: 'TS', docId: null }, changeable).actions).toEqual([])
    expect(slotLineCard({ id: null, empty: true }, { slot: 'report', docType: 'TR', docId: null }, { ...changeable, changeable: false }).actions).toEqual([])
    expect(
      slotLineCard({ id: 'd', empty: false }, { slot: 'report', docType: 'TR', docId: 'd', hasBody: false, reviewCount: 2, rejectionCount: 1, historyCount: 3 }, changeable),
    ).toEqual({ cardSlot: 'report', blank: true, historyCount: 3, historyDetail: { reviews: 2, rejections: 1 }, actions: [{ key: 'ai_invoke', state: 'enabled' }] })
    expect(slotLineCard({ id: 'd', empty: false }, { slot: 'report', docType: 'TR', docId: 'd' }, { changeable: true, running: (id) => id === 'd' }).actions).toEqual([
      { key: 'ai_invoke', state: 'running' },
    ])
    // A row showing another document than the card line's, and a row without a card line, get nothing.
    expect(slotLineCard({ id: 'other', empty: false }, { slot: 'report', docType: 'TR', docId: 'd' }, changeable).actions).toEqual([])
    expect(slotLineCard({ id: 'd', empty: false }, undefined, changeable)).toEqual({ cardSlot: null, blank: false, historyCount: null, historyDetail: null, actions: [] })
  })

  it('slotStateView: a blank line draws no badge but its words, also as its hover text; an empty line still wins', () => {
    expect(slotStateView({ label: '검수 대기', tone: 'warning' }, false, null, '본문 비어 있음')).toEqual({ kind: 'blank', tone: 'none', text: '본문 비어 있음', title: '본문 비어 있음', quiet: false })
    expect(slotStateView(null, true, '문서 없음', '비어 있음')).toMatchObject({ kind: 'empty', text: '문서 없음' })
    expect(slotStateView({ label: '검수 대기', tone: 'warning' }, false, null, null)).toMatchObject({ kind: 'badge' })
  })
})
