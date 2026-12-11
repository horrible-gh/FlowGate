import { describe, expect, it } from 'vitest'
import SplitPane from '@/components/ui/SplitPane.vue'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { mountApp } from '@testkit/mount/mountApp'
import { drag, moveTo, press, release } from '@testkit/seed/components/ui/mouseDrag'
import { settle } from '@testkit/time/settle'

// jsdom lays nothing out, so a container measures 0 until a test gives it a size with `elementSize`.
async function mountSplit(props: Record<string, unknown> = {}) {
  const { wrapper } = await mountApp(SplitPane, {
    props: { initialSize: 200, minSize: 80, secondMinSize: 80, ...props },
    slots: { first: '<div class="first">A</div>', second: '<div class="second">B</div>' },
  })
  return {
    wrapper,
    container: wrapper.get('.ui-splitpane').element as HTMLElement,
    first: wrapper.get('.ui-splitpane-pane--first').element as HTMLElement,
    separator: wrapper.get('[role="separator"]'),
  }
}
const emittedValues = (wrapper: { emitted: (name: string) => unknown[] | undefined }, name: string) => wrapper.emitted(name) as unknown[][]

describe('SplitPane', () => {
  it('renders both panes and a separator', async () => {
    const { wrapper } = await mountSplit()

    expect(wrapper.find('.first').exists()).toBe(true)
    expect(wrapper.find('.second').exists()).toBe(true)
    expect(wrapper.find('[role="separator"]').exists()).toBe(true)
  })

  it('defaults to a horizontal direction with a vertical splitter, as a row layout', async () => {
    const { wrapper, separator } = await mountSplit()

    expect(wrapper.find('.ui-splitpane').classes()).toContain('ui-splitpane--horizontal')
    expect(separator.attributes('aria-orientation')).toBe('vertical')
  })

  it('supports a vertical direction with a horizontal splitter, as a column layout', async () => {
    const { wrapper, separator } = await mountSplit({ direction: 'vertical' })

    expect(wrapper.find('.ui-splitpane').classes()).toContain('ui-splitpane--vertical')
    expect(separator.attributes('aria-orientation')).toBe('horizontal')
  })

  it('sizes the first pane from initialSize', async () => {
    const { first } = await mountSplit({ initialSize: 260 })

    expect(first.style.flex).toBe('0 0 260px')
  })

  it('drags the splitter to resize the first pane when horizontal', async () => {
    const { first, separator } = await mountSplit({ initialSize: 200 })

    drag(separator.element, { x: 300 }, { x: 350 })
    await settle()

    expect(first.style.flex).toBe('0 0 250px')
  })

  it('drags the splitter to resize the first pane when vertical', async () => {
    const { first, separator } = await mountSplit({ direction: 'vertical', initialSize: 200 })

    drag(separator.element, { y: 300 }, { y: 260 })
    await settle()

    expect(first.style.flex).toBe('0 0 160px')
  })

  it('clamps at minSize when dragged far past the minimum', async () => {
    const { first, separator } = await mountSplit({ initialSize: 200, minSize: 80 })

    drag(separator.element, { x: 500 }, { x: -1000 })
    await settle()

    expect(first.style.flex).toBe('0 0 80px')
  })

  it('clamps at maxSize when dragged far past the maximum', async () => {
    const { first, separator } = await mountSplit({ initialSize: 200, maxSize: 400 })

    drag(separator.element, { x: 0 }, { x: 5000 })
    await settle()

    expect(first.style.flex).toBe('0 0 400px')
  })

  it('clamps against the container so the second pane keeps secondMinSize', async () => {
    const { container, first, separator } = await mountSplit({ initialSize: 200, secondMinSize: 100, maxSize: 900 })
    elementSize(container, { width: 500 })

    drag(separator.element, { x: 0 }, { x: 5000 })
    await settle()

    // container 500 - secondMinSize 100 - splitter thickness 6 = 394
    expect(first.style.flex).toBe('0 0 394px')
  })

  it('emits resize during a drag and resize-end once it is released', async () => {
    const { wrapper, separator } = await mountSplit({ initialSize: 200 })

    press(separator.element, { x: 0 })
    moveTo({ x: 20 })
    moveTo({ x: 40 })
    expect(wrapper.emitted('resize')).toHaveLength(2)
    expect(wrapper.emitted('update:size')).toHaveLength(2)
    expect(wrapper.emitted('resize-end')).toBeUndefined()

    release()
    expect(wrapper.emitted('resize-end')).toHaveLength(1)
    expect(emittedValues(wrapper, 'resize-end')[0][0]).toBe(240)
  })

  it('resizes by the arrow keys on the separator and fires resize-end at once', async () => {
    const { wrapper, separator } = await mountSplit({ initialSize: 200, step: 10 })

    await separator.trigger('keydown', { key: 'ArrowRight' })
    expect(emittedValues(wrapper, 'resize')[0][0]).toBe(210)
    expect(emittedValues(wrapper, 'resize-end')[0][0]).toBe(210)

    await separator.trigger('keydown', { key: 'ArrowLeft' })
    expect(emittedValues(wrapper, 'resize')[1][0]).toBe(200)
  })

  it('resizes by the up and down arrow keys when vertical', async () => {
    const { wrapper, separator } = await mountSplit({ direction: 'vertical', initialSize: 200, step: 10 })

    await separator.trigger('keydown', { key: 'ArrowDown' })

    expect(emittedValues(wrapper, 'resize')[0][0]).toBe(210)
  })

  it('exposes role=separator and aria-orientation for accessibility', async () => {
    const { separator } = await mountSplit()

    expect(separator.attributes('aria-orientation')).toBeDefined()
    expect(separator.attributes('aria-valuenow')).toBe('200')
    expect(separator.attributes('aria-valuemin')).toBe('80')
  })

  it('removes its document listeners once a drag ends, so no mouse move afterwards has any effect', async () => {
    const { first, separator } = await mountSplit({ initialSize: 200 })

    drag(separator.element, { x: 0 }, { x: 20 })
    await settle()
    const sizeAfterFirstDrag = first.style.flex

    // A further mouse move with no new press must change nothing.
    moveTo({ x: 999 })
    await settle()
    expect(first.style.flex).toBe(sizeAfterFirstDrag)
  })

  it('does not throw and stops reacting to a window resize after unmount', async () => {
    const { wrapper } = await mountSplit()
    wrapper.unmount()

    expect(() => window.dispatchEvent(new Event('resize'))).not.toThrow()
  })

  it('observes its own container with a ResizeObserver on mount and disconnects on unmount', async () => {
    const observers = resizeObserverFake()
    const { wrapper, container } = await mountSplit()

    expect(observers.observed()).toHaveLength(1)
    expect(observers.observed()[0]).toBe(container)

    wrapper.unmount()
    expect(observers.observed()).toEqual([])
  })

  it('re-clamps the first pane when the parent shrinks without any window resize event', async () => {
    const observers = resizeObserverFake()
    const { container, first } = await mountSplit({ initialSize: 300, secondMinSize: 100, maxSize: 900 })

    // A parent-driven resize (flex, grid or a sidebar) changes the container's own size and fires no window resize.
    elementSize(container, { width: 320 })
    observers.resize(container, { width: 320, height: 0 })
    await settle()

    // 320 - secondMinSize 100 - splitter 6 = 214, below the current first size of 300.
    expect(first.style.flex).toBe('0 0 214px')
  })

  it('updates aria-valuemax reactively when the container resizes through the observer', async () => {
    const observers = resizeObserverFake()
    const { container, separator } = await mountSplit({ initialSize: 200, secondMinSize: 100, maxSize: 900 })

    elementSize(container, { width: 500 })
    observers.resize(container, { width: 500, height: 0 })
    await settle()

    // 500 - 100 - 6 = 394, which a maximum with no reactive dependency on the measured size would never show.
    expect(separator.attributes('aria-valuemax')).toBe('394')
  })

  it('updates aria-valuemax and the End-key bound after a window resize shrinks the container', async () => {
    const { container, first, separator } = await mountSplit({ initialSize: 200, secondMinSize: 100, maxSize: 900, step: 10 })

    elementSize(container, { width: 260 })
    window.dispatchEvent(new Event('resize'))
    await settle()

    // 260 - 100 - 6 = 154
    expect(separator.attributes('aria-valuemax')).toBe('154')

    await separator.trigger('keydown', { key: 'End' })
    expect(first.style.flex).toBe('0 0 154px')
  })

  it('ignores a mousedown with a non-primary button on the splitter, so no drag starts on a right or middle click', async () => {
    const { first, separator } = await mountSplit({ initialSize: 200 })

    for (const button of [2, 1]) {
      drag(separator.element, { x: 0 }, { x: 500 }, button)
      await settle()
      expect(first.style.flex).toBe('0 0 200px')
    }
  })

  it('suppresses text selection during a primary-button drag and restores it afterwards', async () => {
    const { separator } = await mountSplit({ initialSize: 200 })
    document.body.style.userSelect = ''

    press(separator.element, { x: 0 })
    expect(document.body.style.userSelect).toBe('none')

    release()
    expect(document.body.style.userSelect).toBe('')
  })

  it('keeps minSize authoritative when maxSize is smaller, for the initial size, a drag, Home and End', async () => {
    const observers = resizeObserverFake()
    const { container, first, separator } = await mountSplit({ initialSize: 20, minSize: 100, maxSize: 50, secondMinSize: 80 })
    elementSize(container, { width: 500 })
    observers.resize(container, { width: 500, height: 0 })
    await settle()

    expect(Number(separator.attributes('aria-valuemax'))).toBeGreaterThanOrEqual(Number(separator.attributes('aria-valuemin')))
    expect(first.style.flex).toBe('0 0 100px')

    drag(separator.element, { x: 100 }, { x: -1000 })
    await settle()
    expect(first.style.flex).toBe('0 0 100px')

    await separator.trigger('keydown', { key: 'Home' })
    expect(first.style.flex).toBe('0 0 100px')
    await separator.trigger('keydown', { key: 'End' })
    expect(first.style.flex).toBe('0 0 100px')
  })
})
