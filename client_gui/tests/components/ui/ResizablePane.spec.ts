import { describe, expect, it } from 'vitest'
import ResizablePane from '@/components/ui/ResizablePane.vue'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { viewportSize } from '@testkit/browser/viewportSize'
import { mountApp } from '@testkit/mount/mountApp'
import { drag, moveTo, press, release } from '@testkit/seed/components/ui/mouseDrag'
import { settle } from '@testkit/time/settle'

// jsdom lays nothing out, so every rectangle reads as zero unless a test gives an element a place with `elementSize`.
async function mountPane(props: Record<string, unknown> = {}) {
  const { wrapper } = await mountApp(ResizablePane, {
    props: { initialSize: 240, minSize: 80, ...props },
    slots: { default: '<div class="body">content</div>' },
  })
  const root = wrapper.get('.ui-resizablepane').element as HTMLElement
  return { wrapper, root, parent: root.parentElement as HTMLElement, handle: wrapper.find('.ui-resizablepane-handle') }
}
const resized = (wrapper: { emitted: (name: string) => unknown[] | undefined }, name: 'resize' | 'resize-end') => wrapper.emitted(name) as unknown[][]

describe('ResizablePane', () => {
  it('renders its slot content and a resize handle by default', async () => {
    const { wrapper } = await mountPane()

    expect(wrapper.find('.body').exists()).toBe(true)
    expect(wrapper.find('.ui-resizablepane-handle').exists()).toBe(true)
  })

  it('renders no handle when resizable is false, so resizing is impossible and not merely disabled', async () => {
    const { wrapper } = await mountPane({ resizable: false })

    expect(wrapper.find('.ui-resizablepane-handle').exists()).toBe(false)
  })

  it('sizes from initialSize as a width for a right edge', async () => {
    const { root } = await mountPane({ edge: 'right', initialSize: 260 })

    expect(root.style.width).toBe('260px')
  })

  it('sizes from initialSize as a height for a bottom edge', async () => {
    const { root } = await mountPane({ edge: 'bottom', initialSize: 180 })

    expect(root.style.height).toBe('180px')
  })

  it('grows when a right-edge handle is dragged to the right', async () => {
    const { root, handle } = await mountPane({ edge: 'right', initialSize: 240 })

    drag(handle.element, { x: 400 }, { x: 460 })
    await settle()

    expect(root.style.width).toBe('300px')
  })

  it('grows when a left-edge handle is dragged to the left', async () => {
    const { root, handle } = await mountPane({ edge: 'left', initialSize: 240 })

    drag(handle.element, { x: 400 }, { x: 340 })
    await settle()

    expect(root.style.width).toBe('300px')
  })

  it('does not resize when resizable is false, because there is no handle to drag', async () => {
    const { wrapper, root } = await mountPane({ edge: 'right', initialSize: 240, resizable: false })

    expect(wrapper.find('.ui-resizablepane-handle').exists()).toBe(false)
    expect(root.style.width).toBe('240px')
  })

  it('clamps at minSize when dragged far past the minimum', async () => {
    const { root, handle } = await mountPane({ edge: 'right', initialSize: 240, minSize: 100 })

    drag(handle.element, { x: 400 }, { x: -5000 })
    await settle()

    expect(root.style.width).toBe('100px')
  })

  it('clamps at maxSize when dragged far past the maximum', async () => {
    const { root, handle } = await mountPane({ edge: 'right', initialSize: 240, maxSize: 400 })

    drag(handle.element, { x: 0 }, { x: 5000 })
    await settle()

    expect(root.style.width).toBe('400px')
  })

  it('also clamps against the viewport extent', async () => {
    viewportSize(500, window.innerHeight)
    const { root, handle } = await mountPane({ edge: 'right', initialSize: 240, maxSize: 2000 })

    drag(handle.element, { x: 0 }, { x: 5000 })
    await settle()

    expect(root.style.width).toBe('500px')
  })

  it('emits resize during a drag and resize-end once it is released', async () => {
    const { wrapper, handle } = await mountPane({ edge: 'right', initialSize: 240 })

    press(handle.element, { x: 0 })
    moveTo({ x: 20 })
    expect(wrapper.emitted('resize')).toHaveLength(1)
    expect(wrapper.emitted('resize-end')).toBeUndefined()

    release()
    expect(wrapper.emitted('resize-end')).toHaveLength(1)
    expect(resized(wrapper, 'resize-end')[0][0]).toBe(260)
  })

  it('resizes by the arrow keys on a right-edge handle, where ArrowRight grows', async () => {
    const { wrapper, handle } = await mountPane({ edge: 'right', initialSize: 240, step: 10 })

    await handle.trigger('keydown', { key: 'ArrowRight' })
    expect(resized(wrapper, 'resize')[0][0]).toBe(250)
    expect(resized(wrapper, 'resize-end')[0][0]).toBe(250)

    await handle.trigger('keydown', { key: 'ArrowLeft' })
    expect(resized(wrapper, 'resize')[1][0]).toBe(240)
  })

  it('resizes by the arrow keys on a left-edge handle, where ArrowLeft grows', async () => {
    const { wrapper, handle } = await mountPane({ edge: 'left', initialSize: 240, step: 10 })

    await handle.trigger('keydown', { key: 'ArrowLeft' })

    expect(resized(wrapper, 'resize')[0][0]).toBe(250)
  })

  it('exposes role=separator with the aria-orientation of its edge', async () => {
    const right = await mountPane({ edge: 'right' })
    expect(right.handle.attributes('role')).toBe('separator')
    expect(right.handle.attributes('aria-orientation')).toBe('vertical')

    const bottom = await mountPane({ edge: 'bottom' })
    expect(bottom.handle.attributes('aria-orientation')).toBe('horizontal')
  })

  it('stops reacting to further mouse moves once a drag has ended', async () => {
    const { root, handle } = await mountPane({ edge: 'right', initialSize: 240 })

    drag(handle.element, { x: 0 }, { x: 20 })
    await settle()
    const sizeAfterDrag = root.style.width

    moveTo({ x: 999 })
    await settle()
    expect(root.style.width).toBe(sizeAfterDrag)
  })

  it('does not throw and stops reacting to a window resize after unmount', async () => {
    const { wrapper } = await mountPane()
    wrapper.unmount()

    expect(() => window.dispatchEvent(new Event('resize'))).not.toThrow()
  })

  it('ignores a mousedown with a non-primary button on the handle, so no drag starts on a right or middle click', async () => {
    const { root, handle } = await mountPane({ edge: 'right', initialSize: 240 })

    for (const button of [2, 1]) {
      drag(handle.element, { x: 400 }, { x: 800 }, button)
      await settle()
      expect(root.style.width).toBe('240px')
    }
  })

  it('suppresses text selection during a primary-button drag and restores it afterwards', async () => {
    const { handle } = await mountPane({ edge: 'right', initialSize: 240 })
    document.body.style.userSelect = ''

    press(handle.element, { x: 400 })
    expect(document.body.style.userSelect).toBe('none')

    release()
    expect(document.body.style.userSelect).toBe('')
  })

  it('always exposes a finite aria-valuemax that matches the End-key and drag ceiling, bounded by the viewport by default', async () => {
    viewportSize(500, window.innerHeight)
    const { root, handle } = await mountPane({ edge: 'right', initialSize: 240, maxSize: 2000, step: 50 })
    const valueMax = handle.attributes('aria-valuemax')

    expect(valueMax).toBeDefined()
    expect(Number.isFinite(Number(valueMax))).toBe(true)
    expect(valueMax).toBe('500')

    await handle.trigger('keydown', { key: 'End' })
    expect(root.style.width).toBe('500px')
  })

  it('bounds aria-valuemax and the End key by the parent when it is narrower than the viewport, for an offset right-edge pane', async () => {
    const { root, parent, handle } = await mountPane({ edge: 'right', initialSize: 150, minSize: 50, maxSize: 2000, step: 10 })

    // The parent spans x 0..400 and the pane's anchored left edge sits at x 300, so it can grow to 100px at most.
    elementSize(parent, { left: 0, width: 400 })
    elementSize(root, { left: 300, width: 150 })
    window.dispatchEvent(new Event('resize'))
    await settle()

    expect(handle.attributes('aria-valuemax')).toBe('100')
    // The initial size of 150 is already pulled back in by the same re-clamp as an external resize.
    expect(root.style.width).toBe('100px')

    await handle.trigger('keydown', { key: 'End' })
    expect(root.style.width).toBe('100px')
  })

  it('bounds aria-valuemax by the parent for a left-edge pane anchored on its right edge', async () => {
    const { root, parent, handle } = await mountPane({ edge: 'left', initialSize: 150, minSize: 50, maxSize: 2000, step: 10 })

    // The parent spans x 0..400 and the anchored right edge sits at x 120, so it can grow left by 120px at most.
    elementSize(parent, { left: 0, width: 400 })
    elementSize(root, { left: -30, width: 150 })
    window.dispatchEvent(new Event('resize'))
    await settle()

    expect(handle.attributes('aria-valuemax')).toBe('120')
  })

  it('bounds aria-valuemax by where the pane sits in the viewport, not its raw length, for an offset right-edge pane in a wide parent', async () => {
    viewportSize(500, window.innerHeight)
    const { root, parent, handle } = await mountPane({ edge: 'right', initialSize: 150, minSize: 50, maxSize: 2000, step: 10 })

    // The parent never binds (x 0..900). The anchored left edge at x 300 can only reach the viewport's right edge at x 500.
    elementSize(parent, { left: 0, width: 900 })
    elementSize(root, { left: 300, width: 150 })
    window.dispatchEvent(new Event('resize'))
    await settle()

    expect(handle.attributes('aria-valuemax')).toBe('200')

    await handle.trigger('keydown', { key: 'End' })
    expect(root.style.width).toBe('200px')
  })

  it('bounds aria-valuemax by the viewport position for a left-edge pane anchored on its right edge', async () => {
    viewportSize(500, window.innerHeight)
    const { root, parent, handle } = await mountPane({ edge: 'left', initialSize: 150, minSize: 50, maxSize: 2000 })

    // The parent never binds (x -400..900). The anchored right edge at x 120 can only reach the viewport's left edge at x 0.
    elementSize(parent, { left: -400, width: 1300 })
    elementSize(root, { left: -30, width: 150 })
    window.dispatchEvent(new Event('resize'))
    await settle()

    expect(handle.attributes('aria-valuemax')).toBe('120')
  })

  it('observes its parent element with a ResizeObserver on mount and disconnects on unmount', async () => {
    const observers = resizeObserverFake()
    const { wrapper, parent } = await mountPane({ edge: 'right' })

    expect(observers.observed()).toHaveLength(1)
    expect(observers.observed()[0]).toBe(parent)

    wrapper.unmount()
    expect(observers.observed()).toEqual([])
  })

  it('re-clamps its size and updates aria-valuemax when the parent shrinks without any window resize event', async () => {
    const observers = resizeObserverFake()
    const { root, parent, handle } = await mountPane({ edge: 'right', initialSize: 150, minSize: 50, maxSize: 2000 })

    elementSize(parent, { left: 0, width: 400 })
    elementSize(root, { left: 300, width: 150 })
    // A parent-driven resize reaches the pane only through the observer.
    observers.resize(parent, { width: 400, height: 0 })
    await settle()

    // 400 - 300 = 100 is below the initial 150, so the same re-clamp as the window resize pulls it back in.
    expect(handle.attributes('aria-valuemax')).toBe('100')
    expect(root.style.width).toBe('100px')
  })

  it('grows the maximum and the End-key reach when the parent expands through the observer alone', async () => {
    const observers = resizeObserverFake()
    const { root, parent, handle } = await mountPane({ edge: 'right', initialSize: 150, minSize: 50, maxSize: 2000, step: 10 })

    elementSize(parent, { left: 0, width: 900 })
    elementSize(root, { left: 300, width: 150 })
    observers.resize(parent, { width: 900, height: 0 })
    await settle()

    // 900 - 300 = 600, past the earlier bound: a stale cached maximum would keep the End key from reaching it.
    expect(handle.attributes('aria-valuemax')).toBe('600')
    await handle.trigger('keydown', { key: 'End' })
    expect(root.style.width).toBe('600px')
  })

  it('keeps aria-valuemax from dropping below aria-valuemin when the container is narrower than minSize', async () => {
    const { root, parent, handle } = await mountPane({ edge: 'right', initialSize: 150, minSize: 80, maxSize: 2000 })

    // The parent has only 40px of room past the anchored edge, less than minSize.
    elementSize(parent, { left: 0, width: 340 })
    elementSize(root, { left: 300, width: 150 })
    window.dispatchEvent(new Event('resize'))
    await settle()

    expect(handle.attributes('aria-valuemin')).toBe('80')
    // minSize wins over the tighter bound, so the range is never inverted and the size is not clamped below the minimum.
    expect(handle.attributes('aria-valuemax')).toBe('80')
    expect(root.style.width).toBe('80px')
  })
})
