import { beforeEach, describe, expect, it } from 'vitest'
import { mergeQ, mergeWindowScreen, mountMergeWindow } from '@testkit/seed/features/designer/inspector/features/merge/mergeScreen'
import { mergeCard, mergeReply, mergeServer } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { mergeDone } from '@testkit/seed/features/designer/inspector/features/merge/mergeWire'
import { fakeClock } from '@testkit/time/fakeClock'
import { waitUntil } from '@testkit/time/waitUntil'

beforeEach(() => {
  fakeClock()
})

describe('picking a side per file', () => {
  it('offers the AI, this card and the latest code per file, then merges as picked', async () => {
    const card = mergeCard()
    const server = mergeServer(card, [mergeReply()], [mergeReply(mergeDone())])
    const wrapper = await mountMergeWindow(card)
    await mergeQ(wrapper, 'merge-pick-open').trigger('click')
    const rows = wrapper.findAll('[data-test="merge-pick-list"] .mz-fr')
    expect(rows.map((row) => row.attributes('data-path'))).toEqual(['a.ts', 'b.ts'])
    expect(rows[0].findAll('.mz-pick button').map((button) => button.text())).toEqual(['AI에게', '이 카드', '최신 코드'])
    expect(rows[0].get('[data-test="merge-pick-ai"]').classes()).toContain('on')
    expect(wrapper.find('textarea').exists()).toBe(false)
    await rows[0].get('[data-test="merge-pick-card"]').trigger('click')
    await rows[1].get('[data-test="merge-pick-latest"]').trigger('click')
    expect(rows[0].get('[data-test="merge-pick-card"]').attributes('aria-checked')).toBe('true')
    expect(mergeQ(wrapper, 'merge-pick-submit').text()).toBe('이대로 맞추고 병합')
    await mergeQ(wrapper, 'merge-pick-submit').trigger('click')
    await waitUntil(() => mergeWindowScreen(wrapper) === 'merged')
    expect(mergeWindowScreen(wrapper)).toBe('merged')
    expect(server.actions()).toEqual([{
      action: 'pick',
      expected_attempt_id: 'att_4',
      files: [{ path: 'a.ts', side: 'card' }, { path: 'b.ts', side: 'latest' }],
    }])
    expect(mergeQ(wrapper, 'merge-box').classes()).toContain('is-ok')
  })

  it('does not let a person pick a side that deleted the file', async () => {
    const card = mergeCard()
    mergeServer(card, [mergeReply({ files: [{ path: 'gone.py', resolved: false, kind: 'deleted_latest' }] })])
    const wrapper = await mountMergeWindow(card)
    await mergeQ(wrapper, 'merge-pick-open').trigger('click')
    expect(mergeQ(wrapper, 'merge-pick-latest').attributes('disabled')).toBeDefined()
    expect(mergeQ(wrapper, 'merge-pick-card').attributes('disabled')).toBeUndefined()
    await mergeQ(wrapper, 'merge-pick-cancel').trigger('click')
    expect(mergeWindowScreen(wrapper)).toBe('needs_choice')
  })
})
