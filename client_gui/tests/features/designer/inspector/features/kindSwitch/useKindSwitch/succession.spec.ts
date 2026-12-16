import { describe, expect, it } from 'vitest'
import { httpError } from '@testkit/network/httpErrors'
import {
  FLOW,
  ROOT_B,
  ROOT_R,
  kindSwitchServer,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchServer'
import {
  BROAD_DIALOGS,
  SWITCHED,
  SWITCH_ID,
  TARGET_B,
  confirmButtons,
  mountSwitch,
} from '@testkit/seed/features/designer/inspector/features/kindSwitch/kindSwitchScreen'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

/** What the server judges for a switch to B (the `root_conversion` item of the document read). */
const judged = (decision: string, extra: Record<string, unknown> = {}) => ({
  target_type: 'B',
  decision,
  mode: decision === 'refused' ? null : decision,
  refusal: null,
  new_doc_id: ROOT_B,
  new_doc_exact: true,
  child_count: 0,
  chained: false,
  live_root_doc_id: null,
  ...extra,
})

describe('a pick switches at once, whatever the judgement', () => {
  it.each([
    ['number_swap', 'R -> B', {}],
    ['succession', 'R -> B', { child_count: 3 }],
    ['number_swap', 'B -> R', { target_type: 'R', new_doc_id: ROOT_R }],
    ['succession', 'B -> R', { target_type: 'R', new_doc_id: ROOT_R, child_count: 2 }],
  ] as const)('calls the existing switch once for a judged %s (%s), with no confirmation, and reads the Canvas again', async (decision, way, extra) => {
    const server = kindSwitchServer()
    const back = way === 'B -> R'
    server.judgement = judged(decision, extra)
    if (decision === 'succession') server.succession = { childCount: 3 }
    if (back) server.docs.set(ROOT_B, { typeCode: 'B', disposed: false })
    const screen = await mountSwitch(back ? TARGET_B : undefined)
    expect(server.documentReads(back ? ROOT_B : ROOT_R)[0]?.query).toEqual({ include: 'root_conversion' })

    await screen.pickOther()
    expect(confirmButtons(BROAD_DIALOGS)).toEqual([])
    expect(document.body.textContent).not.toContain('새 문서로 이어 가기')
    expect(server.converts()).toEqual([{ docId: back ? ROOT_B : ROOT_R, newType: back ? 'R' : 'B', clientId: SWITCH_ID }])
    expect(screen.intents).toEqual([SWITCHED])
    // A finished switch shows no line beside the badge.
    expect(screen.line().exists()).toBe(false)
  })

  it('asks a chained succession once and shows no done line', async () => {
    const server = kindSwitchServer()
    server.judgement = judged('succession', { new_doc_id: `${FLOW}.0005-B`, new_doc_exact: false, chained: true })
    server.succession = { newDocId: `${FLOW}.0005-B`, childCount: 3 }
    const screen = await mountSwitch()
    await screen.pickOther()
    expect(confirmButtons(BROAD_DIALOGS)).toEqual([])
    expect(server.converts()).toEqual([{ docId: ROOT_R, newType: 'B', clientId: SWITCH_ID }])
    expect(screen.line().exists()).toBe(false)
    expect(screen.openButton().attributes('data-kind')).toBe('B')
  })

  it('does not wait for the judgement that is still being read: the switch is asked at once', async () => {
    const server = kindSwitchServer()
    server.judgement = judged('succession', { child_count: 3 })
    const read = server.holdNextDocumentRead()
    const screen = await mountSwitch()
    await waitUntil(() => server.documentReads(ROOT_R).length > 0)
    await screen.pickOther()
    expect(server.converts()).toEqual([{ docId: ROOT_R, newType: 'B', clientId: SWITCH_ID }])
    expect(screen.intents).toEqual([SWITCHED])

    read.answer()
    await settle(2)
    expect(confirmButtons(BROAD_DIALOGS)).toEqual([])
    expect(server.converts()).toHaveLength(1)
    expect(screen.intents).toHaveLength(1)
  })

  it.each(['answer', 'fail'] as const)('starts nothing when the judgement read that is pending at unmount ends with %s', async (end) => {
    const server = kindSwitchServer()
    server.judgement = judged('succession', { child_count: 3 })
    const read = server.holdNextDocumentRead()
    const screen = await mountSwitch()
    await waitUntil(() => server.documentReads(ROOT_R).length > 0)
    screen.wrapper.unmount()
    read[end]()
    await settle(2)
    expect(server.converts()).toEqual([])
    expect(screen.intents).toEqual([])
    expect(confirmButtons(BROAD_DIALOGS)).toEqual([])
  })

  it.each(['answer', 'fail'] as const)('asks only at the pick when the part is gone before the judgement ends with %s', async (end) => {
    const server = kindSwitchServer()
    server.judgement = judged('succession', { child_count: 3 })
    const read = server.holdNextDocumentRead()
    const screen = await mountSwitch()
    await waitUntil(() => server.documentReads(ROOT_R).length > 0)
    await screen.pickOther()
    // The switch was asked at the pick itself, while the part was still shown.
    expect(server.converts()).toHaveLength(1)
    expect(screen.intents).toEqual([SWITCHED])

    screen.wrapper.unmount()
    read[end]()
    await settle(2)
    expect(server.converts()).toHaveLength(1)
    expect(screen.intents).toEqual([SWITCHED])
  })

  it('starts nothing on the Node left behind when its judgement answers after a Node change', async () => {
    const server = kindSwitchServer()
    server.judgement = judged('succession', { child_count: 3 })
    server.docs.set(ROOT_B, { typeCode: 'B', disposed: false })
    const read = server.holdNextDocumentRead()
    const screen = await mountSwitch()
    await waitUntil(() => server.documentReads(ROOT_R).length > 0)
    await screen.wrapper.setProps({ target: TARGET_B })
    read.answer()
    await settle(2)
    expect(server.converts()).toEqual([])
    expect(screen.intents).toEqual([])
  })
})

describe('the judgement and the badge', () => {
  it.each([
    ['root_superseded', { live_root_doc_id: ROOT_B }, '이미 다른 문서로 전환되어 이어진 문서입니다. 이어 가는 문서에서 전환하세요. Canvas를 다시 읽었습니다.'],
    ['root_body_unreadable', { reason: 'file_not_found', mode: 'succession' }, '문서 본문을 읽을 수 없어 전환할 수 없습니다. 본문을 먼저 복구하거나 파일 권한·인코딩을 확인하세요.'],
    ['front_matter_identity_unsafe', { reason: 'duplicate_key', field: 'type' }, '문서 머리말의 종류·번호를 안전하게 바꿀 수 없어 전환할 수 없습니다. 머리말을 고친 뒤 다시 전환하세요.'],
    ['attachment_target_rows_exist', { target_doc_id: ROOT_B, mode: 'succession' }, '첨부 파일 때문에 전환할 수 없습니다. 아무것도 바뀌지 않았습니다. 첨부를 확인한 뒤 다시 전환하세요.'],
    ['decision_taken', {}, '이미 단계 진행이 정해진 문서라 전환이 거절되었습니다. Canvas를 다시 읽었습니다.'],
  ])('disables the badge with its reason for a refused judgement (%s)', async (code, extra, text) => {
    const server = kindSwitchServer()
    server.judgement = judged('refused', { new_doc_id: null, new_doc_exact: false, refusal: { code, ...extra } })
    const screen = await mountSwitch()
    expect(screen.openButton().attributes('disabled')).toBeDefined()
    expect(screen.openButton().attributes('title')).toBe(text)
  })

  it('blocks nothing while the judgement is not read yet', async () => {
    const server = kindSwitchServer()
    server.holdNextDocumentRead()
    const screen = await mountSwitch()
    await waitUntil(() => server.documentReads(ROOT_R).length > 0)
    expect(screen.openButton().attributes('disabled')).toBeUndefined()
  })

  it('blocks nothing when an older server gives no judgement, and the server judges the switch itself', async () => {
    const server = kindSwitchServer()
    const screen = await mountSwitch()
    expect(screen.openButton().attributes('disabled')).toBeUndefined()
    await screen.pickOther()
    expect(confirmButtons(BROAD_DIALOGS)).toEqual([])
    expect(server.converts()).toEqual([{ docId: ROOT_R, newType: 'B', clientId: SWITCH_ID }])
  })

  it('does not use a judgement made for the other kind', async () => {
    const server = kindSwitchServer()
    server.judgement = judged('refused', { target_type: 'R', refusal: { code: 'root_superseded' } })
    const screen = await mountSwitch()
    expect(screen.openButton().attributes('disabled')).toBeUndefined()
  })
})

describe('refusals when the switch runs', () => {
  it.each([
    ['root_superseded', 'superseded', '이미 다른 문서로 전환되어 이어진 문서입니다. 이어 가는 문서에서 전환하세요. Canvas를 다시 읽었습니다.', true],
    ['root_body_unreadable', 'body_unreadable', '문서 본문을 읽을 수 없어 전환할 수 없습니다. 본문을 먼저 복구하거나 파일 권한·인코딩을 확인하세요.', false],
    ['front_matter_identity_unsafe', 'identity_unsafe', '문서 머리말의 종류·번호를 안전하게 바꿀 수 없어 전환할 수 없습니다. 머리말을 고친 뒤 다시 전환하세요.', false],
    ['attachments_changed', 'attachment', '첨부 파일 때문에 전환할 수 없습니다. 아무것도 바뀌지 않았습니다. 첨부를 확인한 뒤 다시 전환하세요.', false],
    ['attachment_path_unsafe', 'attachment', '첨부 파일 때문에 전환할 수 없습니다. 아무것도 바뀌지 않았습니다. 첨부를 확인한 뒤 다시 전환하세요.', false],
  ])('shows the failure line of the 409 %s (failure.%s)', async (code, _kind, text, refreshes) => {
    const server = kindSwitchServer()
    server.refusal = httpError(409, { error: code, detail: 'x', doc_id: ROOT_R })
    const screen = await mountSwitch()
    await screen.pickOther()
    expect(screen.line().attributes('data-kind')).toBe('failure')
    expect(screen.line().text()).toBe(text)
    expect(screen.intents).toEqual(refreshes ? [{ kind: 'refresh-flow', flowId: FLOW }] : [])
  })
})
