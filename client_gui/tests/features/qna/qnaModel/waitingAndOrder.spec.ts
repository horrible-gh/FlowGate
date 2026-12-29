import { describe, expect, it } from 'vitest'
import {
  qnaAnswered,
  qnaDone,
  qnaItemState,
  qnaSorted,
  qnaTabCount,
  qnaUnansweredCount,
  qnaWaitingForUser,
  type QnaItemFacts,
} from '@/features/qna/qnaModel'

const ANSWER = { id: 1, body: 'ok', authorKind: 'human', selectedOptionIds: [], provider: null }

function item(fields: Partial<QnaItemFacts> & Pick<QnaItemFacts, 'id'>): QnaItemFacts {
  return { seq: fields.id, title: null, body: `q${fields.id}`, askerKind: 'ai', options: [], answerCount: 0, answers: [], provider: null, ...fields }
}

describe('waiting for the user', () => {
  it.each([
    // asker_kind, answer_count, answers, answered, waiting, state
    ['ai', 0, 0, false, true, 'waiting'],
    ['ai', 1, 1, true, false, 'answered'],
    ['ai', 1, 0, true, false, 'answered'],
    ['ai', 0, 1, true, false, 'answered'],
    ['ai', 3, 3, true, false, 'answered'],
    ['human', 0, 0, false, false, 'open'],
    ['human', 1, 1, true, false, 'answered'],
    ['', 0, 0, false, false, 'open'],
    ['robot', 0, 0, false, false, 'open'],
  ] as const)('asker %j with answer count %d and %d answers is answered %s, waiting %s, state %s', (askerKind, answerCount, answers, answered, waiting, state) => {
    const facts = { askerKind, answerCount, answers: Array.from({ length: answers }, () => ANSWER) }
    expect(qnaAnswered(facts)).toBe(answered)
    expect(qnaWaitingForUser(facts)).toBe(waiting)
    expect(qnaItemState(facts)).toBe(state)
  })

  it.each(['ai', 'human'])('a question of kind %j that ended without an answer waits for nobody and stands with the answered ones', (askerKind) => {
    const facts = { askerKind, answerCount: 0, answers: [], ended: true }
    expect([qnaAnswered(facts), qnaDone(facts), qnaWaitingForUser(facts), qnaItemState(facts)]).toEqual([false, true, false, 'answered'])
  })
})

describe('tab number', () => {
  const waiting = item({ id: 1 })
  const answeredAi = item({ id: 2, answerCount: 1, answers: [ANSWER] })
  const human = item({ id: 3, askerKind: 'human' })

  it.each([
    ['not read yet', null, null, null],
    ['no questions', [], 0, null],
    ['one AI question waiting', [waiting], 1, 1],
    ['AI waiting plus answered AI plus human unanswered', [waiting, answeredAi, human], 2, 2],
    ['only answered questions', [answeredAi], 0, null],
    ['three waiting', [waiting, item({ id: 4 }), item({ id: 5 })], 3, 3],
    ['answer count lags behind answers', [item({ id: 6, answers: [ANSWER] })], 0, null],
    ['one ended with its attempt, one answered', [item({ id: 7, ended: true }), answeredAi], 0, null],
    ['one waiting beside an ended one', [waiting, item({ id: 7, ended: true })], 1, 1],
  ] as const)('%s', (_label, items, count, tab) => {
    expect(qnaUnansweredCount(items as readonly QnaItemFacts[] | null)).toBe(count)
    expect(qnaTabCount(items as readonly QnaItemFacts[] | null)).toBe(tab)
  })
})

describe('display order', () => {
  it('puts waiting first, then open, then answered, each by seq then id, and leaves the input unchanged', () => {
    const items = [
      item({ id: 1, seq: 1, answerCount: 1, answers: [ANSWER] }),
      item({ id: 2, seq: 2, askerKind: 'human' }),
      item({ id: 3, seq: 5 }),
      item({ id: 4, seq: 3 }),
      item({ id: 6, seq: null }),
      item({ id: 5, seq: 3 }),
    ]
    expect(qnaSorted(items).map((entry) => entry.id)).toEqual([4, 5, 3, 6, 2, 1])
    expect(items.map((entry) => entry.id)).toEqual([1, 2, 3, 4, 6, 5])
  })
})
