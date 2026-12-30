import { describe, expect, it } from 'vitest'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { httpError, networkError, serverError } from '@testkit/network/httpErrors'
import { signedIn } from '@testkit/network/signedIn'
import {
  CONVERT_ROUTE,
  FLOW,
  ROOT_B,
  ROOT_R,
  judgedRefusal,
  kindSwitchServer,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import {
  SWITCHED,
  SWITCH_ID,
  TARGET_B,
  mountSwitch,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchScreen'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

const CHILDREN = { detail: 'Cannot convert root type: child documents already reference it.' }

// [label, the converter's answer, the line shown, whether the Canvas is read again]
const REFUSALS: [string, Reply, string, boolean][] = [
  ['409 flow_owned_by_graph', httpError(409, { error: 'flow_owned_by_graph', doc_id: ROOT_R, group_id: FLOW, graph_revision_no: 1 }), '이 플로우의 시작 카드를 지금은 전환할 수 없습니다. Canvas를 다시 읽었습니다.', true],
  ['409 flow_ownership_conflict', httpError(409, { error: 'flow_ownership_conflict', doc_id: ROOT_R, group_id: FLOW, graph_revision_no: 1 }), '소유 충돌 플로우라 전환이 거절되었습니다. Canvas를 다시 읽었습니다.', true],
  ['409 decided (a sequence now exists)', httpError(409, { detail: 'Cannot convert root type after the workflow decision was taken.' }), '이미 단계 진행이 정해진 문서라 전환이 거절되었습니다. Canvas를 다시 읽었습니다.', true],
  ['409 child documents', httpError(409, CHILDREN), '이 문서를 가리키는 하위 문서가 있어 전환이 거절되었습니다. Canvas를 다시 읽었습니다.', true],
  ['409 target id exists', httpError(409, { detail: `Target doc_id already exists: ${ROOT_B}.` }), '바꿀 종류의 문서가 이미 있어 전환이 거절되었습니다. Canvas를 다시 읽었습니다.', true],
  ['404', httpError(404, { detail: `Document not found: ${ROOT_R}` }), '문서를 찾을 수 없습니다. Canvas를 다시 읽었습니다.', true],
  ['409 disposed', httpError(409, { detail: 'Modification not allowed: the group has been disposed.' }), '폐기된 그룹이라 거절되었습니다. 상태를 다시 읽었습니다.', false],
  ['422', httpError(422, { detail: 'Only workflow root documents (R/B) can be converted' }), '전환할 수 없는 문서라 거절되었습니다.', false],
  ['403', httpError(403, { detail: 'Forbidden' }), '이 조작을 할 권한이 없습니다.', false],
  ['500', httpError(500, {}), '전환을 마치지 못했습니다.', false],
]

describe('refusals: a reason, the state read again, the Canvas too when the Flow moved', () => {
  it.each(REFUSALS)('shows the reason of the refusal %s', async (_label, reply, text, refreshes) => {
    const server = kindSwitchServer()
    const screen = await mountSwitch()
    const readsBefore = { document: server.documentReads(ROOT_R).length, activity: server.activityReads().length }
    server.refusal = reply
    await screen.switchKind()

    expect(server.converts()).toEqual([{ docId: ROOT_R, newType: 'B', clientId: SWITCH_ID }])
    expect(screen.line().attributes('data-kind')).toBe('failure')
    expect(screen.line().text()).toBe(text)
    expect(server.documentReads(ROOT_R).length).toBeGreaterThan(readsBefore.document)
    expect(server.activityReads().length).toBeGreaterThan(readsBefore.activity)
    expect(screen.intents).toEqual(refreshes ? [{ kind: 'refresh-flow', flowId: FLOW }] : [])
    // Nothing changed on the server; the switch can be tried again (when the guards allow it).
    expect(server.docs.get(ROOT_R)?.typeCode).toBe('R')
    expect(screen.openButton().attributes('disabled')).toBeUndefined()
  })

  it.each([
    ['423 AI run', httpError(423, { error: { code: 'GROUP_AI_RUN_LOCKED' } }), 'group_ai_running', 'AI 실행 중'],
    ['409 flow_ai_running', httpError(409, { error: 'flow_ai_running', detail: 'x', doc_id: ROOT_R }), 'flow_ai_running', 'AI 실행 중'],
    ['409 flow_test_running', httpError(409, { error: 'flow_test_running', detail: 'x', doc_id: ROOT_R }), 'flow_test_running', '테스트 실행 중'],
    ['409 flow_merging', httpError(409, { error: 'flow_merging', detail: 'x', doc_id: ROOT_R }), 'flow_merging', '병합 중'],
    ['409 flow_question_open', httpError(409, { error: 'flow_question_open', detail: 'x', doc_id: ROOT_R }), 'flow_question_open', '답할 질문 있음'],
  ])('locks the badge, with no line, when the work of the refusal %s began meanwhile', async (_label, reply, code, reason) => {
    const server = kindSwitchServer()
    const screen = await mountSwitch()
    const reads = server.documentReads(ROOT_R).length
    server.refusal = reply
    server.judgement = judgedRefusal(code)
    await screen.switchKind()

    expect(server.converts()).toHaveLength(1)
    expect(server.documentReads(ROOT_R).length).toBeGreaterThan(reads)
    expect(screen.line().exists()).toBe(false)
    expect(screen.openButton().text()).toBe('요구사항 🔒')
    expect(screen.openButton().attributes('title')).toBe(reason)
    expect(screen.intents).toEqual([])
  })

  it('keeps that lock while the state cannot be read, and opens when the state read says nothing goes on', async () => {
    const server = kindSwitchServer()
    const screen = await mountSwitch()
    const answering = server.holdNextDocumentRead()
    server.refusal = httpError(409, { error: 'flow_merging', detail: 'x', doc_id: ROOT_R })
    await screen.switchKind()
    expect(screen.openButton().attributes('disabled')).toBeDefined()
    answering.answer()
    await settle(2)
    expect(screen.openButton().attributes('disabled')).toBeUndefined()
    expect(screen.line().exists()).toBe(false)
  })

  it('names a lost connection at once and reads the state again when the connection is back', async () => {
    const clock = fakeClock()
    signedIn()
    apiFake.on('GET /auth/connection-check', apiFake.ok({ ok: true }))
    const server = kindSwitchServer()
    const screen = await mountSwitch()
    const readsBefore = { document: server.documentReads(ROOT_R).length, activity: server.activityReads().length }
    server.refusal = networkError()
    await screen.switchKind()

    expect(server.converts()).toEqual([{ docId: ROOT_R, newType: 'B', clientId: SWITCH_ID }])
    expect(screen.line().attributes('data-kind')).toBe('failure')
    expect(screen.line().text()).toBe('서버에 연결하지 못했습니다.')
    expect(screen.intents).toEqual([])

    await clock.advance(5_000)
    await settle(2)
    expect(server.documentReads(ROOT_R).length).toBeGreaterThan(readsBefore.document)
    expect(server.activityReads().length).toBeGreaterThan(readsBefore.activity)
    expect(server.docs.get(ROOT_R)?.typeCode).toBe('R')
    expect(screen.openButton().attributes('disabled')).toBeUndefined()
    await restoreConnection(clock)
  })

  it('drops a refusal when the other kind is picked again, and the retry succeeds', async () => {
    const server = kindSwitchServer()
    const screen = await mountSwitch()
    server.refusal = serverError()
    await screen.switchKind()
    expect(screen.line().attributes('data-kind')).toBe('failure')

    await screen.switchKind()
    expect(screen.line().exists()).toBe(false)
    expect(screen.openButton().attributes('data-kind')).toBe('B')
    expect(screen.intents).toEqual([SWITCHED])
    expect(server.converts()).toHaveLength(2)
  })

  it('does not show the refusal of the Node left behind on the new one', async () => {
    const server = kindSwitchServer()
    server.docs.set(ROOT_B, { typeCode: 'B', disposed: false })
    const held = apiFake.hold()
    apiFake.on(CONVERT_ROUTE, held.reply)
    const screen = await mountSwitch()
    await screen.switchKind()
    await screen.wrapper.setProps({ target: TARGET_B })

    held.release(httpError(409, CHILDREN))
    await settle(2)
    expect(screen.line().exists()).toBe(false)
  })
})
