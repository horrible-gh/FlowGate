import { describe, expect, it } from 'vitest'
import { qnaCardDocuments, qnaCardItems, qnaCardSorted, qnaDocumentNameKey, qnaItemView, type QnaItemFacts } from '@/features/qna/qnaModel'
import type { QnaTarget } from '@/features/qna/qnaTarget'

const T_DOC = 'p.m.1.0002-T'
const TR_DOC = 'p.m.1.0003-TR'
const R_DOC = 'p.m.1.0001-R'
const OLD_TR_DOC = 'p.m.1.0004-TR'

const INSTRUCTION = { slot: 'instruction', docId: T_DOC, docType: 'T' }
const REPORT = { slot: 'report', docId: TR_DOC, docType: 'TR' }
const target = (fields: Partial<QnaTarget> = {}): QnaTarget => ({ projectId: 'p', flowId: 'p.m.1', docId: T_DOC, docType: 'T', cardDocuments: [INSTRUCTION, REPORT], readOnly: null, ...fields })
const raised = (itemId: number, docId: string, docType: string) => ({ itemId, docId, docType })
const covered = (value: QnaTarget | null) => qnaCardDocuments(value).map((document) => [document.docId, document.nameKey, document.itemIds && [...document.itemIds]])

const OWN_T = [T_DOC, 'doc_name.instruction', null]
const OWN_TR = [TR_DOC, 'doc_name.report', null]

describe('the documents a card’s Q&A covers', () => {
  it.each<[string, QnaTarget | null, unknown[]]>([
    ['nothing selected', null, []],
    ['no target document', target({ docId: null }), []],
    ['the card’s lines, every question of them', target(), [OWN_T, OWN_TR]],
    ['a line without a document', target({ cardDocuments: [INSTRUCTION, { ...REPORT, docId: null }] }), [OWN_T]],
    ['a target no line holds', target({ cardDocuments: [] }), [OWN_T]],
    ['the run’s documents no line holds', target({ cardDocuments: [], nodeRun: { instructionDocId: T_DOC, resultDocId: TR_DOC } }), [OWN_T, OWN_TR]],
    [
      'the questions its AI asked: its own documents once, another document by question',
      target({ nodeRun: { raisedQuestions: [raised(7, TR_DOC, 'TR'), raised(8, R_DOC, 'R'), raised(9, R_DOC, 'R')] } }),
      [OWN_T, OWN_TR, [R_DOC, 'doc_name.requirement', [8, 9]]],
    ],
    [
      'the report an earlier attempt left behind, by question',
      target({ nodeRun: { attemptId: 'att_2', raisedQuestions: [raised(4, OLD_TR_DOC, 'TR'), raised(5, OLD_TR_DOC, 'TR')] } }),
      [OWN_T, OWN_TR, [OLD_TR_DOC, 'doc_name.report', [4, 5]]],
    ],
  ])('%s', (_label, value, expected) => {
    expect(covered(value)).toEqual(expected)
  })

  it.each([
    ['brief', 'T', 'instruction'],
    ['scenario', 'TS', 'scenario'],
    ['report', 'D', 'report'],
    ['notification', 'TR', 'report'],
    [null, 'b', 'requirement'],
    [null, 'DB', 'design'],
    [null, null, 'other'],
  ])('names the slot %s of type %s as %s', (slot, docType, name) => {
    expect(qnaDocumentNameKey(slot, docType)).toBe(`doc_name.${name}`)
  })
})

describe('the list over several documents', () => {
  const item = (id: number, seq: number, fields: Partial<QnaItemFacts> = {}): QnaItemFacts => ({ id, seq, title: null, body: 'q', askerKind: 'ai', options: [], answerCount: 0, answers: [], provider: null, ...fields })

  it('keeps only the asked questions of another card’s document', () => {
    const [own, , other] = qnaCardDocuments(target({ nodeRun: { raisedQuestions: [raised(2, R_DOC, 'R')] } }))
    expect(qnaCardItems(own!, [item(1, 1), item(2, 2)]).map(({ id }) => id)).toEqual([1, 2])
    expect(qnaCardItems(other!, [item(1, 1), item(2, 2)]).map(({ id }) => id)).toEqual([2])
  })

  it('orders by state, then by document in the card’s order, then by seq', () => {
    const views = [
      qnaItemView(item(1, 1), TR_DOC),
      qnaItemView(item(2, 1, { askerKind: 'human' }), T_DOC),
      qnaItemView(item(3, 2), T_DOC),
      qnaItemView(item(4, 1), T_DOC),
      qnaItemView(item(6, 2, { answerCount: 1 }), T_DOC),
      qnaItemView(item(5, 1, { ended: true }), T_DOC),
    ]
    expect(qnaCardSorted(views, qnaCardDocuments(target())).map(({ id }) => id)).toEqual([4, 3, 1, 2, 5, 6])
    expect(views.map(({ answerable }) => answerable)).toEqual([true, true, true, true, false, false])
  })
})
