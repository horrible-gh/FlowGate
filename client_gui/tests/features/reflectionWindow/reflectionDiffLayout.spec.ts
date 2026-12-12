import type { VueWrapper } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { layHorizontal, layVertical, panesOf } from '@testkit/seed/features/reflectionWindow/diffLayout'
import { currentNumbers, openDiff, positionOf, side, texts } from '@testkit/seed/features/reflectionWindow/diffWindow'
import { settle } from '@testkit/time/settle'

// The window scrolls to the current change with a layout: sideways to the changed part that is off screen, down to the
// change and level on both sides near the end, and the marks beside the scrollbar that would overlap are drawn as one.
// jsdom has no layout, so the panes are given one after the window has drawn them, and a click on the mark of a change
// reveals it again.
const scrollLefts = (wrapper: VueWrapper) => panesOf(wrapper).map((pane) => pane.scrollLeft)
const long = 'x'.repeat(200)
// the changed part after the 200 common characters starts at 54 + 7 × 200 = 1454 px; the pane shows 300 px

async function revealAgain(wrapper: VueWrapper): Promise<void> {
  await wrapper.get('[data-test="reflection-diff-marker"]').trigger('click')
  await settle()
}

describe('reflection diff window sideways', () => {
  it('scrolls both sides to a changed character that is off screen next to an added line', async () => {
    const wrapper = await openDiff(`keep\n${long}a\nkeep`, `keep\n${long}b\nadded\nkeep`)
    layHorizontal(wrapper)
    await revealAgain(wrapper)
    expect(positionOf(wrapper)).toBe('변경 1/1')
    expect(scrollLefts(wrapper)).toEqual([1454 - 80, 1454 - 80])
  })

  it('scrolls both sides to the second line when the first line\'s change is in view and the second line\'s is off screen', async () => {
    const wrapper = await openDiff(`keep\nkey = 1\n${long}c\nkeep`, `keep\nkey = 2\n${long}d\nkeep`)
    layHorizontal(wrapper)
    await revealAgain(wrapper)
    expect(positionOf(wrapper)).toBe('변경 1/1')
    expect(wrapper.findAll('[data-side="after"] .is-current [data-test="reflection-diff-inline"]').map((mark) => mark.text())).toEqual(['2', 'd'])
    expect(scrollLefts(wrapper)).toEqual([1454 - 80, 1454 - 80])
  })

  it('does not scroll sideways when every change is in view from the line start', async () => {
    const wrapper = await openDiff('keep\nkey = 1\nkeep', 'keep\nkey = 2\nkeep')
    layHorizontal(wrapper)
    await revealAgain(wrapper)
    expect(scrollLefts(wrapper)).toEqual([0, 0])
  })
})

describe('reflection diff window scrolling to the last change', () => {
  // 20 lines, changes at lines 1, 5, 9, 13, 17, 20: nothing folds, 20 rows of 19 px after 6 px padding (392 px in all);
  // the last change's row starts at 6 + 19 × 19 = 367 px. A pane is 100 px high, less 16 px for a note line under it.
  const twenty = () => texts([1, 5, 9, 13, 17, 20], 20)
  const heights = (wrapper: VueWrapper) => panesOf(wrapper).map((pane) => pane.scrollHeight - pane.clientHeight)
  const tops = (wrapper: VueWrapper) => panesOf(wrapper).map((pane) => pane.scrollTop)

  async function toLast(wrapper: VueWrapper): Promise<void> {
    while (wrapper.get('[data-test="reflection-diff-next"]').attributes('disabled') === undefined) {
      await wrapper.get('[data-test="reflection-diff-next"]').trigger('click')
    }
    await settle()
    expect(positionOf(wrapper)).toBe('변경 6/6')
  }

  it('keeps an unseen note line on the side that is not cut short, scrolls both sides as far and stops them level', async () => {
    const [before, after] = twenty()
    const wrapper = await openDiff(before, after, { after: { ...side(after), truncated: true } })
    layVertical(wrapper, (pane) => (pane.closest('section')?.querySelector('.reflection-diff-truncated') ? 16 : 0))
    expect(wrapper.find('[data-side="before"] [data-test="reflection-diff-truncated"]').exists()).toBe(false)
    expect(wrapper.find('[data-side="after"] [data-test="reflection-diff-truncated"]').exists()).toBe(true)
    const space = wrapper.get('[data-side="before"] [data-test="reflection-diff-truncated-space"]')
    expect(space.attributes('aria-hidden')).toBe('true')
    expect(space.classes()).toContain('is-space')
    expect(wrapper.find('[data-side="after"] [data-test="reflection-diff-truncated-space"]').exists()).toBe(false)
    expect(panesOf(wrapper).map((pane) => pane.firstElementChild?.children.length)).toEqual([20, 20])
    // both panes 84 px: the same furthest scroll 392 − 84 = 308
    expect(heights(wrapper)).toEqual([308, 308])
    await toLast(wrapper)
    // 367 − 28 = 339 is past the end: both stop at 308
    expect(tops(wrapper)).toEqual([308, 308])
  })

  it('shows no note line on either side when no side is cut short', async () => {
    const wrapper = await openDiff(...twenty())
    expect(wrapper.find('[data-test="reflection-diff-truncated"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="reflection-diff-truncated-space"]').exists()).toBe(false)
  })

  it('stops both panes where the nearer one can go when they still differ in height near the end', async () => {
    const wrapper = await openDiff(...twenty())
    layVertical(wrapper, (pane) => (pane.closest('section')?.getAttribute('data-side') === 'after' ? 15 : 0))
    // furthest scroll: before 392 − 100 = 292, after 392 − 85 = 307
    expect(heights(wrapper)).toEqual([292, 307])
    await toLast(wrapper)
    expect(tops(wrapper)).toEqual([292, 292])
  })
})

describe('reflection diff window marks in a short strip', () => {
  it('draws marks that would overlap as one and goes to its next change with each click on it', async () => {
    // shown items: 19; the changes at lines 179 and 181 are 2 items apart (about 2 px in a 20 px strip), line 300 is far
    const observers = resizeObserverFake()
    const wrapper = await openDiff(...texts([179, 181, 300]))
    const overview = wrapper.get('[data-test="reflection-diff-overview"]').element
    elementSize(overview, { height: 20 })
    observers.resize(overview, { width: 12, height: 20 })
    await settle()
    const markers = () => wrapper.findAll('[data-test="reflection-diff-marker"]')
    expect(markers().map((mark) => [mark.attributes('data-first'), mark.attributes('data-last')])).toEqual([['0', '1'], ['2', '2']])
    expect(markers()[0].attributes('title')).toBe('변경 1~2 · 누르면 변경 2로 이동')
    await markers()[0].trigger('click')
    expect(positionOf(wrapper)).toBe('변경 2/3')
    expect(currentNumbers(wrapper)).toEqual(['181'])
    await markers()[0].trigger('click')
    expect(positionOf(wrapper)).toBe('변경 1/3')
    await markers()[1].trigger('click')
    expect(positionOf(wrapper)).toBe('변경 3/3')
    expect(markers()[1].classes()).toContain('is-current')
  })
})
