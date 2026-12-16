import { afterEach, describe, expect, it, vi } from 'vitest'
import ConnectionBanner from '@/app/components/ConnectionBanner.vue'
import { setConnectionLost } from '@shared/connectionStatus'
import { mountApp } from '@testkit/mount/mountApp'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'

afterEach(() => { setConnectionLost(false) })

describe('the connection banner', () => {
  it('turns into "unknown error" with a reload button after 20 s, and goes when the connection is back', async () => {
    const clock = fakeClock()
    const reload = vi.fn()
    const { wrapper } = await mountApp(ConnectionBanner, { props: { reload } })
    const banner = () => wrapper.get('[data-test="connection-banner"]')
    const reloadButton = () => wrapper.find('[data-test="connection-banner-reload"]')

    setConnectionLost(true)
    await clock.advance(1500)
    expect(banner().text()).toContain('자동으로 다시 연결하는 중')
    expect(reloadButton().exists()).toBe(false)
    await clock.advance(20_000 - 1500 - 1)
    expect(reloadButton().exists()).toBe(false)
    await clock.advance(1)
    expect(banner().text()).toContain('알 수 없는 오류가 발생했습니다')
    expect(banner().text()).not.toContain('인증서')
    expect(banner().attributes('role')).toBe('alert')
    await reloadButton().trigger('click')
    expect(reload).toHaveBeenCalledTimes(1)
    setConnectionLost(false)
    await settle()
    await clock.advance(300)
    expect(wrapper.find('[data-test="connection-banner"]').exists()).toBe(false)
    // The next loss starts over with "reconnecting".
    setConnectionLost(true)
    await clock.advance(1500)

    expect(banner().text()).toContain('자동으로 다시 연결하는 중')
    expect(reloadButton().exists()).toBe(false)
  })

  it('shows only while the loss lasts beyond a blip, and goes by itself', async () => {
    const clock = fakeClock()
    const { wrapper } = await mountApp(ConnectionBanner)
    const banner = () => wrapper.find('[data-test="connection-banner"]')

    setConnectionLost(true)
    await settle()
    expect(banner().exists()).toBe(false)
    await clock.advance(1500)
    expect(banner().text()).toContain('자동으로 다시 연결하는 중')
    setConnectionLost(false)
    await settle()
    await clock.advance(300)
    expect(banner().exists()).toBe(false)
    // A blip shorter than the delay never shows it.
    setConnectionLost(true)
    await clock.advance(1000)
    setConnectionLost(false)
    await clock.advance(2000)

    expect(banner().exists()).toBe(false)
  })
})
