// Mounts the participant strip with measured widths (jsdom measures every element as 0) and lets a test change them.
import type { VueWrapper } from '@vue/test-utils'
import ConversationParticipants from '@/features/conversation/ConversationParticipants.vue'
import type { ConversationParticipant } from '@/features/conversation/types'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake, type ResizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'

/** The first one is a person, the others are AI models. */
export function people(count: number): ConversationParticipant[] {
  return Array.from({ length: count }, (_, i) => ({
    key: `ai:fixture-${i}`, kind: i === 0 ? 'user' : 'ai', displayName: `Model ${i}`, lastReadSeq: i + 10,
  }))
}

/** `width` is the room of the strip, `chip` the width every chip has when it is measured. */
export interface StripLayout {
  width: number
  chip: number
}

export interface MountedStrip {
  wrapper: VueWrapper
  layout: StripLayout
  observers: ResizeObserverFake
  /** Give the elements that exist now their sizes from `layout` and tell the strip its size changed. */
  fit: () => Promise<void>
}

const rectOf = (width: number) => ({ x: 0, y: 0, left: 0, top: 0, right: width, bottom: 21, width, height: 21, toJSON: () => ({}) }) as DOMRect

/**
 * The strip measures hidden copies of its chips and the "+N" button, and reads the gap between chips from the style.
 * The sizes are given to those elements; a new chip (a changed participant list) gets its size on the next `fit()`.
 */
export async function mountStrip(count: number, layout: StripLayout): Promise<MountedStrip> {
  const observers = resizeObserverFake()
  const style = document.createElement('style')
  style.textContent = '.conv-people-track { column-gap: 5px; }'
  document.head.append(style)
  const { wrapper } = await mountApp(ConversationParticipants, { props: { participants: people(count) } })
  const strip: MountedStrip = {
    wrapper,
    layout,
    observers,
    fit: async () => {
      const track = wrapper.find('.conv-people-track')
      if (!track.exists()) return
      elementSize(track.element, { width: strip.layout.width, height: 21 })
      for (const chip of wrapper.findAll('.conv-people-measure-chips > .conv-person')) {
        elementSize(chip.element, { width: strip.layout.chip, height: 21 })
      }
      // The strip writes "+N" into this copy before it measures it: two digits are wider than one.
      const probe = wrapper.get('.conv-people-measure > .conv-people-more').element
      Object.defineProperty(probe, 'getBoundingClientRect', {
        configurable: true,
        value: () => rectOf((probe.textContent?.trim().length ?? 0) > 2 ? 40 : 32),
      })
      observers.resize(track.element, { width: strip.layout.width, height: 21 })
      await settle()
    },
  }
  await strip.fit()
  return strip
}
