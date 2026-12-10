import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { grantNewProject } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import ProjectDialog from '@/features/project/ProjectDialog.vue'
import { useProjectStore } from '@/features/project/store'
import { answerProjects, clickNewProjectButton, listOf, rawProject } from '@testkit/seed/features/project/projectDialogFixtures'

const searchInput = (): HTMLInputElement => document.querySelector('.pd-search-input') as HTMLInputElement
const slashKey = (): KeyboardEvent => new KeyboardEvent('keydown', { key: '/', cancelable: true })

describe('features/project/ProjectDialog focus and keys', () => {
  it('the search control is the shared Input primitive, not a hand-rolled input', async () => {
    grantNewProject(false)
    answerProjects(listOf(rawProject('a')))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await settle()

    const search = searchInput()
    expect(search.classList.contains('ui-input')).toBe(true)
    expect(search.getAttribute('type')).toBe('search')
    expect(search.getAttribute('aria-label')).toBe('프로젝트 검색')
    expect(search.hasAttribute('data-modal-autofocus')).toBe(true)
  })

  it('autofocuses the search input on open', async () => {
    grantNewProject(false)
    answerProjects(listOf(rawProject('a')))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await settle(2)
    expect(document.activeElement).toBe(searchInput())
  })

  it('the "/" shortcut focuses search without taking a literal "/" typed into another field', async () => {
    grantNewProject(true)
    answerProjects(listOf(rawProject('a')))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await waitUntil(() => expect(document.querySelectorAll('.project-row')).toHaveLength(1))

    searchInput().blur()
    document.body.focus()
    document.dispatchEvent(slashKey())
    await settle()
    expect(document.activeElement).toBe(searchInput())

    // Typing "/" while already inside a text field (the create form) must not be taken away from that field.
    clickNewProjectButton()
    await settle(2)
    const nameInput = document.querySelector('#pcd-name') as HTMLInputElement
    nameInput.focus()
    document.dispatchEvent(slashKey())
    await settle()
    expect(document.activeElement).toBe(nameInput)
  })

  it('the "/" shortcut does nothing while the create dialog is open, since this dialog is not topmost', async () => {
    grantNewProject(true)
    answerProjects(listOf(rawProject('a')))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await waitUntil(() => expect(document.querySelectorAll('.project-row')).toHaveLength(1))

    clickNewProjectButton()
    await settle(2)
    const closeButton = document.querySelector('.pcd-head .ui-icon-btn') as HTMLElement
    closeButton.focus()
    document.dispatchEvent(slashKey())
    await settle()
    expect(document.activeElement).not.toBe(searchInput())
  })
})
