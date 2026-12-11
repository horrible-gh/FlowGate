import { vi } from 'vitest'

export interface ResizeObserverFake {
  /** Elements that are being observed right now. */
  observed: () => Element[]
  /** Tell every observer of `target` that its size is now `size`. */
  resize: (target: Element, size: { width: number; height: number }) => void
}

export function resizeObserverFake(): ResizeObserverFake {
  const observers = new Set<FakeObserver>()

  class FakeObserver {
    readonly targets = new Set<Element>()
    constructor(readonly callback: ResizeObserverCallback) {
      observers.add(this)
    }
    observe(target: Element): void {
      // A native observer may be reused after disconnect(), including when Vue replaces its refs.
      observers.add(this)
      this.targets.add(target)
    }
    unobserve(target: Element): void {
      this.targets.delete(target)
    }
    disconnect(): void {
      this.targets.clear()
      observers.delete(this)
    }
  }

  vi.stubGlobal('ResizeObserver', FakeObserver)
  return {
    observed: () => [...observers].flatMap((observer) => [...observer.targets]),
    resize: (target, { width, height }) => {
      const entry = {
        target,
        contentRect: { width, height, x: 0, y: 0, top: 0, left: 0, right: width, bottom: height, toJSON: () => ({}) },
        borderBoxSize: [{ inlineSize: width, blockSize: height }],
        contentBoxSize: [{ inlineSize: width, blockSize: height }],
        devicePixelContentBoxSize: [{ inlineSize: width, blockSize: height }],
      } as unknown as ResizeObserverEntry
      for (const observer of [...observers]) {
        if (observer.targets.has(target)) observer.callback([entry], observer as unknown as ResizeObserver)
      }
    },
  }
}
