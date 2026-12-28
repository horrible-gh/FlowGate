import { beforeEach, describe, expect, it } from 'vitest'
import {
  mergeConfirmButton,
  mergeOpenRequests,
  mergeQ,
  mergeWindowScreen,
  mountMergeWindow,
} from '@testkit/seed/features/designer/inspector/features/merge/mergeScreen'
import { mergeCard, mergeRefusal, mergeReply, mergeServer } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { mergeDone } from '@testkit/seed/features/designer/inspector/features/merge/mergeWire'
import { serverError } from '@testkit/network/httpErrors'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

const CHOOSE_SENTENCE = '자동으로 맞추지 못했습니다 · 남길 쪽을 정해 주세요.'

beforeEach(() => {
  fakeClock()
})

describe('the screen where a person must choose', () => {
  it('shows the file box with how each file overlaps, the AI button beside its AI select, then the two buttons', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({ files: [{ path: 'src/a.ts', resolved: false, kind: 'both' }, { path: 'server/attachments/routes.py', resolved: false, kind: 'deleted_latest' }] })])
    const wrapper = await mountMergeWindow(card)
    expect(mergeQ(wrapper, 'merge-box').classes()).not.toContain('is-info')
    const rows = wrapper.findAll('[data-test="merge-files"] .mz-fr')
    expect(rows.map((row) => row.find('code').text())).toEqual(['src/a.ts', 'server/attachments/routes.py'])
    expect(rows.map((row) => row.find('.mz-why').text())).toEqual(['양쪽 수정', '최신 코드에서 삭제'])
    expect(mergeQ(wrapper, 'merge-summary').text()).toBe(CHOOSE_SENTENCE)
    const [first, second] = wrapper.findAll('.mz-btns')
    expect(first.findAll('[data-test]').map((element) => element.attributes('data-test'))).toEqual(['merge-ai', 'merge-ai-provider'])
    expect(second.findAll('button').map((button) => button.attributes('data-test'))).toEqual(['merge-pick-open', 'merge-discard'])
    expect(mergeQ(wrapper, 'merge-merge').exists()).toBe(false)
    expect(mergeQ(wrapper, 'merge-meta').exists()).toBe(false)
  })

  it('gives the same sentence when no file was deleted', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply()])
    const wrapper = await mountMergeWindow(card)
    expect(mergeQ(wrapper, 'merge-summary').text()).toBe(CHOOSE_SENTENCE)
  })

  it('lists the cards waiting behind it and goes to one', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({ waiting_cards: [{ node_key: 'gn_2', title: '카드 첨부 탭 제거' }] })])
    const heard = mergeOpenRequests()
    const wrapper = await mountMergeWindow(card)
    expect(mergeQ(wrapper, 'merge-meta').text()).toContain('대기 중:')
    await mergeQ(wrapper, 'merge-waiting-card').trigger('click')
    expect(heard).toEqual([{ flowId: card.flow, nodeKey: 'gn_2' }])
  })

  it('starts the AI button with the card AI by default', async () => {
    const card = mergeCard()
    const server = mergeServer(card, [mergeReply()], [mergeReply({ state: 'catching_up', resolving: { run_id: 'run_9' }, actions: [], started_run_id: 'run_9' })])
    const wrapper = await mountMergeWindow(card)
    await waitUntil(() => {
      expect(wrapper.findAll('[data-test="merge-ai-provider"] option').map((option) => option.text())).toEqual(['Claude (이 카드 담당)', 'Codex'])
    })
    await mergeQ(wrapper, 'merge-ai').trigger('click')
    await waitUntil(() => mergeWindowScreen(wrapper) === 'catching_up')
    expect(server.actions()).toEqual([{ action: 'ai_resolve', expected_attempt_id: 'att_4' }])
    expect(mergeWindowScreen(wrapper)).toBe('catching_up')
  })

  it('starts the AI button with the AI picked in the select beside it', async () => {
    const card = mergeCard()
    const server = mergeServer(card, [mergeReply()], [mergeReply({ state: 'catching_up', resolving: { run_id: 'run_9' }, actions: [] })])
    const wrapper = await mountMergeWindow(card)
    await waitUntil(() => wrapper.findAll('[data-test="merge-ai-provider"] option').length === 2)
    await mergeQ(wrapper, 'merge-ai-provider').setValue('aip_y')
    await mergeQ(wrapper, 'merge-ai').trigger('click')
    await waitUntil(() => server.actions().length === 1)
    expect(server.actions()).toEqual([{ action: 'ai_resolve', expected_attempt_id: 'att_4', provider_id: 'aip_y' }])
  })

  it('offers the merge button and the discard button once the AI reconciled every file', async () => {
    const card = mergeCard()
    const server = mergeServer(card, [mergeReply({
      files: [{ path: 'a.ts', resolved: true }],
      session: { merge_id: 31, kind: 'graph_attempt_merge', review_state: 'resolved' },
      actions: ['ai_resolve', 'pick', 'merge', 'discard_rerun'],
    })], [mergeReply(mergeDone())])
    const wrapper = await mountMergeWindow(card)
    expect(mergeQ(wrapper, 'merge-summary').text()).toBe('모든 파일을 맞췄습니다. 확인 후 [병합]을 누르세요.')
    expect(wrapper.findAll('.mz-btns button').map((button) => button.attributes('data-test'))).toEqual(['merge-merge', 'merge-discard'])
    expect(wrapper.find('.mz-why').text()).toBe('맞춤')
    await mergeQ(wrapper, 'merge-merge').trigger('click')
    await waitUntil(() => mergeWindowScreen(wrapper) === 'merged')
    expect(mergeWindowScreen(wrapper)).toBe('merged')
    expect(server.actions()).toEqual([{ action: 'merge', expected_attempt_id: 'att_4' }])
  })

  it('asks once before it discards the result and runs again', async () => {
    const card = mergeCard()
    const server = mergeServer(card, [mergeReply()], [mergeReply({ state: 'hidden', actions: [] })])
    const wrapper = await mountMergeWindow(card)
    await mergeQ(wrapper, 'merge-discard').trigger('click')
    await settle()
    expect(server.actions()).toEqual([])
    expect(mergeConfirmButton().textContent?.trim()).toBe('버리고 다시 실행')
    mergeConfirmButton().click()
    await waitUntil(() => server.actions().length === 1)
    expect(server.actions()).toEqual([{ action: 'discard_rerun', expected_attempt_id: 'att_4' }])
  })

  it('shows the reason of a failed merge with the retry and discard buttons, and retries', async () => {
    const card = mergeCard()
    const server = mergeServer(
      card,
      [mergeReply({ state: 'failed', integration_status: 'failed', reason: 'verification_failed', files: [], actions: ['retry', 'discard_rerun'] })],
      [mergeReply({ state: 'waiting', integration_status: 'pending', reason: 'retry', files: [], actions: [] })],
    )
    const wrapper = await mountMergeWindow(card, { integrationStatus: 'failed' })
    expect(mergeQ(wrapper, 'merge-failed-text').text()).toBe('결과 파일 검증에 실패해 병합하지 않았습니다.')
    expect(wrapper.findAll('button').map((button) => button.attributes('data-test'))).toEqual(['merge-retry', 'merge-discard'])
    await mergeQ(wrapper, 'merge-retry').trigger('click')
    await waitUntil(() => server.actions().length === 1)
    expect(server.actions()).toEqual([{ action: 'retry', expected_attempt_id: 'att_4' }])
  })

  it('shows a refusal in words without its code, and reads the state again when it has moved', async () => {
    const card = mergeCard()
    const server = mergeServer(card, [mergeReply()], [mergeRefusal('group_busy', 'busy'), mergeRefusal('merge_state_changed', 'moved')])
    const wrapper = await mountMergeWindow(card)
    await mergeQ(wrapper, 'merge-ai').trigger('click')
    await waitUntil(() => mergeQ(wrapper, 'merge-error').exists())
    expect(mergeQ(wrapper, 'merge-error').text()).toBe('다른 병합이 그룹을 쓰고 있습니다. 잠시 뒤 다시 눌러 주세요.')
    const reads = server.reads().length
    await mergeQ(wrapper, 'merge-pick-open').trigger('click')
    await mergeQ(wrapper, 'merge-pick-submit').trigger('click')
    await waitUntil(() => server.actions().length === 2 && server.reads().length === reads + 1)
    expect(server.reads()).toHaveLength(reads + 1)
    expect(mergeQ(wrapper, 'merge-error').text()).toBe('상태가 바뀌었습니다. 최신 상태를 다시 읽었습니다.')
  })

  it('says a failed read failed and reads again on request', async () => {
    const card = mergeCard()
    mergeServer(card, [serverError(), mergeReply()])
    const wrapper = await mountMergeWindow(card)
    expect(mergeQ(wrapper, 'merge-read-failed').exists()).toBe(true)
    await wrapper.get('[data-test="merge-read-failed"] button').trigger('click')
    await waitUntil(() => !mergeQ(wrapper, 'merge-read-failed').exists())
    await waitUntil(() => mergeWindowScreen(wrapper) === 'needs_choice')
    expect(mergeQ(wrapper, 'merge-read-failed').exists()).toBe(false)
    expect(mergeWindowScreen(wrapper)).toBe('needs_choice')
  })
})
