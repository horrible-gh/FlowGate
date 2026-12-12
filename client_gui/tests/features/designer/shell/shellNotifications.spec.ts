import { describe, expect, it } from 'vitest'
import { setCurrentUser } from '@/core/auth/currentUser'
import { useProjectStore } from '@/features/project'
import { apiFake } from '@testkit/network/apiFake'
import { byTest, groupNode, mountDesignerShell, shellProject } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { openTopBand, prepareTopBand } from '@testkit/seed/features/designer/top/topBandScreen'
import { waitUntil } from '@testkit/time/waitUntil'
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

  it('says the project context is unavailable while the Explorer tree is not read', async () => {
    prepareTopBand()
    // The tree read never answers, so the Explorer has nothing cached for the project.
    const held = apiFake.hold()
    apiFake.on('GET /api/v1/projects/:project/groups/tree', held.reply)
    const wrapper = await mountDesignerShell()
    await byTest(wrapper, 'designer-header-notifications').trigger('click')
    await settle(6)
    expect(wrapper.get('#designer-notifications').text()).toContain('Flow 목록을 확인할 수 없습니다')
    expect(wrapper.get('#designer-notifications').text()).not.toContain('실행·대기·결과 회수 중인 작업이 없습니다.')
    held.release(apiFake.ok({ data: { nodes: [groupNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' })] } }))
    await settle(6)
  })

  // The Explorer cache of an empty tree is a known, empty Flow list (DesignerNotifications tells it from an unknown one).
  it('says there is no work, not that the context is unavailable, for an Explorer tree read as empty', async () => {
    prepareTopBand({ trees: { p: [groupNode({ id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' })] } })
    const wrapper = await mountDesignerShell()
    await useProjectStore().fetchGroupTree('p')
    expect(useProjectStore().getCachedGroupTree('p')).toHaveLength(1)
    await byTest(wrapper, 'designer-header-notifications').trigger('click')
    await waitUntil(() => expect(wrapper.get('#designer-notifications').text()).toContain('실행·대기·결과 회수 중인 작업이 없습니다.'))
    expect(wrapper.get('#designer-notifications').text()).not.toContain('Flow 목록을 확인할 수 없습니다')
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
