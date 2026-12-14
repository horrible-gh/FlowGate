import { describe, expect, it } from 'vitest'
import ConversationTimeline from '@/features/conversation/ConversationTimeline.vue'
import { elementSize } from '@testkit/browser/elementSize'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import type { TimelineItem } from '@/features/conversation/timeline'
import type { ConversationTurn } from '@/features/conversation/types'

// The log keeps following the newest message while its body is updated in place, and leaves a reader in history alone.
const turn = (seq: number, body: string): ConversationTurn => ({
  seq, speaker: 'ai', body, createdAt: '2026-11-09T09:00:00Z', displayName: 'Claude Opus 5.5',
})

function messageItem(seq: number, body: string): TimelineItem {
  return { kind: 'message', key: `turn:${seq}`, turn: turn(seq, body), pending: false, failed: false, localId: null }
}

async function mountTimeline() {
  const clock = fakeClock(undefined, { animationFrames: true })
  const { wrapper } = await mountApp(ConversationTimeline, {
    props: { items: [messageItem(1, 'q'), messageItem(2, '| a |')], status: 'ready', hasMoreBefore: false, loadingOlder: false,
      deciding: [], emptyText: '', chatId: 'c' },
  })
  const el = wrapper.get('[data-test="conv-log"]').element as HTMLElement
  elementSize(el, { height: 200, scrollHeight: 1000 })
  await settle()
  // Finish both initial paint frames before the reader changes scroll position.
  await clock.advance(32)
  expect(el.scrollTop).toBe(1000)
  return { wrapper, el, clock, grow: (height: number) => elementSize(el, { height: 200, scrollHeight: height }) }
}

describe('ConversationTimeline tail follow on an in-place body update', () => {
  it('keeps a reader at the bottom with the newest message as its body grows', async () => {
    const { wrapper, el, clock, grow } = await mountTimeline()
    el.scrollTop = 800
    await wrapper.get('[data-test="conv-log"]').trigger('scroll')
    grow(1600)
    await wrapper.setProps({ items: [messageItem(1, 'q'), messageItem(2, '| a |\n| --- |\n| 1 |')] })
    await settle()
    await clock.advance(32)
    expect(el.scrollTop).toBe(1600)
  })

  it('never moves a reader who scrolled up into history', async () => {
    const { wrapper, el, clock, grow } = await mountTimeline()
    el.scrollTop = 100
    await wrapper.get('[data-test="conv-log"]').trigger('scroll')
    grow(1600)
    await wrapper.setProps({ items: [messageItem(1, 'q'), messageItem(2, '| a |\n| --- |\n| 1 |')] })
    await settle()
    await clock.advance(32)
    expect(el.scrollTop).toBe(100)
  })
})
