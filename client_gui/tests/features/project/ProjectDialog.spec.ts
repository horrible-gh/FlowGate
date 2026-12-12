import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import { grantNewProject } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import ProjectDialog from '@/features/project/ProjectDialog.vue'
import { useProjectStore } from '@/features/project/store'
import {
  answerProjects,
  clickOn,
  listOf,
  rawProject,
  typeInto,
  withServerWords,
} from '@testkit/seed/features/project/projectDialogFixtures'

const rowCount = (): number => document.querySelectorAll('.project-row').length

describe('features/project/ProjectDialog', () => {
  it('renders nothing until the store opens the dialog, and fetches the active list on open', async () => {
    grantNewProject(false)
    const list = answerProjects(listOf(rawProject('a')))
    await mountApp(ProjectDialog)
    const store = useProjectStore()
    expect(document.querySelector('.ui-modal-overlay')).toBeNull()

    store.openDialog()
    await settle()
    expect(document.querySelector('.ui-modal-overlay')).not.toBeNull()
    expect(list.requests).toHaveLength(1)
  })

  it('shows LoadingState while the list is in flight, then the rows once it resolves', async () => {
    grantNewProject(false)
    const list = apiFake.hold()
    answerProjects(list.reply)
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await settle()
    expect(document.querySelector('.ui-loading-state')).not.toBeNull()

    list.release(listOf(rawProject('a')))
    await waitUntil(() => expect(document.querySelector('.ui-loading-state')).toBeNull())
    expect(rowCount()).toBe(1)
  })

  it('shows ErrorState with a retry on failure, and retry fetches the list again', async () => {
    grantNewProject(false)
    const list = answerProjects(withServerWords(500, 'offline'), listOf(rawProject('a')))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await waitUntil(() => expect(document.querySelector('.ui-error-state')).not.toBeNull())

    clickOn('.ui-error-state button')
    await waitUntil(() => expect(rowCount()).toBe(1))
    expect(list.requests).toHaveLength(2)
  })

  it('shows a distinct EmptyState when there are no Projects at all', async () => {
    grantNewProject(false)
    answerProjects(listOf())
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await settle()
    expect(document.querySelector('.ui-empty-state-title')?.textContent).toBe('프로젝트가 없습니다.')
  })

  it('search filters the list as the text changes, telling no results apart from no projects', async () => {
    grantNewProject(false)
    answerProjects(listOf(rawProject('alpha', { project_name: 'Alpha' }), rawProject('beta', { project_name: 'Beta' })))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await waitUntil(() => expect(rowCount()).toBe(2))

    typeInto('.pd-search-input', 'alpha')
    await settle()
    expect(rowCount()).toBe(1)
    expect(document.querySelector('.project-row-name')?.textContent).toBe('Alpha')

    typeInto('.pd-search-input', 'zzz-no-match')
    await settle()
    expect(rowCount()).toBe(0)
    expect(document.querySelector('.ui-empty-state-title')?.textContent).toBe('일치하는 프로젝트가 없습니다.')
  })

  it('opens with nothing selected when no current Project is saved either (no first-row default)', async () => {
    grantNewProject(false)
    answerProjects(listOf(rawProject('a'), rawProject('b')))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await waitUntil(() => expect(rowCount()).toBe(2))
    expect(document.querySelector('.project-row.is-selected')).toBeNull()
    expect(document.querySelector('[aria-pressed="true"]')).toBeNull()
    expect(document.querySelector('.project-row .ui-badge')).toBeNull()
  })

  it('clears the search text each time the dialog reopens', async () => {
    grantNewProject(false)
    answerProjects(listOf(rawProject('a'), rawProject('b')))
    await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog()
    await waitUntil(() => expect(rowCount()).toBe(2))

    typeInto('.pd-search-input', 'a')
    await settle()
    store.closeDialog()
    await settle()
    store.openDialog()
    await waitUntil(() => expect(rowCount()).toBe(2))
    expect((document.querySelector('.pd-search-input') as HTMLInputElement).value).toBe('')
  })

  it('drops the local selection once the search hides it instead of keeping it hidden', async () => {
    grantNewProject(false)
    answerProjects(listOf(rawProject('alpha', { project_name: 'Alpha' }), rawProject('beta', { project_name: 'Beta' })))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await waitUntil(() => expect(rowCount()).toBe(2))

    clickRowMain(1)
    await settle()
    expect(document.querySelectorAll('.project-row-main')[1].getAttribute('aria-pressed')).toBe('true')

    typeInto('.pd-search-input', 'alpha')
    await settle()
    expect(rowCount()).toBe(1)
    expect(document.querySelector('.project-row-main')?.getAttribute('aria-pressed')).toBe('false')
  })

  it('a list read that resolves after the dialog closed does not bring back a selection on reopen', async () => {
    grantNewProject(false)
    const first = apiFake.hold()
    answerProjects(first.reply, listOf(rawProject('a'), rawProject('b')))
    await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog()
    await settle()
    store.closeDialog()
    await settle()

    first.release(listOf(rawProject('a')))
    await settle()
    expect(document.querySelector('.ui-modal-overlay')).toBeNull()

    store.openDialog()
    await waitUntil(() => expect(rowCount()).toBe(2))
    expect(document.querySelector('.project-row.is-selected')).toBeNull()
  })

  it('ignores backdrop clicks and still closes on Escape', async () => {
    grantNewProject(false)
    answerProjects(listOf())
    await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog()
    await settle()

    const overlay = document.querySelector('.ui-modal-overlay')!
    overlay.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
    overlay.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }))
    await settle()
    expect(store.dialogOpen).toBe(true)

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await settle()
    expect(store.dialogOpen).toBe(false)
  })
})

function clickRowMain(index: number): void {
  ;(document.querySelectorAll('.project-row-main')[index] as HTMLElement).dispatchEvent(new MouseEvent('click', { bubbles: true }))
}
