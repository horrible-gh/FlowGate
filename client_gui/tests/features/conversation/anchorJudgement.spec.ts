import { describe, expect, it } from 'vitest'
import {
  ATTRIBUTION_CLUES,
  ATTRIBUTION_CONFIRMATIONS,
  expectedAnchor,
  judgeAnchor,
  judgeAttribution,
  type AnchorCase,
  type AttributionEvidence,
  type StoredAnchor,
} from '@testkit/seed/features/conversation/anchorJudgement'

// The read-only check procedure for a reported anchor case, run on synthetic inputs only.
const CH = 'p.m.0001.0002-CH'
const reply = (seq: number): StoredAnchor => ({ seq, position: 'after', state: 'reply' })
const runStart = (seq: number): StoredAnchor => ({ seq, position: 'after', state: 'run_start' })
const none = (state: StoredAnchor['state']): StoredAnchor => ({ seq: null, position: null, state })
const own = { sourceRunId: 'R_old', speaker: 'ai' }

function input(startSeq: number | null | undefined, replySeqs: number[], stored: StoredAnchor, extra: Partial<AnchorCase> = {}): AnchorCase {
  return { runId: 'R_old', docId: CH, chatId: CH, startSeq, replySeqs, stored,
    anchorTurn: stored.seq !== null && stored.state === 'reply' ? own : null, ...extra }
}

describe('expected anchor', () => {
  it.each([
    ['start seq present, answers (several)', 5, [6, 11], reply(11)],
    ['start seq present, no answer', 9, [], runStart(9)],
    ['start seq 0 is a start seq, not none', 0, [], runStart(0)],
    ['no start seq, exactly one answer', null, [11], reply(11)],
    ['no start seq, no answer', null, [], none('unresolved')],
    ['no start seq, two or more answers', null, [6, 11], none('ambiguous')],
  ])('follows the server rule for %s', (_name, startSeq, replies, expected) => {
    expect(expectedAnchor(startSeq as number | null, replies as number[])).toEqual(expected)
  })
})

describe('no start seq and several answers', () => {
  it.each([
    ['ambiguous with a null seq', none('ambiguous'), 'unplaced'],
    ['null state with a null seq', none(null), 'delayed'],
    ['unresolved with a null seq', none('unresolved'), 'delayed'],
    ['reply at the earlier single answer', reply(6), 'delayed'],
    ['reply at the last answer, which the rule cannot make', reply(11), 'candidate'],
  ])('tells normal unplaced from delayed by the anchor state: %s', (_name, stored, verdict) => {
    const judged = judgeAnchor(input(null, [6, 11], stored as StoredAnchor))
    expect(judged.verdict).toBe(verdict)
    // Whatever the verdict, the expected value is "ambiguous", never "after the last answer".
    expect(judged.expected).toEqual(none('ambiguous'))
    expect(judged.expected).not.toEqual(reply(11))
  })

  it('ends differently for an ambiguous and a pending state although both have a null seq', () => {
    expect(judgeAnchor(input(null, [6, 11], none('ambiguous'))).verdict).not.toBe(judgeAnchor(input(null, [6, 11], none(null))).verdict)
  })
})

describe('follow-up cases and wrong links', () => {
  it.each([
    ['delayed read, answer before the next turn', input(5, [9], reply(9)), 'consistent'],
    ['late answer after the next turn', input(8, [11], reply(11)), 'consistent'],
    ['answered and finished on the adopted read', input(8, [9], reply(9)), 'consistent'],
    ['before the answer', input(9, [], runStart(9)), 'consistent'],
    ['start seq with two answers', input(5, [6, 11], reply(11)), 'consistent'],
    ['no start seq, two answers', input(null, [6, 11], none('ambiguous')), 'unplaced'],
    ['no start seq, one answer', input(null, [11], reply(11)), 'consistent'],
    ['no start seq, no answer', input(null, [], none('unresolved')), 'unplaced'],
    ['start seq 0, no answer', input(0, [], runStart(0)), 'consistent'],
  ])('judges %s as placed or normally unplaced', (_name, c, verdict) => {
    expect(judgeAnchor(c).verdict).toBe(verdict)
  })

  it.each([
    ['anchored turn belongs to another run', input(5, [11], reply(11), { anchorTurn: { sourceRunId: 'R_new', speaker: 'ai' } })],
    ['anchored turn is a user turn', input(5, [11], reply(11), { anchorTurn: { sourceRunId: null, speaker: 'user' } })],
    ['start seq present but stored ambiguous', input(5, [6, 11], none('ambiguous'))],
    ['start seq present but stored unresolved', input(5, [6, 11], none('unresolved'))],
    ['reply after the last answer', input(5, [6, 11], reply(12), { anchorTurn: own })],
    ['ambiguous with a seq', input(null, [6, 11], { seq: 11, position: 'after', state: 'ambiguous' })],
    ['run start without a start seq', input(null, [6, 11], runStart(5))],
    ['row of another chat', input(5, [11], reply(11), { docId: 'p.m.0001.0009-CH' })],
  ])('treats %s only as a candidate, not a confirmation', (_name, c) => {
    expect(judgeAnchor(c).verdict).toBe('candidate')
  })

  it.each([
    ['start seq present, still run start after an answer', input(9, [11], runStart(9)), 'delayed'],
    ['start seq present, null state with answers', input(9, [11], none(null)), 'delayed'],
    ['start seq present, reply at the first of two answers', input(5, [6, 11], reply(6)), 'delayed'],
    ['no start seq, single answer still unresolved', input(null, [11], none('unresolved')), 'delayed'],
    ['no start seq, several answers, single-answer reply left', input(null, [6, 11], reply(6)), 'delayed'],
  ])('judges %s as delayed within the server re-resolution range', (_name, c, verdict) => {
    const judged = judgeAnchor(c)
    expect(judged.verdict).toBe(verdict)
    if (c.startSeq === null && c.replySeqs.length > 1) expect(judged.expected).toEqual(none('ambiguous'))
  })

  it('does not judge by the table when the start seq was not read', () => {
    for (const stored of [none('ambiguous'), none(null), reply(11), runStart(9)]) {
      expect(judgeAnchor(input(undefined, [6, 11], stored))).toEqual({ verdict: 'undetermined', expected: null })
    }
  })
})

describe('attribution clues', () => {
  const subsets = <T extends string>(keys: readonly T[]): T[][] =>
    Array.from({ length: 2 ** keys.length }, (_, mask) => keys.filter((_, i) => mask & (1 << i)))

  it('leaves every combination of clues unconfirmed', () => {
    for (const clues of subsets(ATTRIBUTION_CLUES)) {
      const evidence = Object.fromEntries(clues.map((key) => [key, true])) as AttributionEvidence
      expect(judgeAttribution(evidence)).toBe(clues.length ? 'unconfirmed_possibly_normal' : 'no_clue')
    }
  })

  it.each([
    ['normal re-application: same blob pair, no overlap', { sameFileNames: true, sameBlobPairs: true }],
    ['overlapping intervals, same change in both summaries', { overlappingIntervals: true, sameChangeInBothSummaries: true }],
    ['same names, different trees', { sameFileNames: true, treeMismatch: true }],
    ['re-edit: the new run starts from the old run result', { sameFileNames: true, reEdit: true }],
  ])('reports %s as unconfirmed and possibly normal', (_name, evidence) => {
    expect(judgeAttribution(evidence as AttributionEvidence)).toBe('unconfirmed_possibly_normal')
  })

  it.each(ATTRIBUTION_CONFIRMATIONS)('hands the case to a server investigation on the confirmation evidence %s alone', (key) => {
    expect(judgeAttribution({ [key]: true })).toBe('confirmed_to_server_investigation')
    expect(judgeAttribution({ [key]: true, sameBlobPairs: true, overlappingIntervals: true })).toBe('confirmed_to_server_investigation')
  })
})
