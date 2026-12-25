import { beforeEach, describe, expect, it } from 'vitest'
import { DesignerFileExplorer, ProjectExplorer } from '@/features/designer'
import { useProjectStore } from '@/features/project'
import { apiFake } from '@testkit/network/apiFake'
import {
  activateCanvas, byTest, explorerRow, isShown, mountDesignerShell, shellProject,
} from '@testkit/seed/features/designer/shell/designerShellScreen'
import {
  groupTreeReads,
  openFileToolAsTab,
  prepareShell,
  selectRightTab,
} from '@testkit/seed/features/designer/shell/shellScreenSetup'
import { settle } from '@testkit/time/settle'

beforeEach(() => {
  prepareShell()
})

describe('DesignerShell left Dock', () => {
  it('starts on the Project Explorer and makes the File Explorer only when the File tool is first shown', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)

    expect(byTest(wrapper, 'designer-left-dock').attributes('data-mode')).toBe('project')
    expect(isShown(byTest(wrapper, 'project-explorer').element)).toBe(true)
    expect(wrapper.findComponent(ProjectExplorer).props('projectId')).toBe('p')
    expect(wrapper.findComponent(DesignerFileExplorer).exists()).toBe(false)
    expect(wrapper.find('[data-test="designer-file-explorer"]').exists()).toBe(false)

    await openFileToolAsTab(wrapper)

    // The File Explorer lives in the right Dock; the left Dock keeps showing the Project Explorer.
    expect(byTest(wrapper, 'designer-left-dock').attributes('data-mode')).toBe('project')
    expect(isShown(byTest(wrapper, 'designer-right-pane-file').element)).toBe(true)
    expect(wrapper.findComponent(DesignerFileExplorer).props('projectId')).toBe('p')
    expect(isShown(byTest(wrapper, 'project-explorer').element)).toBe(true)
  })

  it('keeps the Explorer state across switches of the right tabs without reloading', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)
    await byTest(wrapper, 'project-explorer-search').setValue('Canvas')
    await settle()
    const before = groupTreeReads().length

    await openFileToolAsTab(wrapper)
    const fileExplorerElement = byTest(wrapper, 'designer-file-explorer').element
    await selectRightTab(wrapper, '대화')

    expect((byTest(wrapper, 'project-explorer-search').element as HTMLInputElement).value).toBe('Canvas')
    expect(groupTreeReads()).toHaveLength(before)

    await selectRightTab(wrapper, '소스')
    // Same File Explorer instance as before — not remounted.
    expect(byTest(wrapper, 'designer-file-explorer').element === fileExplorerElement).toBe(true)
  })

  it('collapses to a rail and expands back to the same width and Explorer state', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)
    await byTest(wrapper, 'project-explorer-search').setValue('Canvas')
    const explorerElement = byTest(wrapper, 'project-explorer').element

    await byTest(wrapper, 'designer-left-collapse').trigger('click')

    const dock = byTest(wrapper, 'designer-left-dock')
    expect(dock.attributes('data-collapsed')).toBe('true')
    expect(byTest(wrapper, 'designer-body').attributes('data-left-width')).toBe('40')
    expect(byTest(wrapper, 'designer-left-rail-mode').text()).toBe('프로젝트')
    expect(byTest(wrapper, 'designer-left-expand').attributes('aria-label')).toBe('좌측 패널 펼치기')
    // Collapse does not change the mode and keeps the Explorer mounted (hidden).
    expect(dock.attributes('data-mode')).toBe('project')
    expect(wrapper.find('[data-test="project-explorer"]').exists()).toBe(true)
    expect(isShown(byTest(wrapper, 'designer-left-explorers').element)).toBe(false)

    await byTest(wrapper, 'designer-left-expand').trigger('click')

    expect(dock.attributes('data-collapsed')).toBe('false')
    expect(wrapper.find('[data-test="designer-left-rail"]').exists()).toBe(false)
    expect(byTest(wrapper, 'designer-body').attributes('data-left-width')).toBe('280')
    expect(dock.attributes('data-mode')).toBe('project')
    expect(isShown(byTest(wrapper, 'designer-left-explorers').element)).toBe(true)
    expect(byTest(wrapper, 'project-explorer').element === explorerElement).toBe(true)
    expect((byTest(wrapper, 'project-explorer-search').element as HTMLInputElement).value).toBe('Canvas')
  })

  it('puts the collapse button in the one header row, right of the title, with an accessible name', async () => {
    const wrapper = await mountDesignerShell()
    const header = byTest(wrapper, 'designer-explorer-header')
    const button = header.get('[data-test="designer-left-collapse"]')
    expect(button.attributes('aria-label')).toBe('좌측 패널 접기')
    expect([...header.element.children].map((child) => child.getAttribute('data-test'))).toEqual([
      'designer-explorer-title',
      'designer-left-collapse',
    ])
  })

  it('has a single header row with the Project title and no tabs, and no explorer title of its own', async () => {
    const wrapper = await mountDesignerShell()
    await activateCanvas(wrapper)
    const dock = byTest(wrapper, 'designer-left-dock')
    const header = byTest(wrapper, 'designer-explorer-header')
    expect(byTest(wrapper, 'designer-explorer-title').text()).toBe('프로젝트')
    expect(header.findAll('[role="tab"]')).toHaveLength(0)
    expect(dock.text()).not.toContain('탐색기')
    // The Explorer does not repeat the title as a row of its own.
    expect(wrapper.find('.project-explorer-title').exists()).toBe(false)
  })

  it('draws the run and chat marks on the Flow rows of every open Project', async () => {
    apiFake.on('GET /api/v1/ai-invoke/project-activity', (request) => apiFake.ok({
      ok: true,
      flows: request.query.project_id === 'p'
        ? [{ group_id: 'p.ui.0002', run_status: 'running', chat_running: true }]
        : [{ group_id: 'q.m.0001', run_status: 'paused', chat_running: false }],
    }))
    const wrapper = await mountDesignerShell()
    await explorerRow(wrapper, 'UI 개선').trigger('click')
    await settle(3)
    const canvasRun = () => explorerRow(wrapper, 'Canvas').find('[data-test="project-explorer-flow-run"]')
    expect(canvasRun().attributes('data-run-status')).toBe('running')
    expect(explorerRow(wrapper, 'Canvas').find('[data-test="project-explorer-flow-chat"]').exists()).toBe(true)
    expect(explorerRow(wrapper, 'Designer v0.2').find('[data-test="project-explorer-flow-activity"]').exists()).toBe(false)

    useProjectStore().setCurrentProject(shellProject('q', 'Beta'))
    await settle(6)
    await explorerRow(wrapper, 'm').trigger('click')
    await settle(3)
    expect(explorerRow(wrapper, 'Beta Flow').find('[data-test="project-explorer-flow-run"]').attributes('data-run-status')).toBe('paused')
    expect(canvasRun().attributes('data-run-status')).toBe('running')
  })
})
