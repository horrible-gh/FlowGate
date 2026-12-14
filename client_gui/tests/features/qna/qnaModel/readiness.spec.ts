import { describe, expect, it } from 'vitest'
import { qnaAnswerReady, qnaAskReady } from '@/features/qna/qnaModel'

describe('answer readiness', () => {
  const withOptions = { options: [{ id: 'o1', label: 'A' }, { id: 'o2', label: 'B' }] }

  it.each([
    ['prose', withOptions, '답변', [], true],
    ['blanks only', withOptions, '   \n', [], false],
    ['one known option', withOptions, '', ['o1'], true],
    ['option and prose', withOptions, '이유', ['o2'], true],
    ['unknown option', withOptions, '', ['o9'], false],
    ['unknown option with prose', withOptions, '이유', ['o9'], false],
    ['two options', withOptions, '', ['o1', 'o2'], false],
    ['nothing', { options: [] }, '', [], false],
  ] as const)('%s is ready: %s', (_label, facts, body, picked, ready) => {
    expect(qnaAnswerReady(facts, body, picked)).toBe(ready)
  })
})

describe('question readiness', () => {
  it.each([
    ['text', '질문', true],
    ['text around blanks', '  질문 \n', true],
    ['blanks only', ' \n\t', false],
    ['nothing', '', false],
  ])('%s has readiness %s', (_label, body, ready) => {
    expect(qnaAskReady(body)).toBe(ready)
  })
})
