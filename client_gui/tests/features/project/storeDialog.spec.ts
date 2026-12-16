/**
 * Project store around the Project Dialog: its open and close, the create request it is opened with, and project creation.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { apiFake } from '@testkit/network/apiFake'
import { duplicateRefused, withServerWords } from '@testkit/seed/features/project/projectDialogFixtures'
import { mountApp } from '@testkit/mount/mountApp'
import { settle } from '@testkit/time/settle'
import { grantNewProject } from '@testkit/seed/shared/permissions/capabilities'
import { PROJECTS, projectList, rawProject } from '@testkit/seed/features/project/storeFixtures'
import ProjectDialog from '@/features/project/ProjectDialog.vue'
import { useProjectStore } from '@/features/project/store'

const CURRENT_KEY = 'fg_current_project_id'

beforeEach(() => {
  setActivePinia(createPinia())
  apiFake.on(PROJECTS, apiFake.ok(projectList('a')))
})

describe('Dialog open/close', () => {
  it('opening the Dialog triggers a list fetch', async () => {
    const store = useProjectStore()
    store.openDialog()
    expect(store.dialogOpen).toBe(true)
    await settle()
    expect(apiFake.sequence()).toEqual(['GET /api/v1/projects'])
  })

  it('closing clears loading/error', async () => {
    apiFake.on(PROJECTS, withServerWords(500, 'offline'))
    const store = useProjectStore()
    await store.fetchProjects()
    expect(store.error).toBe('offline')

    store.closeDialog()

    expect(store.dialogOpen).toBe(false)
    expect(store.loading).toBe(false)
    expect(store.error).toBeNull()
  })

  it('a stale fetch that resolves after close does not resurrect loading/error or reopen the Dialog', async () => {
    const held = apiFake.hold()
    apiFake.on(PROJECTS, held.reply)
    const store = useProjectStore()

    store.openDialog()
    expect(store.loading).toBe(true)

    store.closeDialog()
    held.release(apiFake.ok(projectList('a')))
    await settle()

    expect(store.dialogOpen).toBe(false)
    expect(store.loading).toBe(false)
    expect(store.error).toBeNull()
    expect(store.projects).toEqual([])
  })
})

describe('openDialog with the create request', () => {
  it('is readable once, and only when asked for; closeDialog drops it', () => {
    const store = useProjectStore()
    store.openDialog()
    expect(store.takeCreateRequest()).toBe(false)
    store.closeDialog()

    store.openDialog({ create: true })
    expect(store.dialogOpen).toBe(true)
    expect(store.takeCreateRequest()).toBe(true)
    expect(store.takeCreateRequest()).toBe(false)
    store.closeDialog()

    store.openDialog({ create: true })
    store.closeDialog()
    expect(store.takeCreateRequest()).toBe(false)
  })

  it('ProjectDialog opens the create child for an admin and not for anyone else', async () => {
    grantNewProject(true)
    apiFake.on(PROJECTS, apiFake.ok(projectList()))
    const { wrapper } = await mountApp(ProjectDialog)
    const store = useProjectStore()
    store.openDialog({ create: true })
    await settle()
    expect(document.querySelectorAll('.ui-modal-overlay')).toHaveLength(2)
    expect(document.body.textContent).toContain('새 프로젝트')
    store.closeDialog()
    await settle()
    expect(document.querySelectorAll('.ui-modal-overlay')).toHaveLength(0)

    // A plain open afterwards shows the list only.
    store.openDialog()
    await settle()
    expect(document.querySelectorAll('.ui-modal-overlay')).toHaveLength(1)
    store.closeDialog()
    wrapper.unmount()

    grantNewProject(false)
    const member = await mountApp(ProjectDialog)
    const memberStore = useProjectStore()
    memberStore.openDialog({ create: true })
    await settle()
    expect(document.querySelectorAll('.ui-modal-overlay')).toHaveLength(1)
    expect(memberStore.takeCreateRequest()).toBe(false)
    member.wrapper.unmount()
  })
})

describe('createProject', () => {
  it('creates, then refreshes the active list, without changing current project', async () => {
    apiFake.on(PROJECTS, apiFake.ok(projectList('a')), apiFake.ok(projectList('a', 'new')))
    apiFake.on('POST /api/v1/projects', apiFake.ok(rawProject('new', 'New')))

    const store = useProjectStore()
    await store.fetchProjects()
    const priorCurrentId = store.currentProject?.id

    const created = await store.createProject({ name: 'New', id: 'new' })

    expect(created?.id).toBe('new')
    expect(store.projects.map((p) => p.id)).toEqual(['a', 'new'])
    expect(store.currentProject?.id).toBe(priorCurrentId)
  })

  it('propagates a create failure without touching store.error', async () => {
    apiFake.on('POST /api/v1/projects', duplicateRefused('project_name_conflict', 'project_name', 'existing', 'Dup', 'duplicate name'))

    const store = useProjectStore()
    await store.fetchProjects()

    await expect(store.createProject({ name: 'Dup', id: 'dup' })).rejects.toMatchObject({ message: 'duplicate name', code: 'project_name_conflict', field: 'project_name', projectId: 'existing', projectName: 'Dup' })
    expect(store.error).toBeNull()
  })

  it('skips the post-create refresh when the Dialog closes while the create request is in flight', async () => {
    const held = apiFake.hold()
    apiFake.on('POST /api/v1/projects', held.reply)

    const store = useProjectStore()
    store.openDialog()
    await settle()
    const sentBefore = apiFake.requests.length

    const createCall = store.createProject({ name: 'New', id: 'new' })
    await settle()
    store.closeDialog()
    held.release(apiFake.ok(rawProject('new', 'New')))
    await createCall
    await settle()

    expect(apiFake.sequence().slice(sentBefore)).toEqual(['POST /api/v1/projects'])
    expect(store.dialogOpen).toBe(false)
  })

  it('clears loading once a create fails while an earlier fetch it invalidated is still in flight', async () => {
    const held = apiFake.hold()
    apiFake.on(PROJECTS, held.reply)
    apiFake.on('POST /api/v1/projects', duplicateRefused('project_name_conflict', 'project_name', 'existing', 'Dup', 'duplicate name'))

    const store = useProjectStore()
    const fetchCall = store.fetchProjects()
    expect(store.loading).toBe(true)

    await expect(store.createProject({ name: 'Dup', id: 'dup' })).rejects.toMatchObject({ message: 'duplicate name', code: 'project_name_conflict', field: 'project_name', projectId: 'existing', projectName: 'Dup' })
    expect(store.loading).toBe(false)
    expect(store.error).toBeNull()

    held.release(apiFake.ok(projectList('a')))
    await fetchCall
    expect(store.loading).toBe(false)
  })

  it('returns null for a create response invalidated by a close/reopen before it resolves', async () => {
    const held = apiFake.hold()
    apiFake.on('POST /api/v1/projects', held.reply)

    const store = useProjectStore()
    store.openDialog()
    await settle()

    const createCall = store.createProject({ name: 'New', id: 'new' })
    await settle()
    store.closeDialog()
    store.openDialog()
    await settle()

    held.release(apiFake.ok(rawProject('new', 'New')))
    const result = await createCall

    expect(result).toBeNull()
    expect(store.projects.map((p) => p.id)).toEqual(['a'])
  })

  it('returns null when a close/reopen lands while the post-create list refresh is still in flight', async () => {
    // The refresh after a successful create is the request held here; the reopen's list read joins it.
    const held = apiFake.hold()
    apiFake.on(PROJECTS, apiFake.ok(projectList()), held.reply)
    apiFake.on('POST /api/v1/projects', apiFake.ok(rawProject('new', 'New')))

    const store = useProjectStore()
    store.openDialog()
    await settle()

    const createCall = store.createProject({ name: 'New', id: 'new' })
    await settle()

    store.closeDialog()
    store.openDialog()
    await settle()

    held.release(apiFake.ok(projectList('a')))
    const result = await createCall

    expect(result).toBeNull()
    expect(store.projects.map((p) => p.id)).toEqual(['a'])
  })

  it('returns null instead of throwing when a create rejects after being invalidated by a close/reopen', async () => {
    const held = apiFake.hold()
    apiFake.on('POST /api/v1/projects', held.reply)

    const store = useProjectStore()
    store.openDialog()
    await settle()

    const createCall = store.createProject({ name: 'New', id: 'new' })
    await settle()
    store.closeDialog()
    store.openDialog()
    await settle()

    held.release(duplicateRefused('project_name_conflict', 'project_name', 'existing', 'Dup', 'duplicate name'))
    const result = await createCall

    expect(result).toBeNull()
    expect(store.error).toBeNull()
    expect(store.projects.map((p) => p.id)).toEqual(['a'])
  })

  it('does not set current project as a side effect of the first create from an empty list', async () => {
    apiFake.on(PROJECTS, apiFake.ok(projectList()), apiFake.ok(projectList('new')))
    apiFake.on('POST /api/v1/projects', apiFake.ok(rawProject('new', 'New')))

    const store = useProjectStore()
    await store.fetchProjects()
    expect(store.currentProject).toBeNull()

    const created = await store.createProject({ name: 'New', id: 'new' })

    expect(created?.id).toBe('new')
    expect(store.projects.map((p) => p.id)).toEqual(['new'])
    expect(store.currentProject).toBeNull()
    expect(localStorage.getItem(CURRENT_KEY)).toBeNull()
  })
})
