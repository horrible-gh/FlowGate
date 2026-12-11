import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { grantNewProject, setCurrentUserWithCaps } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import ProjectDialog from '@/features/project/ProjectDialog.vue'
import { useProjectStore } from '@/features/project/store'
import { projectWindowUi } from '@/features/project/windowState'
import { answerProjects, clickOn, listOf, rawProject } from '@testkit/seed/features/project/projectDialogFixtures'

const panel = (): HTMLElement | null => document.querySelector<HTMLElement>('.ui-modeless-panel')
const rowCount = (): number => document.querySelectorAll('.project-row').length
const clickAction = (action: string): void => (document.querySelector(`[data-modeless-action="${action}"]`) as HTMLElement).click()

// The Designer taskbar's [Open project] opens the project list as a floating window instead of the modal.
describe('features/project/ProjectDialog as a floating window', () => {
  it('opens without a backdrop, with the same search and list, and lights the taskbar state', async () => {
    setCurrentUserWithCaps({ username: 'member', email: null, isAdmin: false })
    grantNewProject(false)
    answerProjects(listOf(rawProject('a'), rawProject('b')))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog({ window: true })
    await waitUntil(() => expect(panel()).not.toBeNull())
    await settle()

    expect(document.querySelector('.ui-modal-overlay')).toBeNull()
    expect(document.querySelector('[data-test="project-window"] input[type="search"]')).not.toBeNull()
    expect(rowCount()).toBe(2)
    expect(projectWindowUi.open).toBe(true)
  })

  it('opens a project from the window and closes it, and the File menu path still opens the modal', async () => {
    setCurrentUserWithCaps({ username: 'member', email: null, isAdmin: false })
    grantNewProject(false)
    answerProjects(listOf(rawProject('a'), rawProject('b')))
    const { wrapper } = await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog({ window: true })
    await waitUntil(() => expect(rowCount()).toBe(2))

    clickOn('[data-project-id="b"] .project-row-open')
    await settle()
    expect(store.dialogOpen).toBe(false)
    expect(store.currentProjectId).toBe('b')
    expect(wrapper.emitted('opened')).toHaveLength(1)
    expect(projectWindowUi.open).toBe(false)

    store.openDialog()
    await waitUntil(() => expect(document.querySelector('.ui-modal-overlay')).not.toBeNull())
    expect(panel()).toBeNull()
  })

  it('brings a minimized window back when it is asked for again instead of opening a second one', async () => {
    setCurrentUserWithCaps({ username: 'member', email: null, isAdmin: false })
    grantNewProject(false)
    answerProjects(listOf(rawProject('a'), rawProject('b')))
    await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog({ window: true })
    await waitUntil(() => expect(panel()).not.toBeNull())

    clickAction('minimize')
    await settle()
    expect(document.querySelector('[data-modeless-action="restore"]')).not.toBeNull()
    expect(projectWindowUi.open).toBe(true)

    store.openDialog({ window: true })
    await waitUntil(() => expect(document.querySelector('[data-modeless-action="minimize"]')).not.toBeNull())
    expect(document.querySelectorAll('.ui-modeless-panel')).toHaveLength(1)

    clickAction('close')
    await settle()
    expect(store.dialogOpen).toBe(false)
    expect(panel()).toBeNull()
  })
})
