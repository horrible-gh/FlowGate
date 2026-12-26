import { beforeEach, describe, expect, it } from 'vitest'
import { computed, defineComponent, ref } from 'vue'
import { createRouter, createWebHistory, type Router } from 'vue-router'
import { waitUntil } from '@testkit/time/waitUntil'
import { currentPane, holdPane, isPaneShown, paneStays } from '@/core/overlay/panes'
import { tabDef } from '@/app/workspace/tabs'
import { installWorkspace, type Workspace } from '@/app/workspace/workspace'

const Screen = defineComponent({ render: () => null })

async function open(path = '/designer'): Promise<{ router: Router; workspace: Workspace; keys: () => string[]; at: () => string }> {
  window.history.replaceState(null, '', path)
  const router = createRouter({
    history: createWebHistory(),
    routes: ['/designer/:rest(.*)*', '/ai/:rest(.*)*', '/settings/:rest(.*)*', '/'].map((route) => ({ path: route, component: Screen })),
  })
  const workspace = installWorkspace(router)
  await router.push(path)
  return { router, workspace, keys: () => workspace.tabs.value.map((tab) => tab.key), at: () => router.currentRoute.value.fullPath }
}

beforeEach(() => { sessionStorage.clear() })

describe('workspace tabs', () => {
  it('starts with the Designer only, opens tabs by address and ends on any other address', async () => {
    const page = await open('/settings')
    expect(page.keys()).toEqual([])
    await page.router.push('/designer')
    await page.router.push('/ai')
    await page.router.push('/settings/me/account')
    expect(page.keys()).toEqual(['designer', 'ai', 'settings'])
    expect(page.workspace.current.value).toBe('settings')
    expect(isPaneShown('designer')).toBe(false)
    await page.router.push('/')
    expect(page.keys()).toEqual([])
    expect(currentPane.value).toBeNull()
  })

  it('opens a project address in the Project tab, but keeps it in the Settings tab when pressed there', async () => {
    const page = await open()
    await page.router.push('/settings/project')
    expect(page.keys()).toEqual(['designer', 'project'])
    await page.router.push('/settings/system/general')
    await page.router.push('/settings/project/p1/git')
    expect(page.workspace.current.value).toBe('settings')
    expect(page.workspace.tabs.value.map((tab) => tab.route.value.fullPath)).toEqual(['/designer', '/settings/project', '/settings/project/p1/git'])
  })

  it('follows Back and Forward, also between two tabs on the same address', async () => {
    const page = await open()
    await page.router.push('/settings')
    await page.router.push('/settings/project')
    expect(await page.workspace.openTab('project')).toBe(true)
    expect([page.workspace.current.value, page.at()]).toEqual(['project', '/settings/project'])
    page.router.back()
    await waitUntil(() => page.workspace.current.value === 'settings')
    expect(page.at()).toBe('/settings/project')
    page.router.forward()
    await waitUntil(() => page.workspace.current.value === 'project')
  })

  it('goes to the tab right before the shown one when that is closed, and never closes the Designer', async () => {
    const page = await open()
    await page.router.push('/ai')
    await page.router.push('/settings')
    expect(await page.workspace.closeTab('settings')).toBe(true)
    expect([page.workspace.current.value, page.at(), page.keys()]).toEqual(['ai', '/ai', ['designer', 'ai']])
    await page.workspace.openTab('designer')
    expect(await page.workspace.closeTab('ai')).toBe(true)
    expect(await page.workspace.closeTab('designer')).toBe(false)
    expect(page.keys()).toEqual(['designer'])
  })

  it('moves a hidden tab without touching the address bar', async () => {
    const page = await open()
    await page.router.push('/settings/project/p1/git')
    await page.workspace.openTab('designer')
    await page.workspace.moveHidden('project', '/settings/project')
    expect(page.at()).toBe('/designer')
    expect(page.workspace.tabs.value[1]!.route.value.fullPath).toBe('/settings/project')
    await page.workspace.openTab('project')
    expect(page.at()).toBe('/settings/project')
  })

  it('shows a background tab with unsaved edits before the workspace ends', async () => {
    const page = await open()
    await page.router.push('/settings')
    let unsaved = true
    const release = holdPane('settings', () => unsaved)
    expect(paneStays('settings', page.router.resolve('/ai'))).toBe(true)
    expect(paneStays('settings', page.router.resolve('/'))).toBe(false)
    await page.workspace.openTab('designer')
    // Its own screen asks and says no here, as useUnsavedLeaveGuard does.
    const stop = page.router.beforeEach((to) => !(unsaved && page.workspace.current.value === 'settings' && !paneStays('settings', to)))
    await page.router.push('/')
    await waitUntil(() => page.workspace.current.value === 'settings')
    expect(page.keys()).toEqual(['designer', 'settings'])
    unsaved = false
    await page.router.push('/')
    expect(page.keys()).toEqual([])
    stop()
    release()
  })

  it('shows the Settings tab closed from another tab while it has unsaved edits, and closes it once they are gone', async () => {
    const page = await open()
    await page.router.push('/settings')
    let unsaved = true
    const release = holdPane('settings', () => unsaved)
    await page.workspace.openTab('designer')
    const stop = page.router.beforeEach((to) => !(unsaved && page.workspace.current.value === 'settings' && !paneStays('settings', to)))
    expect(await page.workspace.closeTab('settings')).toBe(false)
    expect([page.workspace.current.value, page.keys()]).toEqual(['settings', ['designer', 'settings']])
    unsaved = false
    expect(await page.workspace.closeTab('settings')).toBe(true)
    expect(page.keys()).toEqual(['designer'])
    stop()
    release()
  })

  it('has the tab with unsaved edits ask before the workspace is replaced, and goes back to the shown tab when they may go', async () => {
    const page = await open()
    await page.router.push('/settings')
    await page.workspace.openTab('designer')
    expect(await page.workspace.canLeave()).toBe(true)
    let unsaved = true
    let answer = false
    const askedOn: string[] = []
    const release = holdPane('settings', () => unsaved, async () => { askedOn.push(page.workspace.current.value); return answer })
    expect(await page.workspace.canLeave()).toBe(false)
    expect(page.workspace.current.value).toBe('settings')
    await page.workspace.openTab('designer')
    answer = true
    expect(await page.workspace.canLeave()).toBe(true)
    expect([page.workspace.current.value, page.keys(), askedOn]).toEqual(['designer', ['designer', 'settings'], ['settings', 'settings']])
    unsaved = false
    expect(await page.workspace.canLeave()).toBe(true)
    expect(askedOn).toHaveLength(2)
    release()
  })

  it('marks the Settings tab while one of its screens has unsaved edits', () => {
    const marked = computed(() => tabDef('settings').dirty?.() ?? false)
    expect(marked.value).toBe(false)
    const unsaved = ref(false)
    const release = holdPane('settings', () => unsaved.value)
    expect(marked.value).toBe(false)
    unsaved.value = true
    expect(marked.value).toBe(true)
    release()
    expect(marked.value).toBe(false)
  })
})
