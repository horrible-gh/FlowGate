// The File menu's Designer close, as the real App handles it: the full-screen Designer is left for the Dashboard.
import { beforeEach, describe, expect, it } from 'vitest'
import { openShellAt, startShellSession, waitForDesignerShell } from '@testkit/seed/app/shellEntryMount'
import { waitUntil } from '@testkit/time/waitUntil'

beforeEach(() => {
  startShellSession()
})

describe('closing the Designer from its File menu', () => {
  it('leaves the Designer for the Dashboard', async () => {
    const { wrapper, router } = await openShellAt('/designer')
    await waitForDesignerShell(wrapper)
    expect(router.currentRoute.value.name).toBe('designer')

    await wrapper.get('[data-test="designer-menu"][data-menu="file"]').trigger('click')
    await wrapper.get('[data-test="designer-menu-pop"][data-menu="file"] [data-command="designer.close"]').trigger('click')
    await waitUntil(() => router.currentRoute.value.fullPath === '/')

    expect(wrapper.find('[data-test="designer-shell"]').exists()).toBe(false)
    expect(wrapper.find('.dash').exists()).toBe(true)
  })
})
