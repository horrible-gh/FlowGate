/**
 * The Group menu part: archive, restore and delete items, their wording in three languages, and when the part hides them.
 */
import { describe, expect, it } from 'vitest'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { projectTreeMenu } from '@/features/designer/contextMenu/projectTreeMenu'
import { contextMenuMessages } from '@/features/designer/contextMenu/messages'
import { menuActionMessages } from '@/features/designer/contextMenu/attach/actionMessages'
import type { MenuAction } from '@/features/designer/contextMenu/types'

registerAppMessages(i18n)

const ARCHIVE_SET = ['group.newFlow', 'group.rename', 'group.archive', 'group.restore'] as const
const ALL = [...ARCHIVE_SET, 'group.delete'] as const
const keysOf = (model: ReturnType<typeof projectTreeMenu>) => model.items.map((item) => (item.kind === 'separator' ? '|' : item.key))
const deleteItem = (model: ReturnType<typeof projectTreeMenu>) =>
  model.items.find((item): item is MenuAction => item.kind === 'action' && item.key === 'group.delete')
const group = { kind: 'group' as const, projectId: 'p', groupId: 'module:p:ui' }

describe('the Group menu part: archive and restore', () => {
  it('ends with the archive item after a separator; an archived Group offers restore instead', () => {
    const open = projectTreeMenu({ target: group, available: { currentProject: true }, connected: ARCHIVE_SET })
    expect(keysOf(open)).toEqual(['group.newFlow', '|', 'group.rename', '|', 'group.archive'])
    expect(open.request('group.archive')).toEqual({ command: 'group.archive', target: group })
    const archived = projectTreeMenu({ target: { ...group, archived: true }, available: { currentProject: true, groupArchived: true }, connected: ARCHIVE_SET })
    expect(keysOf(archived)).toEqual(['group.newFlow', '|', 'group.rename', '|', 'group.restore'])
    expect(archived.request('group.archive')).toBeNull()
    expect(archived.request('group.restore')?.command).toBe('group.restore')
  })

  it('is hidden where the host does not connect it, and never offered for the "All" bucket', () => {
    const unconnected = projectTreeMenu({ target: group, available: { currentProject: true }, connected: ['group.newFlow', 'group.rename'] })
    expect(keysOf(unconnected)).toEqual(['group.newFlow', '|', 'group.rename'])
    const bucket = projectTreeMenu({ target: group, available: { currentProject: true, groupArchivable: false }, connected: ARCHIVE_SET })
    expect(keysOf(bucket)).toEqual(['group.newFlow', '|', 'group.rename'])
    const other = { ...group, projectId: 'other', groupId: 'module:other:ui' }
    const otherProject = projectTreeMenu({ target: other, available: { currentProject: false }, connected: ARCHIVE_SET })
    expect(otherProject.request('group.archive')).toEqual({ command: 'group.archive', target: other })
  })

  it.each(['ko', 'en', 'ja'] as const)('has its archive labels and window strings in %s', (locale) => {
    expect(contextMenuMessages[locale].groupArchive).toBeTruthy()
    expect(contextMenuMessages[locale].groupRestore).toBeTruthy()
    expect(menuActionMessages[locale].archive.note).toBeTruthy()
    expect(i18n.global.t('gui.designer.project_explorer.source_refusal.group.already_archived', {}, { locale })).not.toBe('gui.designer.project_explorer.source_refusal.group.already_archived')
    expect(i18n.global.t('gui.designer.project_explorer.group_menu', {}, { locale })).not.toBe('gui.designer.project_explorer.group_menu')
    expect(i18n.global.t('gui.designer.archive.group_restore_failed', {}, { locale })).not.toBe('gui.designer.archive.group_restore_failed')
  })
})

describe('the Group menu part: base branch', () => {
  const CONNECTED = ['group.newFlow', 'group.rename', 'group.baseBranch', 'group.archive', 'group.delete'] as const

  it('sits right after Rename and requests the window for that Group', () => {
    const menu = projectTreeMenu({ target: group, available: { currentProject: true, gitEnabled: true }, connected: CONNECTED })
    expect(keysOf(menu)).toEqual(['group.newFlow', '|', 'group.rename', 'group.baseBranch', '|', 'group.archive', '|', 'group.delete'])
    expect(menu.items.find((item) => item.kind === 'action' && item.key === 'group.baseBranch'))
      .toMatchObject({ icon: '⑂', labelKey: 'baseBranch', disabled: false })
    expect(menu.request('group.baseBranch')).toEqual({ command: 'group.baseBranch', target: group })
  })

  it('is left out of a Project without Git and of the bucket of Flows without a Group', () => {
    const noGit = projectTreeMenu({ target: group, available: { currentProject: true, gitEnabled: false }, connected: CONNECTED })
    expect(keysOf(noGit)).not.toContain('group.baseBranch')
    const bucket = projectTreeMenu({
      target: { ...group, groupId: 'module:p:none' }, available: { currentProject: true, gitEnabled: true, groupArchivable: false }, connected: CONNECTED,
    })
    expect(keysOf(bucket)).toEqual(['group.newFlow', '|', 'group.rename'])
  })

  it('is left out while it is not known whether the Project uses Git', () => {
    const unknown = projectTreeMenu({ target: group, available: { currentProject: true }, connected: CONNECTED })
    expect(keysOf(unknown)).not.toContain('group.baseBranch')
    expect(unknown.request('group.baseBranch')).toBeNull()
  })
})

describe('the Group menu part: delete', () => {
  it('ends with the delete item (danger) after its own separator, enabled, with no hint line, whatever the Flow count', () => {
    const empty = projectTreeMenu({ target: group, available: { currentProject: true }, connected: ALL })
    expect(keysOf(empty)).toEqual(['group.newFlow', '|', 'group.rename', '|', 'group.archive', '|', 'group.delete'])
    expect(deleteItem(empty)).toMatchObject({ danger: true, disabled: false, icon: '×', labelKey: 'groupDelete' })
    expect('hint' in deleteItem(empty)!).toBe(false)
    expect(empty.request('group.delete')).toEqual({ command: 'group.delete', target: group })
    // A Group with Flows is the same menu (no count / cannot-delete line); pressing it opens the refusal window (archive instead).
    // The menu no longer takes the Flow count at all, so a target carrying `flowTotal` changes nothing here.
    const busy = projectTreeMenu({ target: { ...group, flowTotal: 3 } as typeof group, available: { currentProject: true }, connected: ALL })
    expect(deleteItem(busy)).toMatchObject({ disabled: false })
    expect('hint' in deleteItem(busy)!).toBe(false)
    expect(keysOf(busy)).toEqual(keysOf(empty))
    expect(busy.request('group.delete')?.command).toBe('group.delete')
    // An archived Group keeps the same rule.
    const archived = projectTreeMenu({ target: { ...group, archived: true }, available: { currentProject: true, groupArchived: true }, connected: ALL })
    expect(keysOf(archived).slice(-3)).toEqual(['group.restore', '|', 'group.delete'])
  })

  it('is hidden where not connected; never for the "All" bucket; uses the selected group in another open project', () => {
    const unconnected = projectTreeMenu({ target: group, available: { currentProject: true }, connected: ALL.filter((c) => c !== 'group.delete') })
    expect(keysOf(unconnected)).not.toContain('group.delete')
    expect(keysOf(unconnected).at(-1)).toBe('group.archive')
    const bucket = projectTreeMenu({ target: group, available: { currentProject: true, groupArchivable: false }, connected: ALL })
    expect(keysOf(bucket)).toEqual(['group.newFlow', '|', 'group.rename'])
    const other = { ...group, projectId: 'other', groupId: 'module:other:ui' }
    const otherProject = projectTreeMenu({ target: other, available: { currentProject: false }, connected: ALL })
    expect(otherProject.request('group.delete')).toEqual({ command: 'group.delete', target: other })
  })

  it.each(['ko', 'en', 'ja'] as const)('has its delete label and the window strings in %s, and no hint lines', (locale) => {
    const m = contextMenuMessages[locale] as typeof contextMenuMessages.ko
    expect(m.groupDelete).toBeTruthy()
    expect('groupDeleteHint' in m).toBe(false)
    const w = menuActionMessages[locale].groupDelete
    for (const key of ['title', 'submit', 'archiveInstead', 'note', 'hint', 'blockedArchived'] as const) expect(w[key]).toBeTruthy()
    expect(w.blocked).toContain('{n}')
  })

  it('says the confirmed wording in Korean', () => {
    expect(contextMenuMessages.ko.groupDelete).toBe('그룹 삭제')
    expect(menuActionMessages.ko.groupDelete.blocked).toBe('Flow {n}개가 남아 있어 삭제할 수 없습니다. 먼저 아카이브하세요.')
    expect(menuActionMessages.ko.groupDelete.archiveInstead).toBe('대신 아카이브')
  })
})
