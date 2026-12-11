import { vi } from 'vitest'

export class FakeWebSocket {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSING = 2
  static readonly CLOSED = 3
  readonly CONNECTING = 0
  readonly OPEN = 1
  readonly CLOSING = 2
  readonly CLOSED = 3

  readyState = 0
  binaryType = 'blob'
  onopen: ((event: Event) => void) | null = null
  onmessage: ((event: MessageEvent) => void) | null = null
  onclose: ((event: CloseEvent) => void) | null = null
  onerror: ((event: Event) => void) | null = null
  /** Everything the page sent. */
  sent: unknown[] = []
  /** The code and reason the page closed with, once it did. */
  closedBy: { code?: number; reason?: string } | null = null
  private listeners = new Map<string, Set<(event: Event) => void>>()

  constructor(readonly url: string, readonly protocols?: string | string[]) {}

  addEventListener(type: string, listener: (event: Event) => void): void {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set())
    this.listeners.get(type)!.add(listener)
  }

  removeEventListener(type: string, listener: (event: Event) => void): void {
    this.listeners.get(type)?.delete(listener)
  }

  send(data: unknown): void {
    if (this.readyState !== 1) throw new DOMException('The socket is not open', 'InvalidStateError')
    this.sent.push(data)
  }

  close(code?: number, reason?: string): void {
    if (this.readyState >= 2) return
    this.closedBy = { code, reason }
    this.readyState = 3
    this.dispatch('close', new CloseEvent('close', { code: code ?? 1005, reason: reason ?? '', wasClean: true }))
  }

  /** The server accepted the connection. */
  open(): void {
    this.readyState = 1
    this.dispatch('open', new Event('open'))
  }

  /** The server sends a message. */
  receive(data: unknown): void {
    this.dispatch('message', new MessageEvent('message', { data }))
  }

  /** The server closes the connection. */
  serverClose(code = 1000, reason = ''): void {
    this.readyState = 3
    this.dispatch('close', new CloseEvent('close', { code, reason, wasClean: code === 1000 }))
  }

  /** The connection fails. */
  fail(): void {
    this.dispatch('error', new Event('error'))
    this.serverClose(1006)
  }

  private dispatch(type: string, event: Event): void {
    const handler = (this as unknown as Record<string, unknown>)[`on${type}`]
    if (typeof handler === 'function') (handler as (event: Event) => void).call(this, event)
    this.listeners.get(type)?.forEach((listener) => listener.call(this, event))
  }
}

export interface WebSocketFake {
  /** Every socket opened so far, oldest first. */
  sockets: FakeWebSocket[]
  /** The newest socket; fails the test when nothing connected. */
  latest: () => FakeWebSocket
}

export function webSocketFake(): WebSocketFake {
  const sockets: FakeWebSocket[] = []
  class Recorded extends FakeWebSocket {
    constructor(url: string, protocols?: string | string[]) {
      super(url, protocols)
      sockets.push(this)
    }
  }
  vi.stubGlobal('WebSocket', Recorded)
  return {
    sockets,
    latest: () => {
      const last = sockets[sockets.length - 1]
      if (!last) throw new Error('webSocketFake: nothing connected yet')
      return last
    },
  }
}
