import { describe, expect, it } from 'vitest'
import { INSPECTOR_REFRESH_COALESCE_MS } from '@/features/project/useInspectorResource'
import { fakeClock } from '@testkit/time/fakeClock'
import { restoreConnection } from '@testkit/seed/shared/connectionRestore'
import { httpError, networkError } from '@testkit/network/httpErrors'
import {
  SEQUENCE_FLOW,
  SEQUENCE_NODES,
  SEQUENCE_ROOT,
  movedTarget,
  saveBodyOf,
  sequenceTarget,
  serveSequenceSettings,
} from '@testkit/seed/features/designer/inspector/features/settings/sequenceSettingsServer'
import {
  choose,
  failureOf,
  hintOf,
  isDisabled,
  mountSettingsTab,
  refreshesOf,
  selectOf,
  valueOf,
} from '@testkit/seed/features/designer/inspector/features/settings/sequenceSettingsScreen'
import { settle } from '@testkit/time/settle'

const { pending: PENDING, report: REPORT } = SEQUENCE_NODES

describe('settings tab on a sequence step: saving at once', () => {
  it('picking a value saves it: the rows are read again first, the PATCH holds every row with its item_id and fields as read', async () => {
    const server = serveSequenceSettings()
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(PENDING))
    const readsBefore = server.sequence.requests.length
    await choose(w, 'provider', 'aip_opus')
    // Read again right before the save and again after it.
    expect(server.sequence.requests.length).toBe(readsBefore + 2)
    expect(server.save.requests).toHaveLength(1)
    const body = saveBodyOf(server.save.requests[0]!)
    expect(body.doc_id).toBe(SEQUENCE_ROOT)
    expect(body.items.map((item) => item.item_id)).toEqual([124, 125, 126, 127])
    expect(body.items[2]).toEqual({
      item_id: 126,
      type: 'T',
      label: '작업지시',
      note: 'T#2 지시 메모',
      source_doc_id: `${SEQUENCE_FLOW}.0003-WP`,
      source_revision_no: 2,
      source_wp_card_id: 'c_t2',
      provider_id: 'aip_opus',
      provider_display_name: 'Claude Opus',
      review_count: 2,
      reviewer_provider_id: 'aip_sonnet',
      reviewer_provider_display_name: 'Claude Sonnet',
      pre_instruction_text: '먼저 읽을 것',
      pre_instruction_attachment: { name: 'spec.md', size: 12 },
    })
    // The other rows go back exactly as read.
    expect(body.items[0]).toMatchObject({ item_id: 124, provider_id: 'aip_haiku', note: 'T#1 지시', review_count: 0 })
    expect(body.items[3]).toMatchObject({ item_id: 127, provider_id: null, note: 'T#2 결과', review_count: 0 })
    // No saved line: the value itself is the answer.
    expect(w.text()).not.toContain('저장했습니다')
    expect(failureOf(w, 'run_ai')).toBeNull()
  })

  it('after the save the Canvas is read again; until the Node finds its row under the new id the saved values stay shown (off)', async () => {
    const server = serveSequenceSettings()
    const { wrapper: w, intents } = await mountSettingsTab(sequenceTarget(PENDING))
    await choose(w, 'provider', 'aip_opus')
    expect(refreshesOf(intents)).toBe(1)
    const moved = server.state.rows.find((stored) => stored.item_seq > 7 && stored.type === 'T')!
    expect(moved.item_id).not.toBe(126)
    expect(moved.provider_id).toBe('aip_opus')
    // No "reading the Canvas again" line: the form stays, showing the saved value, off.
    expect(w.find('[data-test="inspector-pane-state"]').exists()).toBe(false)
    expect(valueOf(w, 'provider')).toBe('aip_opus')
    expect(isDisabled(selectOf(w, 'provider'))).toBe(true)
    expect(hintOf(selectOf(w, 'provider'))).toBe('단계 목록을 다시 읽는 중')
    expect(refreshesOf(intents)).toBe(1)
    await w.setProps({ target: movedTarget(PENDING, moved.item_id) })
    await settle(3)
    expect(valueOf(w, 'provider')).toBe('aip_opus')
    expect(isDisabled(selectOf(w, 'provider'))).toBe(false)
    expect(refreshesOf(intents)).toBe(1)
    // The next change goes from the new row.
    await choose(w, 'reviewCount', '1')
    expect(server.save.requests).toHaveLength(2)
    expect(saveBodyOf(server.save.requests[1]!).items.find((item) => item.item_id === moved.item_id)).toMatchObject({ provider_id: 'aip_opus', review_count: 1 })
  })

  it('a protected pending report row is saved in place (same id): its row stays found', async () => {
    const server = serveSequenceSettings()
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(REPORT))
    await choose(w, 'reviewCount', '1')
    await choose(w, 'reviewer', 'aip_opus')
    expect(server.save.requests).toHaveLength(2)
    expect(saveBodyOf(server.save.requests[1]!).items[1]).toMatchObject({ item_id: 125, review_count: 1, reviewer_provider_id: 'aip_opus', reviewer_provider_display_name: 'Claude Opus', note: 'T#1 결과' })
    expect(server.state.rows.find((stored) => stored.item_id === 125)).toMatchObject({ review_count: 1, reviewer_provider_id: 'aip_opus' })
    expect(valueOf(w, 'reviewCount')).toBe('1')
    expect(valueOf(w, 'reviewer')).toBe('aip_opus')
    expect(isDisabled(selectOf(w, 'provider'))).toBe(false)
  })

  it('a default pick sends the AI and its name as null', async () => {
    const server = serveSequenceSettings()
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(REPORT))
    await choose(w, 'provider', '')
    expect(saveBodyOf(server.save.requests[0]!).items[1]).toMatchObject({ provider_id: null, provider_display_name: null })
  })

  it('while the save and the read after it run, the fields are off (the reason a tooltip); a second pick sends nothing', async () => {
    const server = serveSequenceSettings()
    const release = server.holdNextSave()
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(REPORT))
    void selectOf(w, 'provider').setValue('aip_opus')
    await settle(3)
    expect(isDisabled(selectOf(w, 'provider'))).toBe(true)
    expect(hintOf(selectOf(w, 'provider'))).toBe('저장하는 중')
    await selectOf(w, 'reviewCount').setValue('3')
    await settle(3)
    release()
    await settle(3)
    expect(server.save.requests).toHaveLength(1)
    expect(saveBodyOf(server.save.requests[0]!).items[1]).toMatchObject({ provider_id: 'aip_opus', review_count: 0 })
    expect(isDisabled(selectOf(w, 'provider'))).toBe(false)
  })

  it('the row started between the read and the save: nothing is sent, a red ! says why, the Canvas is read again', async () => {
    const server = serveSequenceSettings()
    const { wrapper: w, intents } = await mountSettingsTab(sequenceTarget(PENDING))
    server.state.rows[2] = { ...server.state.rows[2]!, status: 'in_progress', protected: true }
    await choose(w, 'provider', 'aip_opus')
    expect(server.save.requests).toHaveLength(0)
    expect(failureOf(w, 'run_ai')).toBe('단계 목록이 바뀌어 저장되지 않았습니다')
    expect(w.get('[data-test="inspector-failure-icon"]').attributes('aria-label')).toBe('저장 실패')
    expect(w.get('[data-test="inspector-failure-icon"]').text()).toBe('')
    expect(refreshesOf(intents)).toBe(1)
    expect(w.find('[data-test="inspector-lock-note"]').text()).toBe('🔒 실행 중')
    expect(valueOf(w, 'provider')).toBe('aip_haiku')
    expect(isDisabled(selectOf(w, 'provider'))).toBe(true)
  })

  it.each([
    ['409 sequence_item_stale', httpError(409, { error: 'sequence_item_stale', item_id: 126 }), '단계 목록이 바뀌어 저장되지 않았습니다', 1],
    ['409 protected_row_modified', httpError(409, { error: 'protected_row_modified', item_id: 125 }), '단계 목록이 바뀌어 저장되지 않았습니다', 1],
    [
      '409 flow_owned_by_graph',
      httpError(409, { error: 'flow_owned_by_graph', doc_id: SEQUENCE_ROOT, group_id: SEQUENCE_FLOW, graph_revision_no: 1 }),
      '이 플로우의 단계로는 저장할 수 없습니다',
      0,
    ],
    ['400 sequence_not_decided', httpError(400, { error: 'sequence_not_decided', doc_id: SEQUENCE_ROOT }), '워크플로가 결정되지 않았습니다', 0],
    ['422 note_too_long', httpError(422, { error: 'note_too_long', max: 1000, length: 1200, item_index: 2 }), '저장할 수 없는 값입니다', 0],
    ['403', httpError(403, { error: 'workflow_sequence_edit_token_mismatch' }), '권한이 없습니다', 0],
    ['500', httpError(500, { error: 'internal_error' }), '저장하지 못했습니다', 0],
    ['network', networkError(), '서버에 연결하지 못했습니다', 0],
  ])('a refused save (%s): a red ! beside the field says why, the rows are read again and the field shows what the server holds', async (_label, refusal, text, canvasReads) => {
    const clock = fakeClock()
    const server = serveSequenceSettings()
    const { wrapper: w, intents } = await mountSettingsTab(sequenceTarget(PENDING))
    server.refuse('save', refusal)
    const readsBefore = server.sequence.requests.length
    await choose(w, 'provider', 'aip_opus')
    expect(failureOf(w, 'run_ai')).toBe(text)
    expect(failureOf(w, 'review_count')).toBeNull()
    await restoreConnection(clock)
    await settle(3)
    expect(server.sequence.requests.length).toBe(readsBefore + 2)
    expect(refreshesOf(intents)).toBe(canvasReads)
    // Saved at once: the refused value is not kept.
    expect(valueOf(w, 'provider')).toBe('aip_haiku')
    expect(w.text()).not.toContain(text)
    // Once the server accepts, the next change goes through and the ! goes.
    await choose(w, 'provider', 'aip_opus')
    expect(saveBodyOf(server.save.requests.at(-1)!).items.find((item) => item.item_id === 126)).toMatchObject({ provider_id: 'aip_opus' })
    expect(failureOf(w, 'run_ai')).toBeNull()
  })

  it('409 group_disposed: the ! and everything off (disposed) until the Node changes', async () => {
    const server = serveSequenceSettings()
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(PENDING))
    server.refuse('save', httpError(409, { error: 'group_disposed', doc_id: SEQUENCE_ROOT }))
    await choose(w, 'provider', 'aip_opus')
    expect(failureOf(w, 'run_ai')).toBe('폐기된 그룹이라 저장되지 않았습니다')
    expect(isDisabled(selectOf(w, 'provider'))).toBe(true)
    expect(hintOf(selectOf(w, 'provider'))).toBe('폐기된 그룹')
    await w.setProps({ target: sequenceTarget(REPORT) })
    await settle(3)
    expect(failureOf(w, 'run_ai')).toBeNull()
    expect(isDisabled(selectOf(w, 'provider'))).toBe(false)
  })

  it('423 (an AI run took the group after the read): the AI running reason; ai_invoke_finished opens it again', async () => {
    const clock = fakeClock()
    const server = serveSequenceSettings()
    const { wrapper: w, frames } = await mountSettingsTab(sequenceTarget(PENDING))
    frames.open()
    server.refuse('save', httpError(423, { error: { code: 'GROUP_AI_RUN_LOCKED', message: 'm', run_live: true } }))
    await choose(w, 'provider', 'aip_opus')
    expect(failureOf(w, 'run_ai')).toBe('AI 실행 중이라 저장되지 않았습니다')
    expect(hintOf(selectOf(w, 'provider'))).toBe('AI 실행 중')
    frames.emit('ai_invoke_finished', { groupId: SEQUENCE_FLOW, docId: `${SEQUENCE_FLOW}.0004-T` })
    await clock.advance(INSPECTOR_REFRESH_COALESCE_MS)
    await settle(3)
    expect(isDisabled(selectOf(w, 'provider'))).toBe(false)
    await choose(w, 'provider', 'aip_opus')
    expect(saveBodyOf(server.save.requests.at(-1)!).items[2]).toMatchObject({ provider_id: 'aip_opus' })
  })
})

describe('settings tab on a sequence step: a Node change', () => {
  it('a Node change shows the new Node’s row (one Flow read) and drops the refusal of the old one', async () => {
    const server = serveSequenceSettings()
    const { wrapper: w } = await mountSettingsTab(sequenceTarget(PENDING))
    server.refuse('save', networkError())
    await choose(w, 'provider', 'aip_opus')
    expect(failureOf(w, 'run_ai')).not.toBeNull()
    const reads = server.sequence.requests.length
    await w.setProps({ target: sequenceTarget(REPORT) })
    await settle(3)
    expect(valueOf(w, 'provider')).toBe('aip_haiku')
    expect(failureOf(w, 'run_ai')).toBeNull()
    expect(server.sequence.requests.length).toBe(reads)
  })
})
