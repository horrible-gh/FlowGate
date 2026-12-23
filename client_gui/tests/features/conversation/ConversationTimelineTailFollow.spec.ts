import { describe, expect, it } from 'vitest'
import ConversationTimeline from '@/features/conversation/ConversationTimeline.vue'
import { elementSize } from '@testkit/browser/elementSize'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { buildTimeline, type TimelineItem } from '@/features/conversation/timeline'
import type { CommandRequestActivity, ConversationTurn } from '@/features/conversation/types'
import { bulkOf, evidence, evidences, times } from '@testkit/seed/features/conversation/fileRequests'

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

const command = (id: string, state: CommandRequestActivity['state']): CommandRequestActivity => ({
  kind: 'command', id, runId: 'run-1', createdAt: null, command: `npm ${id}`, state, anchor: { seq: 2, position: 'after', state: 'run_start' },
})
const withCommands = (...commands: CommandRequestActivity[]) => buildTimeline([turn(1, 'q'), turn(2, '| a |')], commands, [])

describe('ConversationTimeline tail follow on a command line counting in place', () => {
  // One more command, then a command waiting for approval: the line changes in place and its approval box opens.
  const steps = [withCommands(command('k1', 'succeeded'), command('k2', 'running')), withCommands(command('k1', 'succeeded'), command('k2', 'failed'), command('k3', 'pending_approval'))]

  it.each([[800, 1600], [100, 100]])('a reader at %i of 1000 is at %i after the changes', async (from, to) => {
    const { wrapper, el, clock, grow } = await mountTimeline()
    await wrapper.setProps({ items: withCommands(command('k1', 'running')) })
    await clock.advance(32)
    el.scrollTop = from
    await wrapper.get('[data-test="conv-log"]').trigger('scroll')
    grow(1600)
    for (const items of steps) {
      await wrapper.setProps({ items })
      await settle()
      await clock.advance(32)
      expect(wrapper.findAll('[data-test="tl-commands"]')).toHaveLength(1)
      expect(el.scrollTop).toBe(to)
    }
  })
})

describe('ConversationTimeline tail follow on a file request line changing in place', () => {
  const withRequests = (activity: ReturnType<typeof evidences>) => buildTimeline([turn(1, 'q'), turn(2, '| a |')], [activity], [])
  const waiting = times(3, evidence)
  const steps = [evidences(waiting, bulkOf({ processed: 1 })), evidences(waiting, bulkOf({ processed: 2 })), evidences(waiting, bulkOf({ state: 'finished', skipped: 1 }))]

  it.each([[800, 1600], [100, 100]])('keeps a reader at %i of 1000 at %i through waiting, progress and result', async (from, to) => {
    const { wrapper, el, clock, grow } = await mountTimeline()
    await wrapper.setProps({ items: withRequests(evidences(waiting)) })
    await clock.advance(32)
    const reader = wrapper.get('[data-test="conv-log"]')
    let height = 1600
    el.scrollTop = from
    await reader.trigger('scroll')
    for (const step of steps) {
      grow(height)
      await wrapper.setProps({ items: withRequests(step) })
      await settle()
      await clock.advance(32)
      expect(wrapper.findAll('[data-test="tl-file-requests"]')).toHaveLength(1)
      expect(el.scrollTop).toBe(from === 100 ? to : height)
      height += 100
    }
  })
})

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
