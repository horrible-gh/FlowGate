import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { defineComponent, effectScope, type EffectScope } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import { designerTaskbarPort } from '@/core/overlay/taskbarPort'
import { useGitStation } from '@/app/workspace/gitStation'
import { tabDef } from '@/app/workspace/tabs'
import { installWorkspace } from '@/app/workspace/workspace'

const Screen = defineComponent({ render: () => null })
const PICK = { kind: 'branch', name: 'feat/topic', remote: false } as const
let scope: EffectScope

beforeEach(() => {
  sessionStorage.clear()
  scope = effectScope()
  designerTaskbarPort.projectId = 'p'
})
afterEach(() => {
  scope.stop()
  designerTaskbarPort.projectId = null
})

async function open() {
  window.history.replaceState(null, '', '/designer')
  const router = createRouter({ history: createWebHistory(), routes: ['/designer', '/git', '/ai'].map((path) => ({ path, component: Screen })) })
  const workspace = installWorkspace(router)
  await router.push('/designer')
  const station = scope.run(() => useGitStation(workspace))!
  return { router, workspace, station, keys: () => workspace.tabs.value.map((tab) => tab.key) }
}

describe('where the Git station is shown', () => {
  it('opens the window, or goes to the tab when there is one', async () => {
    const { workspace, station, keys } = await open()
    expect([await station.open(), station.windowOpen.value, keys()]).toEqual([true, true, ['designer']])
    station.pick.value = PICK
    await workspace.openTab('git')
    expect([station.windowOpen.value, station.pick.value]).toEqual([false, PICK])
    await workspace.openTab('designer')
    expect([await station.open(), station.windowOpen.value, workspace.current.value]).toEqual([false, false, 'git'])
  })

  it('goes from the tab into the window with the pick and the chosen base, and forgets both when either is closed', async () => {
    const { router, workspace, station, keys } = await open()
    await router.push('/git')
    station.pick.value = PICK
    station.base.value = 'main'
    await station.toWindow()
    expect([keys(), workspace.current.value, station.windowOpen.value, station.pick.value, station.base.value]).toEqual([['designer'], 'designer', true, PICK, 'main'])
    station.closeWindow()
    expect([station.windowOpen.value, station.pick.value, station.base.value]).toEqual([false, null, null])
    await workspace.openTab('git')
    station.pick.value = PICK
    station.base.value = 'main'
    await workspace.closeTab('git')
    expect([station.windowOpen.value, station.pick.value, station.base.value]).toEqual([false, null, null])
  })

  it('needs a project, and closes the window with it', async () => {
    const { station } = await open()
    await station.open()
    designerTaskbarPort.projectId = 'other'
    expect(station.windowOpen.value).toBe(false)
    expect(tabDef('git').disabled!()).toBe(false)
    designerTaskbarPort.projectId = null
    expect(tabDef('git').disabled!()).toBe(true)
    expect([await station.open(), station.windowOpen.value]).toEqual([false, false])
  })
})
