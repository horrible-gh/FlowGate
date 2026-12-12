import { beforeEach, describe, expect, it } from 'vitest'
import { nextTick } from 'vue'
import { ProjectExplorer } from '@/features/designer'
import { useProjectStore } from '@/features/project'
import { apiFake } from '@testkit/network/apiFake'
import { byTest, mountDesignerShell } from '@testkit/seed/features/designer/shell/designerShellScreen'
import { prepareShell } from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { workReads } from '@testkit/seed/features/designer/shell/shellEntry'
import {
  commandStates,
  expectUnselectedState,
  isDisabled,
  treeLabels,
} from '@testkit/seed/features/designer/shell/unselectedShellChecks'
import { openMenu } from '@testkit/seed/features/designer/top/topBandScreen'
import { settle } from '@testkit/time/settle'

const dataTests = (element: Element) => [...element.children].map((child) => child.getAttribute('data-test'))

beforeEach(() => {
  prepareShell()
})

describe('Designer initial state: no work target right after entry', () => {
  it('keeps the whole layout frame: Top + Body, Left + Center + Right, Workspace + Bottom', async () => {
    const wrapper = await mountDesignerShell()

    // The taskbar sits under the Body; hosts of windows draw no element of their own.
    expect(dataTests(byTest(wrapper, 'designer-shell').element).filter((name) => name !== null)).toEqual(['designer-top', 'designer-body', 'designer-taskbar'])
    expect(dataTests(byTest(wrapper, 'designer-top').element)).toEqual(['designer-header', 'designer-menubar', 'designer-toolbar'])
    // a resize handle on each Dock <-> Center line.
    expect(dataTests(byTest(wrapper, 'designer-body').element)).toEqual([
      'designer-left-dock',
      'designer-left-resize',
      'designer-center-column',
      'designer-right-resize',
      'designer-right-dock',
    ])
    // The last child is the area a Flow terminal fills over the Canvas and the bottom Dock.
    expect(dataTests(byTest(wrapper, 'designer-center-column').element)).toEqual([
      'designer-workspace',
      'designer-bottom-resize',
      'designer-bottom-dock',
      'designer-terminal-fill',
    ])
    expect(byTest(wrapper, 'designer-bottom-dock').find('[data-test="designer-inspector"]').exists()).toBe(true)
    expect(byTest(wrapper, 'designer-body').attributes('data-left-width')).toBe('280')
    expect(byTest(wrapper, 'designer-body').attributes('data-right-width')).toBe('300')
  })

  it('shows every area as the initial-state design draws it', async () => {
    const wrapper = await mountDesignerShell()

    expectUnselectedState(wrapper)
    // On entry no right part has been mounted at all.
    expect(wrapper.find('[data-test^="designer-right-pane-"]').exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-palette"]').exists()).toBe(false)
  })

  it('keeps the Project tree shown and unselected, on the entered Project context', async () => {
    const wrapper = await mountDesignerShell()

    expect(treeLabels(wrapper)).toEqual(['Alpha', 'UI 개선'])
    expect(byTest(wrapper, 'project-explorer-tree').findAll('[aria-selected="true"]')).toHaveLength(0)
    expect(wrapper.getComponent(ProjectExplorer).props('projectId')).toBe('p')
    expect(useProjectStore().currentProjectId).toBe('p')
    // Only the tree, the badge reads and the permission reads happen before a Flow opens; no Git / Conversation data.
    const reads = apiFake.requests.filter((request) => request.method === 'GET')
    expect(reads.map((request) => request.path)).toEqual(expect.arrayContaining(['/api/v1/q', '/api/v1/ai-invoke/active-all', '/api/v1/projects/p/notifications']))
    const questionReads = reads.filter((request) => request.path === '/api/v1/q')
    expect(questionReads.every((request) => JSON.stringify(request.query) === '{"project_id":"p"}')).toBe(true)
    expect(workReads(apiFake.requests)).toEqual([])
  })

  // The File menu follows each command's own precondition: with the entered Project context the Group / Flow commands and
  // Project Close are available, Group Close waits for a chosen Group and Flow Close for an open Flow. Edit / Run / View
  // still wait for the work target.
  it('enables only the confirmed menu items', async () => {
    const wrapper = await mountDesignerShell()

    const file = await openMenu(wrapper, 'file')
    expect(commandStates(file)).toEqual({
      enabled: ['project.new', 'project.open', 'project.close', 'group.new', 'group.open', 'flow.new', 'flow.open', 'designer.preferences', 'designer.close'],
      disabled: ['group.close', 'flow.close'],
    })
    const subs = file.findAll('[data-test="designer-menu-sub"]')
    expect(subs.map((sub) => [sub.attributes('data-sub'), isDisabled(sub)])).toEqual([
      ['recent-project', false],
      ['recent-group', false],
      ['recent-flow', false],
    ])

    for (const key of ['edit', 'run', 'view']) {
      const pop = await openMenu(wrapper, key)
      expect(commandStates(pop).enabled, key).toEqual([])
    }
    const view = await openMenu(wrapper, 'view')
    expect(isDisabled(view.get('[data-test="designer-menu-sub"][data-sub="density"]'))).toBe(true)

    const windowMenu = await openMenu(wrapper, 'window')
    expect(windowMenu.findAll('.designer-menu-item').every((item) => !isDisabled(item))).toBe(true)
    const help = await openMenu(wrapper, 'help')
    expect(commandStates(help).disabled).toEqual([])
  })

  it('a disabled submenu does not open on hover', async () => {
    const wrapper = await mountDesignerShell()
    const view = await openMenu(wrapper, 'view')
    view.get('[data-sub="density"]').element.parentElement!.dispatchEvent(new MouseEvent('mouseenter'))
    await nextTick()
    expect(wrapper.find('[data-test="designer-menu-subpop"][data-sub="density"]').exists()).toBe(false)

    const file = await openMenu(wrapper, 'file')
    await file.get('[data-test="designer-menu-sub"][data-sub="recent-project"]').trigger('click')
    expect(wrapper.find('[data-test="designer-menu-subpop"][data-sub="recent-project"]').exists()).toBe(true)
  })

  it('both toolbar run buttons stay visible and disabled without an open Flow', async () => {
    const wrapper = await mountDesignerShell()
    const buttons = wrapper.findAll('[data-test="designer-tool-run"]')
    expect(buttons.map((button) => button.attributes('data-command'))).toEqual(['run.next', 'run.all'])
    expect(buttons.every(isDisabled)).toBe(true)
    await settle()
    expect(apiFake.requests.filter((request) => request.path.includes('/flows/') || request.path.includes('/runs'))).toEqual([])
  })
})
