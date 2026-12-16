import { describe, expect, it, onTestFinished, vi } from 'vitest'
import { effectScope } from 'vue'
import { emitAiProvidersChanged, subscribeAiProvidersChanged, useAiProvidersChanged } from '@shared/aiProvidersChanged'
import { broadcastChannelFake } from '@testkit/browser/broadcastChannelFake'
import { blockBroadcastChannel } from '@testkit/seed/shared/blockedBroadcastChannel'
import { countChannelClosures } from '@testkit/seed/shared/channelClosures'

const CHANGED_EVENT = 'fg:ai-providers-changed'

describe('AI list changes without reloading the tab', () => {
  it('delivers locally once, receives another tab without an echo, and releases subscriptions', () => {
    const tabs = broadcastChannelFake()
    const closures = countChannelClosures()
    const listener = vi.fn()
    const stop = subscribeAiProvidersChanged(listener)
    onTestFinished(stop)

    emitAiProvidersChanged()
    expect(listener).toHaveBeenCalledTimes(1)
    expect(closures.opened()).toBe(1)
    expect(tabs.posted()).toHaveLength(1)
    const { name, data } = tabs.posted()[0]!
    expect(data).toEqual({ type: CHANGED_EVENT })

    tabs.receive(name, { type: CHANGED_EVENT })
    expect(listener).toHaveBeenCalledTimes(2)
    expect(tabs.posted()).toHaveLength(1)
    tabs.receive(name, { type: 'other' })
    expect(listener).toHaveBeenCalledTimes(2)

    expect(closures.closeCalls()).toEqual([0])
    stop()
    stop()
    expect(closures.closeCalls()).toEqual([1])
    // A message that still reached the page after both stops would show up on this plain listener: the channel is closed.
    const stray = vi.fn()
    window.addEventListener(CHANGED_EVENT, stray)
    tabs.receive(name, { type: CHANGED_EVENT })
    window.removeEventListener(CHANGED_EVENT, stray)
    expect(stray).not.toHaveBeenCalled()
    window.dispatchEvent(new CustomEvent(CHANGED_EVENT))
    expect(listener).toHaveBeenCalledTimes(2)
  })

  it('keeps the channel open for the remaining subscriber when one subscriber stops twice', () => {
    const tabs = broadcastChannelFake()
    const closures = countChannelClosures()
    const first = vi.fn()
    const second = vi.fn()
    const stopFirst = subscribeAiProvidersChanged(first)
    const stopSecond = subscribeAiProvidersChanged(second)
    onTestFinished(() => { stopFirst(); stopSecond() })
    emitAiProvidersChanged()
    const { name } = tabs.posted()[0]!

    stopFirst()
    stopFirst()
    tabs.receive(name, { type: CHANGED_EVENT })

    expect(first).toHaveBeenCalledTimes(1)
    expect(second).toHaveBeenCalledTimes(2)
    expect(closures.opened()).toBe(1)
    expect(closures.closeCalls()).toEqual([0])
    stopSecond()
    stopSecond()
    expect(closures.closeCalls()).toEqual([1])
  })

  it('keeps same-tab updates when BroadcastChannel cannot be constructed and disposes a Vue scope', () => {
    blockBroadcastChannel()
    const listener = vi.fn()
    const scope = effectScope()
    scope.run(() => useAiProvidersChanged(listener))
    onTestFinished(() => scope.stop())

    expect(() => emitAiProvidersChanged()).not.toThrow()
    expect(listener).toHaveBeenCalledTimes(1)
    scope.stop()
    emitAiProvidersChanged()
    expect(listener).toHaveBeenCalledTimes(1)
  })
})
