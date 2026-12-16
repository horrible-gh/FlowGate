/**
 * Recent Project / Group / Flow lists: their storage rules and the store's File menu actions on them.
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'
import { project } from '@testkit/seed/features/project/storeFixtures'
import { useProjectStore } from '@/features/project/store'
import {
  RECENT_FLOWS_KEY,
  RECENT_GROUPS_KEY,
  RECENT_LIMIT,
  RECENT_PROJECTS_KEY,
  pushRecent,
  readRecentFlows,
  readRecentGroups,
  readRecentProjects,
} from '@/features/project/recentStorage'

const stored = (key: string) => JSON.parse(localStorage.getItem(key) ?? 'null')

beforeEach(() => {
  setActivePinia(createPinia())
})

describe('recentStorage', () => {
  it('pushRecent puts the entry first, drops an older one with the same id and caps the list', () => {
    const list = Array.from({ length: RECENT_LIMIT }, (_, i) => ({ id: `p${i}`, name: `P${i}` }))
    const next = pushRecent(list, { id: 'p3', name: 'P3 again' })
    expect(next).toHaveLength(RECENT_LIMIT)
    expect(next[0]).toEqual({ id: 'p3', name: 'P3 again' })
    expect(next.filter((e) => e.id === 'p3')).toHaveLength(1)
    const overflow = pushRecent(next, { id: 'new', name: 'New' })
    expect(overflow).toHaveLength(RECENT_LIMIT)
    expect(overflow[0].id).toBe('new')
    expect(overflow.some((e) => e.id === `p${RECENT_LIMIT - 1}`)).toBe(false)
  })

  it('reads only well-formed entries and treats broken storage as empty', () => {
    localStorage.setItem(RECENT_PROJECTS_KEY, JSON.stringify([{ id: 'a', name: 'A' }, { id: 'b' }, 'x', null]))
    localStorage.setItem(RECENT_GROUPS_KEY, '{not json')
    localStorage.setItem(RECENT_FLOWS_KEY, JSON.stringify([{ id: 'f', name: 'F', projectId: 'p' }, { id: 'g', name: 'G', projectId: 'p', groupId: 'm' }]))
    expect(readRecentProjects()).toEqual([{ id: 'a', name: 'A' }])
    expect(readRecentGroups()).toEqual([])
    expect(readRecentFlows()).toEqual([{ id: 'g', name: 'G', projectId: 'p', groupId: 'm' }])
  })
})

describe('recent lists in the store', () => {
  it('start from storage and record opened Projects, Groups and Flows, newest first, persisted', () => {
    localStorage.setItem(RECENT_PROJECTS_KEY, JSON.stringify([{ id: 'old', name: 'Old' }]))
    const store = useProjectStore()
    expect(store.recentProjects).toEqual([{ id: 'old', name: 'Old' }])

    store.setCurrentProject(project('p', 'Alpha'))
    expect(store.recentProjects).toEqual([{ id: 'p', name: 'Alpha' }, { id: 'old', name: 'Old' }])
    expect(stored(RECENT_PROJECTS_KEY)).toEqual([{ id: 'p', name: 'Alpha' }, { id: 'old', name: 'Old' }])

    store.recordRecentGroup({ id: 'module:p:ui', name: 'UI', projectId: 'p' })
    store.recordRecentFlow({ id: 'p.ui.0001', name: 'Canvas', projectId: 'p', groupId: 'module:p:ui' })
    store.recordRecentFlow({ id: 'p.ui.0002', name: 'Designer', projectId: 'p', groupId: 'module:p:ui' })
    store.recordRecentFlow({ id: 'p.ui.0001', name: 'Canvas 2', projectId: 'p', groupId: 'module:p:ui' })
    expect(store.recentGroups).toEqual([{ id: 'module:p:ui', name: 'UI', projectId: 'p' }])
    expect(store.recentFlows.map((f) => [f.id, f.name])).toEqual([['p.ui.0001', 'Canvas 2'], ['p.ui.0002', 'Designer']])
    expect(stored(RECENT_GROUPS_KEY)).toEqual([{ id: 'module:p:ui', name: 'UI', projectId: 'p' }])
    expect(stored(RECENT_FLOWS_KEY)).toHaveLength(2)
  })

  it('openRecentProject makes the Project current, raises the explicit-open signal and records it', () => {
    const store = useProjectStore()
    store.openRecentProject({ id: 'q', name: 'Beta' })
    expect(store.currentProjectId).toBe('q')
    expect(localStorage.getItem('fg_current_project_id')).toBe('q')
    expect(store.explicitOpenProjectId).toBe('q')
    expect(store.takeExplicitOpen()).toBe('q')
    expect(store.explicitOpenProjectId).toBeNull()
    expect(store.recentProjects).toEqual([{ id: 'q', name: 'Beta' }])
  })

  it('closeCurrentProject clears the current Project and its stored id, keeping the recent list', () => {
    const store = useProjectStore()
    store.setCurrentProject(project('p', 'Alpha'))
    store.closeCurrentProject()
    expect(store.currentProjectId).toBeNull()
    expect(localStorage.getItem('fg_current_project_id')).toBeNull()
    expect(store.recentProjects).toEqual([{ id: 'p', name: 'Alpha' }])
  })
})
