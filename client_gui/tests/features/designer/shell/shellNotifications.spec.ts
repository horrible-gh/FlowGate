import { describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { useProjectStore } from '@/features/project'
import { apiFake } from '@testkit/network/apiFake'
import { byTest, mountDesignerShell, shellProject } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { openTopBand, prepareTopBand } from '@testkit/seed/features/designer/top/topBandScreen'
import { liveRun } from '@testkit/seed/features/notifications/notificationReplies'
import { settle } from '@testkit/time/settle'

describe('DesignerShell notifications', () => {
  it('closes the notification popover when the person changes and restores the collapsed bell', async () => {
    prepareTopBand()
    const wrapper = await openTopBand()
    const bell = byTest(wrapper, 'designer-header-notifications')
    await bell.trigger('click')
    await settle(6)
    expect(wrapper.find('#designer-notifications').exists()).toBe(true)
    setCurrentUser({ username: 'another-owner', email: null, isAdmin: false })
    await settle(6)
    expect(wrapper.find('#designer-notifications').exists()).toBe(false)
    expect(bell.attributes('aria-expanded')).toBe('false')
  })

  it('lists the runs with no project open, by the names the server gives', async () => {
    prepareTopBand()
    apiFake.on('GET /api/v1/ai-invoke/active-all', apiFake.ok({ runs: [liveRun], paused: [] }))
    const wrapper = await mountDesignerShell(null)
    await byTest(wrapper, 'designer-header-notifications').trigger('click')
    await settle(6)
    const row = byTest(wrapper, 'notification-run')
    expect(row.get('.notification-title').text()).toBe('First Flow')
    expect(row.get('[data-test="notification-project"]').text()).toBe('Alpha')
  })

  it('opens the three-tab popover from the bell and closes it when the project changes', async () => {
    prepareTopBand()
    const wrapper = await mountDesignerShell()
    const bell = byTest(wrapper, 'designer-header-notifications')
    expect(bell.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('[data-test="designer-header-ai"]').exists()).toBe(false)
    await bell.trigger('click')
    await settle(6)
    expect(bell.attributes('aria-expanded')).toBe('true')
    expect(wrapper.findAll('#designer-notifications [role="tab"]').map((tab) => tab.text())).toEqual(['실행', 'AI', '질의응답'])
    await bell.trigger('click')
    expect(bell.attributes('aria-expanded')).toBe('false')
    expect(wrapper.find('#designer-notifications').exists()).toBe(false)
    await bell.trigger('click')
    await settle(6)
    useProjectStore().setCurrentProject(shellProject('q', 'Beta'))
    await settle(6)
    expect(wrapper.find('#designer-notifications').exists()).toBe(false)
  })
})
