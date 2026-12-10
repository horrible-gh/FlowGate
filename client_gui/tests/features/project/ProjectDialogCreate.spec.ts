import { describe, expect, it } from 'vitest'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake } from '@testkit/network/apiFake'
import {
  WORKSPACE_ACTIONS,
  grantNewProject,
  resetCapabilities,
  wireBlock,
} from '@testkit/seed/shared/permissions/capabilities'
import { fakeClock } from '@testkit/time/fakeClock'
import { settle } from '@testkit/time/settle'
import { waitUntil } from '@testkit/time/waitUntil'
import ProjectDialog from '@/features/project/ProjectDialog.vue'
import { useProjectStore } from '@/features/project/store'
import {
  answerCreate,
  answerProjects,
  answerSuggest,
  answerWorkspaces,
  clickNewProjectButton,
  clickOn,
  createdAs,
  listOf,
  rawProject,
  selectedRowProjectId,
  suggestedAs,
  typeInto,
} from '@testkit/seed/features/project/projectDialogFixtures'

const PRIMARY = '.pcd-actions .ui-btn--primary'
const rowCount = (): number => document.querySelectorAll('.project-row').length
const createTitle = (): string => document.querySelector('.pcd-title')?.textContent ?? ''

describe('features/project/ProjectDialog creating Projects', () => {
  it('never renders a recent-projects section or a favorite star', async () => {
    grantNewProject(false)
    answerProjects(listOf(rawProject('a')))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await waitUntil(() => expect(rowCount()).toBe(1))

    const surfaceText = document.querySelector('.ui-modal-surface')?.textContent ?? ''
    expect(surfaceText).not.toContain('최근 프로젝트')
    expect(document.querySelector('.project-star')).toBeNull()
    expect(surfaceText).not.toContain('★')
  })

  it('disables the new-project entry point with the server reason when the workspace refuses creating', async () => {
    grantNewProject(false)
    answerProjects(listOf())
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await settle()
    const newButton = Array.from(document.querySelectorAll<HTMLButtonElement>('.pd-intro .ui-btn'))
      .find((el) => el.textContent?.includes('새 프로젝트'))
    expect(newButton).toBeTruthy()
    expect(newButton!.disabled).toBe(true)
    expect(newButton!.getAttribute('title')).toContain('워크스페이스')
  })

  it('shows the new-project entry point for an admin, opening the create dialog on click', async () => {
    grantNewProject(true)
    answerProjects(listOf(rawProject('a')))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await settle()

    clickNewProjectButton()
    await settle()
    expect(createTitle()).toBe('새 프로젝트')
  })

  it('places the new-project action in the intro row, and the search on its own row below', async () => {
    grantNewProject(true)
    answerProjects(listOf(rawProject('a')))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await settle()

    expect(document.querySelector('.pd-intro .ui-btn')).not.toBeNull()
    expect(document.querySelector('.pd-intro .pd-search-input')).toBeNull()
    expect(document.querySelector('.pd-search .ui-btn')).toBeNull()
    expect(document.querySelector('.pd-search .pd-search-input')).not.toBeNull()
  })

  it('after a successful create closes the child, refreshes the list, selects the new Project and keeps the current one', async () => {
    fakeClock()
    grantNewProject(true)
    const list = answerProjects(listOf(rawProject('a')), listOf(rawProject('a'), rawProject('new-project', { project_name: 'New Project' })))
    answerCreate(createdAs(rawProject('new-project', { project_name: 'New Project' })))
    await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog()
    await waitUntil(() => expect(rowCount()).toBe(1))
    const priorCurrentId = store.currentProjectId

    clickNewProjectButton()
    await settle()
    typeInto('#pcd-name', 'New Project')
    typeInto('#pcd-id', 'new-project')
    await settle()
    clickOn(PRIMARY)
    await waitUntil(() => expect(store.projects.map((p) => p.id)).toEqual(['a', 'new-project']))
    await settle()

    expect(createTitle()).not.toBe('새 프로젝트')
    expect(store.currentProjectId).toBe(priorCurrentId)
    expect(document.querySelector('.ui-modal-overlay')).not.toBeNull()
    expect(selectedRowProjectId()).toBe('new-project')
    expect(list.requests).toHaveLength(2)
  })

  it('keeps the header guidance, search, list and new-project action, with no duplicate body guidance', async () => {
    grantNewProject(true)
    answerProjects(listOf(rawProject('a')))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await waitUntil(() => expect(rowCount()).toBe(1))

    expect(document.querySelector('.pd-intro-title')).toBeNull()
    expect(document.querySelector('.pd-intro-desc')).toBeNull()
    const surfaceText = document.querySelector('.ui-modal-surface')?.textContent ?? ''
    expect(surfaceText).not.toContain('프로젝트를 선택하세요.')
    expect(surfaceText).not.toContain('아래 목록에서 작업할 프로젝트를 선택하거나')
    expect(surfaceText).not.toContain('디자이너')
    expect(document.querySelector('.pd-head-title')?.textContent).toBe('프로젝트 열기')
    expect(document.querySelector('.pd-head-sub')?.textContent).toBe('기존 프로젝트를 선택하거나 새 프로젝트를 만드세요.')
    expect(document.querySelector('.pd-intro')?.textContent?.trim()).toBe('+ 새 프로젝트')
    expect(document.querySelector('.pd-search .pd-search-input')).not.toBeNull()
  })

  it('renders no intro row until the server has answered who may create a project', async () => {
    resetCapabilities()
    const answer = apiFake.hold()
    answerWorkspaces(answer.reply)
    answerProjects(listOf(rawProject('a')))
    await mountApp(ProjectDialog)
    useProjectStore().openDialog()
    await settle()
    expect(document.querySelector('.pd-intro')).toBeNull()
    expect(document.querySelector('.pd-body')?.firstElementChild?.classList.contains('pd-search')).toBe(true)

    answer.release(apiFake.ok({
      workspaces: [{ workspace_id: 'ws_default', is_default: true, capabilities: wireBlock(WORKSPACE_ACTIONS, 'member') }],
    }))
    await waitUntil(() => expect(document.querySelector('.pd-intro')).not.toBeNull())
  })

  it('closing the parent also closes the create dialog, and reopening does not resurrect it', async () => {
    grantNewProject(true)
    answerProjects(listOf(rawProject('a')))
    await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog()
    await waitUntil(() => expect(rowCount()).toBe(1))

    clickNewProjectButton()
    await settle()
    expect(document.querySelector('.pcd-title')).not.toBeNull()

    // The parent closes programmatically while the create dialog is still open.
    store.closeDialog()
    await settle()
    expect(document.querySelector('.ui-modal-overlay')).toBeNull()
    expect(createTitle()).not.toBe('새 프로젝트')

    store.openDialog()
    await waitUntil(() => expect(rowCount()).toBe(1))
    // The reopened parent must not resurrect the previous create session.
    expect(createTitle()).not.toBe('새 프로젝트')
  })

  it('a create still in flight when the parent closes and reopens does not leak into the new session', async () => {
    fakeClock()
    grantNewProject(true)
    answerProjects(listOf(rawProject('a')))
    const gate = apiFake.hold()
    answerCreate(gate.reply)
    answerSuggest(suggestedAs(null))
    await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog()
    await waitUntil(() => expect(rowCount()).toBe(1))

    clickNewProjectButton()
    await settle()
    typeInto('#pcd-name', 'Pending')
    typeInto('#pcd-id', 'pending')
    await settle()
    clickOn(PRIMARY)
    await settle()

    // The parent closes (cascading the child closed) while the create request is still pending.
    store.closeDialog()
    await settle()
    expect(createTitle()).not.toBe('새 프로젝트')

    store.openDialog()
    await waitUntil(() => expect(rowCount()).toBe(1))
    gate.release(createdAs(rawProject('pending', { project_name: 'Pending' })))
    await settle()

    // The stale create's success must not reopen the old child session or select a Project the new session never created.
    expect(createTitle()).not.toBe('새 프로젝트')
    expect(selectedRowProjectId()).not.toBe('pending')
  })
})
