import { describe, expect, it } from 'vitest'
import { qnaAnswerDetail, qnaItemView, qnaSide, qnaView, type QnaItemFacts } from '@/features/qna/qnaModel'

const DOC = 'doc-main'

function item(fields: Partial<QnaItemFacts> & Pick<QnaItemFacts, 'id'>): QnaItemFacts {
  return { seq: fields.id, title: null, body: `q${fields.id}`, askerKind: 'ai', options: [], answerCount: 0, answers: [], provider: null, ...fields }
}

describe('asker and answerer side', () => {
  const human = { kind: 'human', sideClass: 'human', key: 'side.human', params: {} }
  const noEvidence = { kind: 'ai', sideClass: 'ai_no_evidence', key: 'side.ai_no_evidence', params: {} }

  it.each([
    ['human', null, null, human],
    ['human', { providerName: 'ignored' }, null, human],
    ['human', null, 'Kim', { kind: 'human', sideClass: 'human', key: 'side.human_named', params: { name: 'Kim' } }],
    ['ai', { providerName: 'Claude Opus 5.5' }, null, { kind: 'ai', sideClass: 'ai_named', key: 'side.ai_named', params: { name: 'Claude Opus 5.5' } }],
    ['ai', { providerName: null, providerId: 'p9' }, null, { kind: 'ai', sideClass: 'ai_named', key: 'side.ai_named', params: { name: 'p9' } }],
    ['ai', { providerName: null, runId: 'run-1' }, null, { kind: 'ai', sideClass: 'ai_run_only', key: 'side.ai_run_only', params: {} }],
    ['ai', { providerName: null }, null, noEvidence],
    ['ai', null, null, noEvidence],
    ['bot', null, null, { kind: 'unknown', sideClass: 'unknown', key: 'side.unknown', params: { kind: 'bot' } }],
  ] as const)('%s with provider %j and author name %j reads as %j', (kind, provider, name, side) => {
    expect(qnaSide(kind, provider, name)).toEqual(side)
  })

  it('carries the answer time, and the run number of an AI answer only', () => {
    const provider = { providerName: 'Codex', runId: 'run-9' }
    expect(qnaAnswerDetail({ authorKind: 'ai', provider, createdAt: '2026-10-18T09:00:00+09:00' })).toEqual({ answeredAt: '2026-10-18T09:00:00+09:00', runId: 'run-9' })
    expect(qnaAnswerDetail({ authorKind: 'human', provider, createdAt: '2026-10-18T09:00:00+09:00' })).toEqual({ answeredAt: '2026-10-18T09:00:00+09:00', runId: null })
    expect(qnaAnswerDetail({ authorKind: 'ai', provider: null })).toEqual({ answeredAt: null, runId: null })
  })
})

describe('item view', () => {
  it('shows the asker, each answer side and the picked option labels', () => {
    const view = qnaItemView(
      item({
        id: 7,
        options: [
          { id: 'o1', label: '코드 품질' },
          { id: 'o2', label: '성능' },
        ],
        provider: { providerName: 'Claude Opus 5.5' },
        answerCount: 2,
        answers: [
          { id: 30, body: '성능', authorKind: 'human', selectedOptionIds: ['o2'], provider: null },
          { id: null, body: '보완', authorKind: 'ai', selectedOptionIds: ['gone'], provider: null },
        ],
      }),
    )
    expect(view.state).toBe('answered')
    expect(view.answerable).toBe(false)
    expect(view.asker.key).toBe('side.ai_named')
    expect(view.answers).toEqual([
      { key: 'a30', body: '성능', side: { kind: 'human', sideClass: 'human', key: 'side.human', params: {} }, picked: ['성능'], detail: { answeredAt: null, runId: null } },
      { key: 'i1', body: '보완', side: { kind: 'ai', sideClass: 'ai_no_evidence', key: 'side.ai_no_evidence', params: {} }, picked: [], detail: { answeredAt: null, runId: null } },
    ])
    expect(qnaView([item({ id: 9, answerCount: 1 }), item({ id: 8 })]).map((entry) => [entry.id, entry.answerable])).toEqual([
      [8, true],
      [9, false],
    ])
  })

  it('carries when the question was registered and the document it belongs to', () => {
    const [view] = qnaView([item({ id: 1, createdAt: '2026-10-18T09:00:00+09:00' })], DOC)
    expect([view!.createdAt, view!.docId]).toEqual(['2026-10-18T09:00:00+09:00', DOC])
    expect(qnaItemView(item({ id: 2 }))).toMatchObject({ createdAt: null, docId: null })
  })
})
