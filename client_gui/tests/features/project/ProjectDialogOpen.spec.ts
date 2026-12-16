import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { grantNewProject } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import ProjectDialog from '@/features/project/ProjectDialog.vue'
import { useProjectStore } from '@/features/project/store'
import { answerProjects, clickOn, listOf, rawProject } from '@testkit/seed/features/project/projectDialogFixtures'

const rowMains = (): NodeListOf<HTMLElement> => document.querySelectorAll<HTMLElement>('.project-row-main')
const rowItems = (): NodeListOf<HTMLElement> => document.querySelectorAll<HTMLElement>('.project-row')
const clickRowMain = (index: number): void => rowMains()[index]!.dispatchEvent(new MouseEvent('click', { bubbles: true }))
const doubleClickRowMain = (index: number): void => rowMains()[index]!.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))

describe('features/project/ProjectDialog opening Projects', () => {
  it('a row click only changes the dialog-local selection, never the current Project', async () => {
    grantNewProject(false)
    answerProjects(listOf(rawProject('a'), rawProject('b')))
    await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog()
    await waitUntil(() => expect(rowMains()).toHaveLength(2))
    const priorCurrentId = store.currentProjectId

    clickRowMain(1)
    await settle()
    expect(rowMains()[1]!.getAttribute('aria-pressed')).toBe('true')
    expect(store.currentProjectId).toBe(priorCurrentId)
    expect(document.querySelector('.ui-modal-overlay')).not.toBeNull()
  })

  it('an open button makes its row Project current and closes the dialog', async () => {
    grantNewProject(false)
    answerProjects(listOf(rawProject('a'), rawProject('b')))
    await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog()
    await waitUntil(() => expect(rowMains()).toHaveLength(2))

    clickOn('[data-project-id="b"] .project-row-open')
    await settle()
    expect(store.currentProjectId).toBe('b')
    expect(store.dialogOpen).toBe(false)
  })

  it('a row open action makes its Project current, raises the explicit-open signal and emits opened', async () => {
    grantNewProject(false)
    answerProjects(listOf(rawProject('a'), rawProject('b')))
    const { wrapper } = await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog()
    await waitUntil(() => expect(rowMains()).toHaveLength(2))

    clickOn('[data-project-id="b"] .project-row-open')
    await settle()
    expect(store.currentProjectId).toBe('b')
    expect(store.openProjectIds).toEqual(['b'])
    expect(wrapper.emitted('opened')).toHaveLength(1)
    expect((wrapper.emitted('opened')![0][0] as { id: string }).id).toBe('b')
    expect(store.explicitOpenProjectId).toBe('b')
    // Taking the signal clears it.
    expect(store.takeExplicitOpen()).toBe('b')
    expect(store.takeExplicitOpen()).toBeNull()
  })

  it('a plain row click or closing the dialog never raises the explicit-open signal or emits opened', async () => {
    grantNewProject(false)
    answerProjects(listOf(rawProject('a'), rawProject('b')))
    const { wrapper } = await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog()
    await waitUntil(() => expect(rowMains()).toHaveLength(2))

    clickRowMain(1)
    await settle()
    store.closeDialog()
    await settle()
    expect(wrapper.emitted('opened')).toBeUndefined()
    expect(store.takeExplicitOpen()).toBeNull()
  })

  it('a double-click on a row also opens it', async () => {
    grantNewProject(false)
    answerProjects(listOf(rawProject('a')))
    const { wrapper } = await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog()
    await waitUntil(() => expect(rowMains()).toHaveLength(1))

    doubleClickRowMain(0)
    await settle()
    expect(store.currentProjectId).toBe('a')
    expect(store.dialogOpen).toBe(false)
    expect((wrapper.emitted('opened')![0][0] as { id: string }).id).toBe('a')
  })

  it('opens with no current mark and no selection even when a current Project is saved in storage', async () => {
    localStorage.setItem('fg_current_project_id', 'a')
    grantNewProject(false)
    answerProjects(listOf(rawProject('a'), rawProject('b')))
    await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog()
    await waitUntil(() => expect(rowItems()).toHaveLength(2))

    // The saved id is not a choice made in this session: it is neither restored nor cleared.
    expect(store.currentProjectId).toBeNull()
    expect(localStorage.getItem('fg_current_project_id')).toBe('a')
    const rows = rowItems()
    expect(document.querySelector('.project-row .ui-badge')).toBeNull()
    expect(document.querySelector('.project-list')?.textContent).not.toContain('현재')
    expect(document.querySelector('.project-row.is-selected')).toBeNull()
    expect(document.querySelector('.project-list [aria-current]')).toBeNull()
    expect(document.querySelector('[aria-pressed="true"]')).toBeNull()
    expect(Array.from(document.querySelectorAll('.project-row-select-mark')).map((el) => el.textContent)).toEqual(['', ''])

    clickRowMain(1)
    await settle()
    expect(rows[1]!.classList.contains('is-selected')).toBe(true)
    expect(rows[1]!.querySelector('.project-row-select-mark')?.textContent).toBe('✓')
    expect(rows[0]!.classList.contains('is-selected')).toBe(false)
  })
})
