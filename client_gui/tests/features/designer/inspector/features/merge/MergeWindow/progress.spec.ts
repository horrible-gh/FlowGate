import { beforeEach, describe, expect, it } from 'vitest'
import { mergeOpenRequests, mergeQ, mountMergeWindow } from '@testkit/seed/features/designer/inspector/features/merge/mergeScreen'
import { mergeCard, mergeReply, mergeServer } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { fakeClock } from '@testkit/time/fakeClock'

const PENDING = { integrationStatus: 'pending' }

beforeEach(() => {
  fakeClock()
})

describe('the waiting and catching-up screens of the merge window', () => {
  it('names the card it waits for, which has the conflict, and goes there', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({
      state: 'waiting',
      integration_status: 'pending',
      reason: 'session_busy',
      blocked_by: { node_key: 'gn_2', title: '승인 화면 정리', why: 'conflict' },
      files: [],
      actions: [],
    })])
    const heard = mergeOpenRequests()
    const wrapper = await mountMergeWindow(card, PENDING)
    expect(mergeQ(wrapper, 'merge-box').classes()).toContain('is-info')
    expect(mergeQ(wrapper, 'merge-waiting-text').text()).toBe('‘승인 화면 정리’ 충돌이 풀리면 이어서 병합합니다.')
    expect(mergeQ(wrapper, 'merge-waiting-text').find('b').text()).toBe('‘승인 화면 정리’')
    expect(mergeQ(wrapper, 'merge-go-blocked').text()).toBe('카드로 이동')
    expect(mergeQ(wrapper, 'merge-go-blocked').find('svg').exists()).toBe(true)
    await mergeQ(wrapper, 'merge-go-blocked').trigger('click')
    expect(heard).toEqual([{ flowId: card.flow, nodeKey: 'gn_2' }])
  })

  it('says it is its turn to wait when no card is named, with no button', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({ state: 'waiting', integration_status: 'pending', reason: 'approved', files: [], actions: [] })])
    const wrapper = await mountMergeWindow(card, PENDING)
    expect(mergeQ(wrapper, 'merge-waiting-text').text()).toBe('병합 차례를 기다리는 중입니다.')
    expect(mergeQ(wrapper, 'merge-go-blocked').exists()).toBe(false)
  })

  it('shows the progress bar and the step log of a card catching up, with no buttons', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({
      state: 'catching_up',
      resolving: { run_id: 'run_1' },
      files: [{ path: 'a.ts', resolved: true }, { path: 'b.ts', resolved: false }],
      actions: [],
    })])
    const wrapper = await mountMergeWindow(card)
    expect(mergeQ(wrapper, 'merge-box').classes()).toContain('is-info')
    expect(mergeQ(wrapper, 'merge-catching-up-text').text()).toBe('겹친 파일 2개를 AI가 맞추고, 검증한 뒤 병합합니다.')
    expect(wrapper.find('.mz-prog i').attributes('style')).toContain('width: 50%')
    const steps = wrapper.findAll('[data-test="merge-log"] > div')
    expect(steps.map((row) => row.attributes('data-step'))).toEqual(['ok', 'run', 'todo', 'todo'])
    expect(steps[1].text()).toContain('파일 2개 맞추기')
    expect(wrapper.findAll('button')).toHaveLength(0)
  })
})
