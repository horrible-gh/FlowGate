import { beforeAll, describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import messages from '@/features/designer/inspector/features/cardMemo/messages'
import {
  CARD_MEMO_BODY_MAX,
  CARD_MEMO_FAILURE_KEYS,
  CARD_MEMO_TITLE_MAX,
  CARD_MEMO_TITLE_PREVIEW_MAX,
  cardMemoBodyProblem,
  cardMemoChanges,
  cardMemoDraftOf,
  cardMemoFailure,
  cardMemoLength,
  cardMemoLockedReason,
  cardMemoTitlePreview,
  cardMemoTitleProblem,
} from '@/features/designer/inspector/features/cardMemo/cardMemoModel'
import { installInspectorFeatureMessages } from '@testkit/seed/features/designer/inspector/inspectorSelections'

/** A character beyond the BMP: one code point, two UTF-16 units. */
const EMOJI = '\u{1F600}'

beforeAll(() => {
  installInspectorFeatureMessages()
})

describe('the card memo rules', () => {
  it('the title: 1..200 characters on one line (trimmed); the body ≤ 20000', () => {
    expect([CARD_MEMO_TITLE_MAX, CARD_MEMO_BODY_MAX]).toEqual([200, 20000])
    expect(cardMemoTitleProblem('  ')).toBe('required')
    expect(cardMemoTitleProblem(' 배경 ')).toBeNull()
    expect(cardMemoTitleProblem('a'.repeat(200))).toBeNull()
    expect(cardMemoTitleProblem('a'.repeat(201))).toBe('too_long')
    expect(cardMemoTitleProblem('두\n줄')).toBe('invalid_text')
    expect(cardMemoTitleProblem('탭\t')).toBeNull()
    expect(cardMemoTitleProblem('탭\t문자')).toBe('invalid_text')
    expect(cardMemoBodyProblem('a'.repeat(20000))).toBeNull()
    expect(cardMemoBodyProblem('a'.repeat(20001))).toBe('too_long')
  })

  it('lengths are Unicode code points as the server counts them (Python len), not UTF-16 units', () => {
    expect(cardMemoLength(`${EMOJI}a`)).toBe(2)
    expect(cardMemoLength('한글')).toBe(2)
    expect(cardMemoLength('\uD800')).toBe(1)
    expect(cardMemoTitleProblem(EMOJI.repeat(101))).toBeNull()
    expect(cardMemoTitleProblem(EMOJI.repeat(200))).toBeNull()
    expect(cardMemoTitleProblem(EMOJI.repeat(201))).toBe('too_long')
    expect(cardMemoBodyProblem(EMOJI.repeat(20000))).toBeNull()
    expect(cardMemoBodyProblem(EMOJI.repeat(20001))).toBe('too_long')
  })

  it('a new memo starts with the AI-reference toggle off; a change sends the changed fields only', () => {
    expect(cardMemoDraftOf(null)).toEqual({ title: '', body: '', aiRef: false })
    const shown = { memoId: 'm1', title: '배경', body: '본문', aiRef: false }
    expect(cardMemoChanges(shown, { title: '배경 ', body: '본문', aiRef: false })).toBeNull()
    expect(cardMemoChanges(shown, { title: '배경', body: '본문', aiRef: true })).toEqual({ aiRef: true })
    expect(cardMemoChanges(shown, { title: ' 새 제목 ', body: '새 본문', aiRef: false })).toEqual({ title: '새 제목', body: '새 본문' })
  })

  it('refusals by code and 422 field; the server message is kept when it says more', () => {
    const error = (fields: Record<string, unknown>) => ({ code: null, status: null, network: false, message: '', field: null, reason: null, ...fields })
    expect(cardMemoFailure(error({ code: 'invalid_request', status: 422, field: 'title', reason: 'too_long', message: '200자 초과' }))).toEqual({
      field: 'title',
      key: 'field.title.too_long',
      message: '200자 초과',
      reread: false,
    })
    expect(cardMemoFailure(error({ code: 'invalid_request', status: 422, field: 'ai_ref', reason: 'not_a_bool' }))).toMatchObject({ field: 'ai_ref', key: 'field.ai_ref.not_a_bool' })
    expect(cardMemoFailure(error({ code: 'invalid_request', status: 422, field: 'x', reason: 'unknown_field' }))).toMatchObject({ field: null, key: 'invalid' })
    expect(cardMemoFailure(error({ code: 'memo_not_found', status: 404 }))).toMatchObject({ key: 'memo_not_found', reread: true })
    expect(cardMemoFailure(error({ code: 'node_not_found', status: 404 }))).toMatchObject({ key: 'not_found', reread: true })
    expect(cardMemoFailure(error({ code: 'flow_disposed', status: 409, message: 'flow_disposed' }))).toEqual({ field: null, key: 'flow_disposed', message: '', reread: false })
    expect(cardMemoFailure(error({ code: 'card_memos_unavailable', status: 409 }))).toMatchObject({ key: 'unavailable' })
    expect(cardMemoFailure(error({ code: 'flow_access_denied', status: 403 }))).toMatchObject({ key: 'forbidden' })
    expect(cardMemoFailure(error({ network: true }))).toMatchObject({ key: 'network' })
  })

  it('only a conflict view (or an archived Flow) locks the memos; a confirmed (revision) view keeps them writable', () => {
    expect(cardMemoLockedReason({ readOnly: 'revision' })).toBeNull()
    expect(cardMemoLockedReason({ readOnly: 'conflict' })).toBe('locked.conflict')
    expect(cardMemoLockedReason({ readOnly: null })).toBeNull()
    expect(cardMemoLockedReason({ readOnly: 'archived' })).toBe('locked.archived')
  })

  it.each(['ko', 'en', 'ja'] as const)('every failure key has %s words; the AI-reference hint is gone', (locale) => {
    for (const key of CARD_MEMO_FAILURE_KEYS) expect(i18n.global.te(`gui.inspector.cardMemo.failure.${key}`, locale), key).toBe(true)
    expect('ai_ref_hint' in messages[locale]).toBe(false)
    expect('ai_ref_off' in messages[locale]).toBe(false)
  })

  it('the line preview of a title: at most 30 characters (code points) and … for the rest; the title itself is untouched', () => {
    expect(CARD_MEMO_TITLE_PREVIEW_MAX).toBe(30)
    expect(cardMemoTitlePreview('배경')).toBe('배경')
    expect(cardMemoTitlePreview('a'.repeat(30))).toBe('a'.repeat(30))
    expect(cardMemoTitlePreview('a'.repeat(31))).toBe(`${'a'.repeat(30)}…`)
    expect(cardMemoTitlePreview(EMOJI.repeat(30))).toBe(EMOJI.repeat(30))
    // An emoji is one character: the cut never splits its surrogate pair.
    expect(cardMemoTitlePreview(EMOJI.repeat(31))).toBe(`${EMOJI.repeat(30)}…`)
    expect(cardMemoTitlePreview('a'.repeat(200))).toBe(`${'a'.repeat(30)}…`)
  })
})
