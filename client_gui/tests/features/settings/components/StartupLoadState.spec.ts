import { defineComponent, h } from 'vue'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import StartupLoadState from '@/features/settings/components/StartupLoadState.vue'
import { useAutoSettings } from '@/features/settings/components/useAutoSettings'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { serverError } from '@testkit/network/httpErrors'
import { STARTUP_ROUTE, STARTUP_VIEW, grantSystem, signInDelegated, signOutDelegated } from '@testkit/seed/features/settings/components/startupFixtures'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'

// The read of the start-time values on the screen that shows some of them is reported on its own: a failed read shows
// here with a retry, and nothing is drawn once the values are read or for a person who may not read them.

beforeEach(signInDelegated)
afterEach(signOutDelegated)

const Host = defineComponent({
  setup() {
    const auto = useAutoSettings()
    return () => h(StartupLoadState, { keys: ['port'], auto })
  },
})

describe('StartupLoadState', () => {
  it('shows the failed read with a retry, and nothing once the retry has read the values', async () => {
    const read = apiFake.on(STARTUP_ROUTE, serverError(), apiFake.ok(STARTUP_VIEW))
    const { wrapper } = await mountApp(Host)
    await waitUntil(() => wrapper.find('[data-testid="startup-load-error"]').exists())

    await wrapper.get('[data-testid="startup-retry"]').trigger('click')
    await waitUntil(() => read.requests.length === 2 && !wrapper.find('[data-testid="startup-load-error"]').exists())
    await settle()
    expect(read.requests).toHaveLength(2)
    expect(wrapper.find('[data-testid="startup-load-error"]').exists()).toBe(false)
    expect(wrapper.find('[data-testid="startup-loading"]').exists()).toBe(false)
  })

  it('draws nothing for a read-only account', async () => {
    grantSystem(['system.settings.read'])
    const read = apiFake.on(STARTUP_ROUTE, apiFake.ok(STARTUP_VIEW))
    const { wrapper } = await mountApp(Host)
    await settle()
    expect(wrapper.html()).not.toContain('startup-load-error')
    expect(read.requests).toHaveLength(0)
  })
})
