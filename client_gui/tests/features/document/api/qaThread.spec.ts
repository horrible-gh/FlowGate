import { describe, expect, it } from 'vitest'
import { qaRead, toQaThread } from '@/features/document'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'

// The Q&A tab's read: GET /api/v1/q/{doc_id} as the dev server returns the tree (AI and human questions, options,
// answers with picked options and provider snapshots, an empty container), normalized to camelCase.

const DOC = 'test2.default.0017.0002-N'

/** The tree as the dev server returned it, with trimmed bodies. */
const TREE = {
  ok: true,
  qa: {
    id: 6,
    q_id: DOC,
    project_id: 'test2',
    title: '조사지시 승인',
    created_by: 'u-system',
    status: 'pending',
    doc_id: DOC,
    items: [
      {
        id: 10,
        question_id: 6,
        seq: 1,
        body: '조사 대상과 완료 기준을 알려 주십시오.',
        answer_count: 0,
        title: '조사 대상 및 완료 기준 확인 요청',
        asker_kind: 'ai',
        options: [
          { id: 'o1', label: '코드 품질 점검' },
          { id: 'o2', label: '성능 점검' },
        ],
        asker_provider: { ai_run_id: 'aiv_1', ai_provider_id: 'p_claude', ai_provider_name: 'Claude Opus 5.5' },
        answers: [],
      },
      {
        id: 17,
        question_id: 6,
        seq: 3,
        body: '조사 범위를 가정했습니다.',
        answer_count: 1,
        title: '조사 범위 가정 안내',
        asker_kind: 'ai',
        options: [],
        asker_provider: null,
        answers: [
          {
            id: 9,
            question_item_id: 17,
            body: 'ok',
            author_kind: 'human',
            author_id: 'b584fdac',
            is_accepted: 0,
            created_at: '2026-09-23T00:02:25.819Z',
            selected_options: ['o9', 3],
            author_provider: null,
          },
          {
            id: 11,
            body: '보완했습니다.',
            author_kind: 'ai',
            author_id: null,
            selected_options: [],
            author_provider: { ai_run_id: 'aiv_2', ai_provider_id: null, ai_provider_name: null },
          },
        ],
      },
      { id: 'bad', seq: 4, body: 'no numeric id', asker_kind: 'human' },
      { id: 19, seq: 2, body: 'CLI E2E smoke question', title: null, asker_kind: 'human' },
    ],
  },
}

describe('qaRead', () => {
  it('reads the document path (encoded) and normalizes the tree', async () => {
    const route = apiFake.on('GET /api/v1/q/:doc_id', apiFake.ok(TREE))
    const thread = await qaRead(DOC)
    expect(route.requests[0]!.path).toBe(`/api/v1/q/${encodeURIComponent(DOC)}`)
    expect(thread.docId).toBe(DOC)
    expect(thread.status).toBe('pending')
    expect(thread.items.map((item) => item.id)).toEqual([10, 17, 19])
    expect(thread.items[0]).toEqual({
      id: 10,
      seq: 1,
      title: '조사 대상 및 완료 기준 확인 요청',
      body: '조사 대상과 완료 기준을 알려 주십시오.',
      askerKind: 'ai',
      options: [
        { id: 'o1', label: '코드 품질 점검' },
        { id: 'o2', label: '성능 점검' },
      ],
      answerCount: 0,
      answers: [],
      ended: false,
      provider: { runId: 'aiv_1', providerId: 'p_claude', providerName: 'Claude Opus 5.5' },
      createdAt: null,
    })
  })

  it('a transport error is thrown as it is', async () => {
    apiFake.on('GET /api/v1/q/:doc_id', httpError(403, { ok: false, http_status: 403, error_message: 'Insufficient permissions' }))
    await expect(qaRead(DOC)).rejects.toMatchObject({ response: { status: 403, data: { http_status: 403 } } })
  })
})

describe('toQaThread', () => {
  it('answers keep their side, picked option ids (strings only) and provider snapshot', () => {
    const [, answered] = toQaThread(TREE).items
    expect(answered!.answerCount).toBe(1)
    expect(answered!.provider).toBeNull()
    expect(answered!.answers).toEqual([
      { id: 9, body: 'ok', authorKind: 'human', authorId: 'b584fdac', authorName: null, selectedOptionIds: ['o9'], provider: null, createdAt: '2026-09-23T00:02:25.819Z' },
      { id: 11, body: '보완했습니다.', authorKind: 'ai', authorId: null, authorName: null, selectedOptionIds: [], provider: { runId: 'aiv_2', providerId: null, providerName: null }, createdAt: null },
    ])
  })

  it('missing fields become empty lists / zero / false / null', () => {
    const smoke = toQaThread(TREE).items[2]
    expect(smoke).toEqual({ id: 19, seq: 2, title: null, body: 'CLI E2E smoke question', askerKind: 'human', options: [], answerCount: 0, answers: [], ended: false, provider: null, createdAt: null })
  })

  it.each([true, false])('preserves the explicit ended flag %s', (ended) => {
    const thread = toQaThread({
      qa: { doc_id: DOC, items: [{ id: 19, asker_kind: 'ai', answer_count: 0, ended }] },
    })
    expect(thread.items[0]!.ended).toBe(ended)
  })

  it('a document without a container is an empty thread', () => {
    expect(toQaThread({ ok: true, qa: { doc_id: DOC, status: null, items: [] } })).toEqual({ docId: DOC, status: null, items: [] })
  })

  it('a response without the document id is refused', () => {
    expect(() => toQaThread({ ok: true })).toThrow()
    expect(() => toQaThread({ ok: true, qa: { items: [] } })).toThrow()
  })
})
