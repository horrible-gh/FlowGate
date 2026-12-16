import { describe, expect, it } from 'vitest'
import type { FlowGraphNodeRun } from '@/features/designer/center/graph/flowGraph'
import { tabLabels } from '@testkit/seed/features/designer/inspector/frameFixtures'
import { mergeQ, mountMergeFrame } from '@testkit/seed/features/designer/inspector/features/merge/mergeScreen'
import { mergeCard, mergeReply, mergeServer } from '@testkit/seed/features/designer/inspector/features/merge/mergeServer'
import { mergeDone } from '@testkit/seed/features/designer/inspector/features/merge/mergeWire'

const FIXED_TABS = ['문서', '설정', 'AI', 'Q&A']

describe('the merge row of the card', () => {
  it.each([
    ['a card with no run', null],
    ['a run with no integration status', { integrationStatus: null }],
    ['an integrated run', { integrationStatus: 'integrated' }],
  ] as [string, Partial<FlowGraphNodeRun> | null][])('shows no empty row for %s', async (_name, run) => {
    const card = mergeCard()
    mergeServer(card, [mergeReply(mergeDone())])
    const wrapper = await mountMergeFrame(card, run)
    expect(mergeQ(wrapper, 'merge-row').exists()).toBe(false)
    expect(tabLabels(wrapper)).toEqual(FIXED_TABS)
  })

  it.each([['pending', 'info'], ['integrating', 'info'], ['conflict', 'danger'], ['failed', 'danger']])('shows a %s row in the %s tone without a description', async (status, tone) => {
    const card = mergeCard()
    mergeServer(card, [mergeReply()])
    const wrapper = await mountMergeFrame(card, { integrationStatus: status })
    const row = mergeQ(wrapper, 'merge-row')
    expect(row.exists()).toBe(true)
    expect(row.get('[data-test="inspector-slot-state"]').attributes('data-tone')).toBe(tone)
    expect(row.find('.inspector-slot-summary').exists()).toBe(false)
    expect(row.findAll('button')).toHaveLength(2)
    expect(tabLabels(wrapper)).toEqual(FIXED_TABS)
  })
})
