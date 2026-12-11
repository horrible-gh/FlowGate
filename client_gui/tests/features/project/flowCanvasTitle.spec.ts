import { createPinia, setActivePinia } from 'pinia'
import { describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { httpError, networkError } from '@testkit/network/httpErrors'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { CANVAS_CLIENT_ID, FlowNodeTitleError, nodeTitleSave, toFlowCanvas, toTitleState } from '@/features/project/flowCanvasApi'
import { changedFlowOf } from '@/features/project/flowCanvasEvents'
import { useProjectStore } from '@/features/project'
import { createServerFlowGraphSource, toFlowGraph } from '@/features/designer/center/graph/serverFlowGraphSource'

const F = 'test2.default.0052'
const TITLE_ROUTE = 'PUT /api/v1/flows/:flow/graph/nodes/:node/title'

const node = (key: string, extra: Record<string, unknown>) => ({
  node_key: key, identity_source: 'graph', origin: 'graph', kind: 'requirement', doc_type: 'R', title: '요구사항', state: 'draft',
  position: { x: 0, y: 0, source: 'saved' }, editable: { move: true, structure: true }, document: null, slot: null,
  graph_node: { node_type: 'document', label: '요구사항', palette_item_id: 'requirement', assignee: null, root_bound: false },
  ...extra,
})

const RAW = {
  flow_id: F,
  ownership: { state: 'graph' },
  projection: 'graph',
  nodes: [
    node('n_8c1d', { title_state: { title: null, title_source: null, version: 0 } }),
    node('n_2e7f', { title: '로그인 개선 요구 정리', title_state: { title: '로그인 개선 요구 정리', title_source: 'human', version: 3 } }),
    node('n_c0f1', { kind: 'custom', doc_type: null, title: '분기 보안 점검 메모', graph_node: { node_type: 'custom', label: '보안 점검', palette_item_id: null, assignee: null, root_bound: false }, title_state: { title: '분기 보안 점검 메모', title_source: 'human', version: 1 } }),
    node('doc:free', { identity_source: 'document', origin: 'document', graph_node: null, title_state: null }),
    // An older server: no `title_state` at all.
    node('n_old', {}),
  ],
  edges: [],
}

describe('Canvas read: title_state -> titleState', () => {
  it('keeps each bundle in camelCase, null as sent, and leaves it out when the server sent none', () => {
    const canvas = toFlowCanvas(RAW)
    const states = Object.fromEntries(canvas.nodes.map((n) => [n.nodeKey, 'titleState' in n ? n.titleState : 'absent']))
    expect(states).toEqual({
      n_8c1d: { title: null, titleSource: null, version: 0 },
      n_2e7f: { title: '로그인 개선 요구 정리', titleSource: 'human', version: 3 },
      n_c0f1: { title: '분기 보안 점검 메모', titleSource: 'human', version: 1 },
      'doc:free': null,
      n_old: 'absent',
    })
    // The card's shown title stays the server's `title`, never rebuilt here.
    expect(canvas.nodes.map((n) => n.title)).toEqual(['요구사항', '로그인 개선 요구 정리', '분기 보안 점검 메모', '요구사항', '요구사항'])
  })

  it('a malformed bundle is null (no version to compare)', () => {
    expect(toTitleState({ title: 'x', title_source: 'human' })).toBeNull()
    expect(toTitleState({ title: 'x', title_source: 'human', version: -1 })).toBeNull()
    expect(toTitleState({ title: 'x', title_source: 'human', version: 1.5 })).toBeNull()
    expect(toTitleState('x')).toBeNull()
    expect(toTitleState({ title: 7, title_source: 'ai', version: 2 })).toEqual({ title: null, titleSource: 'ai', version: 2 })
  })

  it('the Graph model keeps it as sent, and absent from an older server', () => {
    const graph = toFlowGraph(toFlowCanvas(RAW))
    expect(graph.nodes.find((n) => n.id === 'n_2e7f')?.titleState).toEqual({ title: '로그인 개선 요구 정리', titleSource: 'human', version: 3 })
    expect(graph.nodes.find((n) => n.id === 'doc:free')?.titleState).toBeNull()
    expect('titleState' in graph.nodes.find((n) => n.id === 'n_old')!).toBe(false)
  })
})

describe('nodeTitleSave', () => {
  it('PUTs the title only, with this tab’s client id, and answers the saved bundle', async () => {
    apiFake.on(TITLE_ROUTE, apiFake.ok({ ok: true, flow_id: F, node_key: 'n_2e7f', title_state: { title: '로그인 개선 요구 정리', title_source: 'human', version: 4 } }))
    const saved = await nodeTitleSave(F, 'n_2e7f', '  로그인   개선 요구 정리 ')
    await settle()
    expect(apiFake.requests).toHaveLength(1)
    expect(apiFake.requests[0]).toMatchObject({ method: 'PUT', path: `/api/v1/flows/${F}/graph/nodes/n_2e7f/title` })
    expect(apiFake.requests[0].body).toEqual({ title: '  로그인   개선 요구 정리 ' })
    expect(apiFake.requests[0].headers['x-canvas-client-id']).toBe(CANVAS_CLIENT_ID)
    // No version is sent: the server never refuses on one.
    expect(Object.keys(apiFake.requests[0].body as object)).toEqual(['title'])
    expect(saved).toEqual({ title: '로그인 개선 요구 정리', titleSource: 'human', version: 4 })
  })

  it('encodes the Flow id and the node key in the path', async () => {
    apiFake.on(TITLE_ROUTE, apiFake.ok({ title_state: { title: 'A', title_source: 'human', version: 1 } }))
    await nodeTitleSave('a/b', 'tmp x', 'A')
    await settle()
    expect(apiFake.requests[0].path).toBe('/api/v1/flows/a%2Fb/graph/nodes/tmp%20x/title')
  })

  it.each([
    [422, 'title_empty', {}, '제목을 입력하세요.'],
    [422, 'title_too_long', { max: 30, length: 33 }, '제목은 30자 이하여야 합니다.'],
    [404, 'node_not_found', { node_key: 'n_none' }, '카드를 찾을 수 없습니다.'],
    [422, 'node_title_not_supported', { node_key: 'doc:free' }, '이 카드는 제목을 따로 정할 수 없습니다.'],
    [409, 'node_title_not_editable', { node_key: 'n_2e7f' }, '지금은 이 카드의 제목을 바꿀 수 없습니다.'],
    [409, 'node_title_locked', { node_key: 'n_91ab' }, '실행 중인 카드의 제목은 바꿀 수 없습니다.'],
    [409, 'flow_disposed', { flow_id: F }, '폐기된 Flow는 변경할 수 없습니다.'],
  ])('a %s %s refusal keeps the server’s code, params, status and sentence', async (status, code, params, message) => {
    apiFake.on(TITLE_ROUTE, httpError(status, { ok: false, error: { code, message, params } }))
    const refusal = await nodeTitleSave(F, 'n_2e7f', 'x').catch((error: unknown) => error)
    expect(refusal).toBeInstanceOf(FlowNodeTitleError)
    expect(refusal).toMatchObject({ code, params, status, message })
    expect((refusal as Error & { cause?: unknown }).cause).toMatchObject({ response: { status } })
  })

  it('no answer from the server: no code, the shared network error sentence', async () => {
    const clock = fakeClock()
    apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
    apiFake.on(TITLE_ROUTE, networkError())
    await expect(nodeTitleSave(F, 'n_2e7f', 'x')).rejects.toMatchObject({ code: null, status: null, message: 'Network connection failed.' })
    await restoreConnection(clock)
  })

  it('an answer without a title state is not taken as saved', async () => {
    apiFake.on(TITLE_ROUTE, apiFake.ok({ ok: true }))
    await expect(nodeTitleSave(F, 'n_2e7f', 'x')).rejects.toBeInstanceOf(FlowNodeTitleError)
  })
})

describe('the store loader and the server Graph source', () => {
  it('saveFlowNodeTitle saves through the transport; the server source’s saveNodeTitle answers the bundle', async () => {
    setActivePinia(createPinia())
    const store = useProjectStore()
    apiFake.on(TITLE_ROUTE, apiFake.ok({ title_state: { title: '외부 승인 대기 현황', title_source: 'human', version: 1 } }))
    expect(await store.saveFlowNodeTitle(F, 'n_c0f2', '외부 승인 대기 현황')).toEqual({ title: '외부 승인 대기 현황', titleSource: 'human', version: 1 })
    const source = createServerFlowGraphSource(store)
    expect(await source.saveNodeTitle!('p', F, 'n_c0f2', '외부 승인 대기 현황')).toEqual({ title: '외부 승인 대기 현황', titleSource: 'human', version: 1 })
    await settle()
    expect(apiFake.requests).toHaveLength(2)
    // A source without the loader keeps no card title (no inline edit).
    const { saveFlowNodeTitle: _omit, ...withoutTitles } = store
    expect(createServerFlowGraphSource(withoutTitles as typeof store).saveNodeTitle).toBeUndefined()
  })
})

describe('the title change frame', () => {
  const titleFrame = (origin: string | null, actor: string | null) => JSON.stringify({
    event_type: 'graph_canvas_changed',
    payload: { flow_id: F, reason: 'title', actor_user_id: actor, origin_client_id: origin, draft_version: null, revision_no: null, node_keys: ['n_2e7f'] },
    group_id: F,
    project: 'test2',
    doc_id: null,
  })

  it('another tab’s save and an AI apply read the Flow again; this tab’s own save does not', () => {
    expect(changedFlowOf(titleFrame('cvs_k3m9x2', 'u_hong'))).toBe(F)
    expect(changedFlowOf(titleFrame(null, null))).toBe(F)
    expect(changedFlowOf(titleFrame(CANVAS_CLIENT_ID, 'u_hong'))).toBeNull()
  })
})
