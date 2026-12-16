// The Group entries of the Designer File menu on the real Shell: Open, Close, Recent and New with its create dialog.
import { beforeEach, describe, expect, it } from 'vitest'
import { apiFake } from '@testkit/network/apiFake'
import { networkError } from '@testkit/network/httpErrors'
import { useProjectStore } from '@/features/project'
import {
  chooseCommand, chooseRecent, click, clickIn, dialog, dialogIds, disabledCommands, expectUnselected, explorerRow, flush, get,
  leftDock, mountShell, node, openRecent, posted, recentEntries, rowLabels, serveFileMenu, treeReads, typeIn,
  type FileMenuServer,
} from '@testkit/seed/features/designer/fileMenu/fileMenuShell'

let server: FileMenuServer

beforeEach(() => { server = serveFileMenu() })

describe('File menu Group commands', () => {
  it('lists the Groups of the Project on Open; the chosen one is selected and unfolded in the Explorer, and recorded', async () => {
    const w = await mountShell()
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'core'])
    expect(recentEntries(await openRecent(w, 'group'))).toEqual([])

    await chooseCommand(w, 'group.open')
    expect(dialog('[data-test="designer-open-dialog"]').getAttribute('data-kind')).toBe('group')
    const items = [...document.querySelectorAll('[data-test="designer-open-item"]')].map((item) => [item.getAttribute('data-id'), item.textContent?.trim()])
    expect(items).toEqual([['module:p:ui', 'UI 개선2'], ['module:p:core', 'core1']])

    await typeIn('[data-test="designer-open-search"]', 'ui')
    expect(dialogIds('[data-test="designer-open-item"]')).toEqual(['module:p:ui'])

    await clickIn('[data-test="designer-open-item"][data-id="module:p:ui"]')
    expect(document.querySelector('[data-test="designer-open-dialog"]')).toBeNull()
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'Designer v0.2', 'Canvas', 'core'])
    expect(explorerRow(w, 'UI 개선').attributes('aria-selected')).toBe('true')
    expect(explorerRow(w, 'UI 개선').attributes('aria-expanded')).toBe('true')
    expect(leftDock(w).attributes('data-mode')).toBe('project')
    // A Group is a selection, not a work target.
    expectUnselected(w)
    expect(recentEntries(await openRecent(w, 'group'))).toEqual([['module:p:ui', 'UI 개선']])
    expect(await disabledCommands(w)).toEqual(['flow.close'])
  })

  it('folds the chosen Group and clears the selection on Close', async () => {
    const w = await mountShell()
    // One click chooses the Group and opens it (a second click would close it).
    await click(w, 'UI 개선')
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'Designer v0.2', 'Canvas', 'core'])

    await chooseCommand(w, 'group.close')
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'core'])
    expect(get(w, 'project-explorer-tree').findAll('[aria-selected="true"]')).toHaveLength(0)
    expect(await disabledCommands(w)).toEqual(['group.close', 'flow.close'])
  })

  it('shows the Groups of the current Project only under Recent and opens one', async () => {
    const w = await mountShell()
    const store = useProjectStore()
    store.recordRecentGroup({ id: 'module:q:m', name: 'm', projectId: 'q' })
    store.recordRecentGroup({ id: 'module:p:core', name: 'core', projectId: 'p' })
    expect(recentEntries(await openRecent(w, 'group'))).toEqual([['module:p:core', 'core']])

    await chooseRecent(w, 'group', 'module:p:core')
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'core', 'Engine'])
    expect(explorerRow(w, 'core').attributes('aria-selected')).toBe('true')
  })

  it('creates the Group on New, re-reads the tree and opens the new Group', async () => {
    apiFake.on('POST /api/v1/slug/romanize', apiFake.ok({ suggested: 'infra' }))
    apiFake.on('POST /api/v1/projects/:project/modules', (request) => {
      const body = request.body as { name: string; title: string }
      server.trees.p.push(node({ id: `module:p:${body.name}`, parent_id: 'project:p', node_type: 'module', label: body.name, title: body.title }))
      return apiFake.ok({ ok: true, module_id: `p:${body.name}`, project_id: 'p', name: body.name, title: body.title })
    })
    const w = await mountShell()
    const treeReadsBefore = treeReads()

    await chooseCommand(w, 'group.new')
    expect(dialog('[data-test="designer-group-create"]')).toBeTruthy()
    // Nothing filled: the create is refused with the field errors and no request is made.
    await clickIn('[data-test="designer-group-create-submit"]')
    expect(posted('/api/v1/projects/p/modules')).toEqual([])
    expect(dialog('[data-test="designer-group-create"]').textContent).toContain('이름을 입력하세요.')

    await typeIn('[data-test="designer-group-create-title"]', 'Infra')
    await clickIn('[data-test="designer-group-create-suggest"]')
    expect(posted('/api/v1/slug/romanize')).toEqual([{ text: 'Infra' }])
    expect((dialog('[data-test="designer-group-create-name"]') as HTMLInputElement).value).toBe('infra')

    await typeIn('[data-test="designer-group-create-name"]', 'Infra Key')
    expect(dialog('[data-test="designer-group-create"]').textContent).toContain('영문 소문자, 숫자, -, _ 만 사용할 수 있습니다.')
    await typeIn('[data-test="designer-group-create-name"]', 'infra')

    await clickIn('[data-test="designer-group-create-submit"]')
    await flush()
    expect(posted('/api/v1/projects/p/modules')).toEqual([{ name: 'infra', title: 'Infra' }])
    expect(document.querySelector('[data-test="designer-group-create"]')).toBeNull()
    expect(treeReads()).toBe(treeReadsBefore + 1)
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'core', 'Infra'])
    expect(explorerRow(w, 'Infra').attributes('aria-selected')).toBe('true')
    expect(explorerRow(w, 'Infra').attributes('aria-expanded')).toBe('true')
    expect(recentEntries(await openRecent(w, 'group'))).toEqual([['module:p:infra', 'Infra']])
    expectUnselected(w)
  })

  it('stays in the create dialog with the localized error when the server gives no words', async () => {
    apiFake.on('POST /api/v1/projects/:project/modules', networkError())
    const w = await mountShell()
    await chooseCommand(w, 'group.new')
    await typeIn('[data-test="designer-group-create-title"]', 'Infra')
    await typeIn('[data-test="designer-group-create-name"]', 'infra')
    await clickIn('[data-test="designer-group-create-submit"]')
    await flush()
    expect(dialog('[data-test="designer-group-create-error"]').textContent?.trim()).toBe('생성하지 못했습니다.')
    expect(rowLabels(w)).toEqual(['Alpha', 'UI 개선', 'core'])
  })
})
