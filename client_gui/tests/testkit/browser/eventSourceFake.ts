import { vi } from 'vitest'

export class FakeEventSource {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSED = 2
  readonly CONNECTING = 0
  readonly OPEN = 1
  readonly CLOSED = 2

  readyState = 0
  onopen: ((event: Event) => void) | null = null
  onmessage: ((event: MessageEvent) => void) | null = null
  onerror: ((event: Event) => void) | null = null
  closed = false
  private listeners = new Map<string, Set<(event: Event) => void>>()

  constructor(readonly url: string, readonly init?: EventSourceInit) {}

  addEventListener(type: string, listener: (event: Event) => void): void {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set())
    this.listeners.get(type)!.add(listener)
  }

  removeEventListener(type: string, listener: (event: Event) => void): void {
    this.listeners.get(type)?.delete(listener)
  }

  close(): void {
    this.readyState = 2
    this.closed = true
  }

  /** The server accepted the connection. */
  open(): void {
    if (this.closed) return
    this.readyState = 1
    this.dispatch('open', new Event('open'))
  }

  /** The server sends an event. Objects are sent as JSON text; `event` names a custom event type. */
  emit(data: unknown, options: { event?: string; id?: string } = {}): void {
    if (this.closed) return
    const type = options.event ?? 'message'
    const text = typeof data === 'string' ? data : JSON.stringify(data)
    this.dispatch(type, new MessageEvent(type, { data: text, lastEventId: options.id ?? '' }))
  }

  /** The connection broke; like a browser, the source goes back to connecting and would try again. */
  fail(): void {
    if (this.closed) return
    this.readyState = 0
    this.dispatch('error', new Event('error'))
  }

  private dispatch(type: string, event: Event): void {
    const handler = (this as unknown as Record<string, unknown>)[`on${type}`]
    if (typeof handler === 'function') (handler as (event: Event) => void).call(this, event)
    this.listeners.get(type)?.forEach((listener) => listener.call(this, event))
  }
}

export interface EventSourceFake {
  /** Every connection opened so far, oldest first. */
  connections: FakeEventSource[]
  /** The newest connection; fails the test when nothing connected. */
  latest: () => FakeEventSource
}

export function eventSourceFake(): EventSourceFake {
  const connections: FakeEventSource[] = []
  class Recorded extends FakeEventSource {
    constructor(url: string, init?: EventSourceInit) {
      super(url, init)
      connections.push(this)
    }
  }
  vi.stubGlobal('EventSource', Recorded)
  return {
    connections,
    latest: () => {
      const last = connections[connections.length - 1]
      if (!last) throw new Error('eventSourceFake: nothing connected yet')
      return last
    },
  }
}
