import { vi } from 'vitest'

export interface BroadcastChannelFake {
  /** Messages the page posted, per channel name (all names when omitted), oldest first. */
  posted: (name?: string) => { name: string; data: unknown }[]
  /** A message from another tab: delivered to every open channel of that name. */
  receive: (name: string, data: unknown) => void
}

export function broadcastChannelFake(): BroadcastChannelFake {
  const open = new Map<string, Set<FakeChannel>>()
  const posted: { name: string; data: unknown }[] = []

  class FakeChannel {
    onmessage: ((event: MessageEvent) => void) | null = null
    onmessageerror: ((event: MessageEvent) => void) | null = null
    private listeners = new Set<(event: MessageEvent) => void>()

    constructor(readonly name: string) {
      if (!open.has(name)) open.set(name, new Set())
      open.get(name)!.add(this)
    }

    postMessage(data: unknown): void {
      posted.push({ name: this.name, data })
      for (const channel of open.get(this.name) ?? []) {
        if (channel !== this) queueMicrotask(() => channel.deliver(data))
      }
    }

    addEventListener(type: string, listener: (event: MessageEvent) => void): void {
      if (type === 'message') this.listeners.add(listener)
    }

    removeEventListener(type: string, listener: (event: MessageEvent) => void): void {
      if (type === 'message') this.listeners.delete(listener)
    }

    close(): void {
      open.get(this.name)?.delete(this)
    }

    deliver(data: unknown): void {
      const event = new MessageEvent('message', { data })
      this.onmessage?.call(this as unknown as BroadcastChannel, event)
      this.listeners.forEach((listener) => listener.call(this, event))
    }
  }

  vi.stubGlobal('BroadcastChannel', FakeChannel)
  return {
    posted: (name) => (name === undefined ? [...posted] : posted.filter((entry) => entry.name === name)),
    receive: (name, data) => {
      for (const channel of [...(open.get(name) ?? [])]) channel.deliver(data)
    },
  }
}
