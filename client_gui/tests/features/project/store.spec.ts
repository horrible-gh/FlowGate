/**
 * Project store: the active list fetch, the current project that only an explicit open makes, and the stale-response guard.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { apiFake } from '@testkit/network/apiFake'
import { withServerWords } from '@testkit/seed/features/project/projectDialogFixtures'
import { settle } from '@testkit/time/settle'
import { PROJECTS, project, projectList, rawProject } from '@testkit/seed/features/project/storeFixtures'
import { useProjectStore } from '@/features/project/store'

const CURRENT_KEY = 'fg_current_project_id'
const BRANCH_KEY = 'fg_current_branch'

beforeEach(() => {
  setActivePinia(createPinia())
})

describe('fetchProjects', () => {
  it('normalizes the active list into store state', async () => {
    apiFake.on(PROJECTS, apiFake.ok(projectList('a', 'b')))
    const store = useProjectStore()
    await store.fetchProjects()
    expect(store.projects.map((p) => p.id)).toEqual(['a', 'b'])
    expect(store.loading).toBe(false)
    expect(store.error).toBeNull()
  })

  it('surfaces the propagated error message and clears loading', async () => {
    apiFake.on(PROJECTS, withServerWords(500, 'offline'))
    const store = useProjectStore()
    await store.fetchProjects()
    expect(store.error).toBe('offline')
    expect(store.loading).toBe(false)
    expect(store.projects).toEqual([])
  })

  it('does not let a stale earlier fetch overwrite a newer one', async () => {
    const held = apiFake.hold()
    apiFake.on(PROJECTS, held.reply, apiFake.ok(projectList('second')))
    apiFake.on('POST /api/v1/projects', apiFake.ok(rawProject('new', 'New')))
    const store = useProjectStore()
    const first = store.fetchProjects()
    await settle()
    // Identical reads in flight share one request, so the newer read goes out only after the create has cleared it.
    await store.createProject({ name: 'New', id: 'new' })
    held.release(apiFake.ok(projectList('first')))
    await first

    expect(store.projects.map((p) => p.id)).toEqual(['second'])
  })
})

describe('current project is only chosen by an explicit open', () => {
  it('does not restore a saved id at start-up and leaves the saved key alone', async () => {
    localStorage.setItem(CURRENT_KEY, 'b')
    apiFake.on(PROJECTS, apiFake.ok(projectList('a', 'b')))
    const store = useProjectStore()
    expect(store.currentProjectId).toBeNull()
    await store.fetchProjects()
    expect(store.currentProjectId).toBeNull()
    expect(store.currentProject).toBeNull()
    // The stored id is left for v0.1, which still reads it.
    expect(localStorage.getItem(CURRENT_KEY)).toBe('b')
  })

  it('does not fall back to the first active project when nothing is current', async () => {
    apiFake.on(PROJECTS, apiFake.ok(projectList('a', 'b')))
    const store = useProjectStore()
    await store.fetchProjects()
    expect(store.currentProjectId).toBeNull()
    expect(store.currentProject).toBeNull()
    expect(localStorage.getItem(CURRENT_KEY)).toBeNull()
  })

  it('does not fall back to the first active project when the saved id is invalid', async () => {
    localStorage.setItem(CURRENT_KEY, 'ghost')
    apiFake.on(PROJECTS, apiFake.ok(projectList('a', 'b')))
    const store = useProjectStore()
    await store.fetchProjects()
    expect(store.currentProjectId).toBeNull()
    expect(localStorage.getItem(CURRENT_KEY)).toBe('ghost')
  })

  it('keeps an opened project that is still active across a list refresh', async () => {
    apiFake.on(PROJECTS, apiFake.ok(projectList('a', 'b')))
    const store = useProjectStore()
    store.setCurrentProject(project('b'))
    await store.fetchProjects()
    expect(store.currentProject?.id).toBe('b')
    expect(localStorage.getItem(CURRENT_KEY)).toBe('b')
  })

  it('clears an opened project that is no longer active, without picking another', async () => {
    apiFake.on(PROJECTS, apiFake.ok(projectList('a')))
    const store = useProjectStore()
    store.setCurrentProject(project('b'))
    await store.fetchProjects()
    expect(store.currentProjectId).toBeNull()
    expect(store.currentProject).toBeNull()
    expect(localStorage.getItem(CURRENT_KEY)).toBeNull()
  })

  it('clears the opened project when there are no active projects', async () => {
    apiFake.on(PROJECTS, apiFake.ok(projectList()))
    const store = useProjectStore()
    store.setCurrentProject(project('a'))
    await store.fetchProjects()
    expect(store.currentProject).toBeNull()
    expect(localStorage.getItem(CURRENT_KEY)).toBeNull()
  })
})

describe('setCurrentProject', () => {
  it('changes current project without touching Git branch state', async () => {
    localStorage.setItem(BRANCH_KEY, 'feature/untouched')
    apiFake.on(PROJECTS, apiFake.ok(projectList('a', 'b')))
    const store = useProjectStore()
    await store.fetchProjects()

    store.setCurrentProject(project('b'))

    expect(store.currentProject?.id).toBe('b')
    expect(localStorage.getItem(CURRENT_KEY)).toBe('b')
    expect(localStorage.getItem(BRANCH_KEY)).toBe('feature/untouched')
  })
})
