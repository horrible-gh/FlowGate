/** The ⋯ menus of the mobile tree: the Designer's own project tree menu, on every Project, Group and Flow row. */
import { beforeEach, describe, expect, it } from 'vitest'
import MobileFlowPicker from '@/app/mobile/screens/MobileFlowPicker.vue'
import { projectTreeMenu, type ProjectAvailability } from '@/features/designer/contextMenu/projectTreeMenu'
import type { MenuCommand, ProjectTarget } from '@/features/designer/contextMenu/types'
import { useProjectStore } from '@/features/project'
import { apiFake } from '@testkit/network/apiFake'
import { httpError } from '@testkit/network/httpErrors'
import {
  chooseItem, menuItems, mountMobile, openRowMenu, serveMobileTree, sheet, shownItems, treeRow, type MobileTreeServer,
} from '@testkit/seed/app/mobile/treeMenu'
import { settle } from '@testkit/time/settle'

const CONNECTED: MenuCommand[] = [
  'project.newGroup', 'project.refresh', 'project.close', 'group.newFlow', 'group.rename', 'group.baseBranch', 'group.archive', 'group.restore', 'group.delete',
  'flow.rename', 'flow.baseBranch', 'flow.archive', 'flow.restore', 'flow.delete',
]
const listed = (target: ProjectTarget, available: Partial<ProjectAvailability> = {}) =>
  menuItems(projectTreeMenu({ target, available: { currentProject: true, ...available }, connected: CONNECTED }))
const keys = () => shownItems().map((item) => (item === '|' ? item : item.key))
const flow = (flowId: string): ProjectTarget => ({ kind: 'flow', projectId: 'p', groupId: 'module:p:ui', flowId })
const group = (key: string): ProjectTarget => ({ kind: 'group', projectId: 'p', groupId: `module:p:${key}` })
const headText = () => sheet()!.querySelector('.mas-head')!.textContent

let server: MobileTreeServer
beforeEach(() => {
  server = serveMobileTree()
})

async function mountPicker(options: { archived?: boolean; gitEnabled?: boolean } = {}) {
  if (options.gitEnabled !== undefined) {
    apiFake.on('GET /api/v1/projects/:project/git/work-base-options', apiFake.ok({ git_enabled: options.gitEnabled, branches: [] }))
  }
  const w = await mountMobile(MobileFlowPicker)
  if (options.archived) {
    await w.get('[data-test="project-explorer-include-archived"]').setValue(true)
    await settle(3)
  }
  return w
}

describe('mobile tree row menus', () => {
  it('the Project row has its menu: New group, Refresh, Close project', async () => {
    const w = await mountPicker()
    await openRowMenu(w, 'project', 'Alpha')
    expect(shownItems()).toEqual(listed({ kind: 'project', projectId: 'p', more: true }))
    expect(keys()).toEqual(['project.newGroup', 'project.refresh', 'project.close'])
    expect(headText()).toBe('Alpha프로젝트')
  })

  it('a Group row has the whole Group menu, with its icons and separators', async () => {
    const w = await mountPicker({ gitEnabled: true })
    await openRowMenu(w, 'group', 'UI')
    expect(shownItems()).toEqual(listed(group('ui'), { gitEnabled: true }))
    expect(keys()).toEqual(['group.newFlow', '|', 'group.rename', 'group.baseBranch', '|', 'group.archive', '|', 'group.delete'])
    expect(headText()).toBe('UI그룹 · 플로우 2개')
  })

  it('a Group row opens the Group base branch window', async () => {
    const w = await mountPicker({ gitEnabled: true })
    await openRowMenu(w, 'group', 'UI')
    await chooseItem('group.baseBranch')
    expect(document.querySelector('[data-test="group-base-current"]')?.textContent).toBe('지정 안 함')
    expect(document.querySelector('[data-test="group-base"]')?.getAttribute('data-state')).toBe('editable')
  })

  it('an archived Group offers its restore in the place of the archive', async () => {
    const w = await mountPicker({ archived: true })
    await openRowMenu(w, 'group', 'Old')
    expect(shownItems()).toEqual(listed(group('old'), { groupArchived: true }))
    expect(keys()).toContain('group.restore')
  })

  it('the bucket of ungrouped Flows has a menu too, with New flow and Rename only', async () => {
    const w = await mountPicker({ gitEnabled: true })
    await openRowMenu(w, 'group', 'All')
    expect(shownItems()).toEqual(listed(group('none'), { gitEnabled: true, groupArchivable: false }))
    expect(keys()).toEqual(['group.newFlow', '|', 'group.rename'])
  })

  it('a Flow row has the whole Flow menu once its archive state is read', async () => {
    const w = await mountPicker()
    await openRowMenu(w, 'flow', 'Canvas')
    expect(shownItems()).toEqual(listed(flow('p.ui.0002'), { archived: false, archiveEligible: true }))
    expect(keys()).toEqual(['flow.rename', 'flow.baseBranch', '|', 'flow.archive', '|', 'flow.delete'])
    expect(shownItems().every((item) => item === '|' || !item.disabled)).toBe(true)
  })

  it('an archived Flow can only be restored', async () => {
    const w = await mountPicker({ archived: true })
    await openRowMenu(w, 'flow', 'Draft')
    expect(shownItems()).toEqual(listed(flow('p.ui.0003'), { archived: true }))
    expect(shownItems().flatMap((item) => (item !== '|' && !item.disabled ? [item.key] : []))).toEqual(['flow.restore'])
  })

  it('a running Flow turns only Archive off and says why under it', async () => {
    server.runs = { 'p.ui.0002': 'running' }
    const w = await mountPicker()
    await openRowMenu(w, 'flow', 'Canvas')
    const reason = '진행 중인 작업이 있습니다.'
    expect(shownItems()).toEqual(listed(flow('p.ui.0002'), { archived: false, archiveEligible: false, archiveReason: reason }))
    expect(shownItems().flatMap((item) => (item !== '|' && item.disabled ? [[item.key, item.reason]] : []))).toEqual([['flow.archive', reason]])
  })

  it('a running Flow has its mark, and its row is still named by its number and name only', async () => {
    server.runs = { 'p.ui.0002': 'running' }
    const w = await mountPicker()
    await treeRow(w, 'UI').get('.explorer-row').trigger('click')
    await settle(3)
    const canvas = treeRow(w, 'Canvas')
    expect(canvas.get('[data-test="project-explorer-flow-run"]').attributes('data-run-status')).toBe('running')
    expect(canvas.attributes('aria-label')).toBe('F2 Canvas')
    expect(canvas.get('.explorer-row').attributes('title')).toBe('F2 Canvas')
    expect(treeRow(w, 'Designer').find('[data-test="project-explorer-flow-activity"]').exists()).toBe(false)
  })

  it('a Project known to have no Git shows no base branch item', async () => {
    const w = await mountPicker({ gitEnabled: false })
    await useProjectStore().loadWorkBaseOptions('p')
    await openRowMenu(w, 'flow', 'Canvas')
    expect(shownItems()).toEqual(listed(flow('p.ui.0002'), { archived: false, archiveEligible: true, gitEnabled: false }))
    expect(keys()).not.toContain('flow.baseBranch')
  })

  it('a Group menu of a Project not asked about Git yet gets the base branch only once it answers yes', async () => {
    const held = apiFake.hold()
    apiFake.on('GET /api/v1/projects/:project/git/work-base-options', held.reply)
    const w = await mountPicker()
    await openRowMenu(w, 'group', 'UI')
    expect(keys()).toContain('group.rename')
    expect(keys()).not.toContain('group.baseBranch')
    held.release(apiFake.ok({ git_enabled: true, branches: [] }))
    await settle(3)
    expect(keys()).toContain('group.baseBranch')
  })

  it('a Group menu of a Project without Git never shows the base branch', async () => {
    const w = await mountPicker({ gitEnabled: false })
    await openRowMenu(w, 'group', 'UI')
    expect(keys()).toContain('group.rename')
    expect(keys()).not.toContain('group.baseBranch')
  })

  it('a Group menu leaves the base branch out when the Git read fails', async () => {
    apiFake.on('GET /api/v1/projects/:project/git/work-base-options', httpError(500, { ok: false }))
    const w = await mountPicker()
    await openRowMenu(w, 'group', 'UI')
    expect(keys()).toContain('group.rename')
    expect(keys()).not.toContain('group.baseBranch')
  })

  it('pressing a row menu opens no Flow, and the menu closes when its row leaves the tree', async () => {
    const w = await mountPicker()
    await openRowMenu(w, 'flow', 'Canvas')
    expect(treeRow(w, 'Canvas').attributes('aria-selected')).toBe('false')
    expect(sheet()).not.toBeNull()
    server.tree = server.tree.filter((node) => node.id !== 'p.ui.0002')
    await w.get('[data-test="project-explorer-refresh"]').trigger('click')
    await settle(3)
    expect(sheet()).toBeNull()
  })
})
