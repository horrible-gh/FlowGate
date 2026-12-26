import { beforeEach, describe, expect, it } from 'vitest'
import { useMobileContext } from '@/app/mobile/mobileContext'
import MobileGitPane from '@/app/mobile/panes/MobileGitPane.vue'
import { useProjectStore } from '@/features/project'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { TREE, treeBody } from '@testkit/seed/features/project/storeFixtures'
import { settle } from '@testkit/time/settle'

const ctx = useMobileContext()
const BUTTON = '[data-test="mobile-git-station"]'
const SCREEN = '[data-test="mobile-git-station-screen"]'
const PANEL = '[data-test="git-panel"]'
const stubs = {
  DesignerGitPanel: { props: ['refreshToken'], emits: ['station'], template: '<div data-test="git-panel" :data-token="refreshToken" @click="$emit(\'station\')" />' },
  GitStation: { props: ['projectId', 'changed'], emits: ['open-flow'], template: '<div data-test="station" :data-project="projectId" @click="changed()" @dblclick="$emit(\'open-flow\', { flowId: \'p.m.1\', flowName: \'Tools\' })" />' },
}

async function open(project?: string) {
  const { wrapper } = await mountApp(MobileGitPane, { props: { active: true }, stubs })
  if (project) useProjectStore().restoreCurrentProject(project)
  await settle()
  return wrapper
}

beforeEach(() => {
  ctx.keepFlowOf(null)
  ctx.showTab('git')
})

describe('the Git tab on a phone', () => {
  it('sends to the project list without a project', async () => {
    const w = await open()
    expect(w.get(BUTTON).text()).toContain('Git 스테이션')
    await w.get(BUTTON).trigger('click')
    expect([w.find(SCREEN).exists(), ctx.state.tab, ctx.state.homeStep]).toEqual([false, 'home', 'projects'])
  })

  it('opens the station of the project without a Flow, and goes back to the tab', async () => {
    const w = await open('p')
    await w.get(BUTTON).trigger('click')
    expect(w.get(`${SCREEN} [data-test="station"]`).attributes('data-project')).toBe('p')
    await w.get(`${SCREEN} .mhead-back`).trigger('click')
    expect([w.find(SCREEN).exists(), ctx.state.tab, w.find('[data-test="mobile-git-no-flow"]').exists()]).toEqual([false, 'git', true])
  })

  it('has the panel of the open Flow under the button, which opens the station and reads again after it', async () => {
    ctx.openFlow({ projectId: 'p', moduleId: 'm', flowId: 'p.m.1', flowName: 'Tools' })
    const w = await open('p')
    expect(w.get(BUTTON).element.compareDocumentPosition(w.get(PANEL).element) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    await w.get(PANEL).trigger('click')
    await w.get('[data-test="station"]').trigger('click')
    expect(w.get(PANEL).attributes('data-token')).toBe('1')
  })

  it('opens the chat of a Flow picked in the station', async () => {
    apiFake.on(TREE, apiFake.ok(treeBody([
      { id: 'project:p', parent_id: null, node_type: 'project', label: 'Alpha' },
      { id: 'module:p:m', parent_id: 'project:p', node_type: 'module', label: 'm' },
      { id: 'p.m.1', parent_id: 'module:p:m', node_type: 'group', label: 'Tools' },
    ])))
    const w = await open('p')
    await w.get(BUTTON).trigger('click')
    await w.get('[data-test="station"]').trigger('dblclick')
    await settle(3)
    expect(ctx.state.flow).toEqual({ projectId: 'p', moduleId: 'module:p:m', flowId: 'p.m.1', flowName: 'Tools' })
    expect([ctx.state.tab, w.find(SCREEN).exists()]).toEqual(['chat', false])
  })
})
