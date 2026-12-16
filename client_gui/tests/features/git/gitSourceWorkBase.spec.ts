import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'
import { useProjectStore } from '@/features/project'
import type { GitWorktreeSource } from '@/features/git'
import { createHttpGitSource } from '@/features/git/gitSource'
import { GIT_GROUP_ID, GIT_PROJECT_ID } from '@testkit/seed/features/git/gitSourceFake'
import { flowWorkBase } from '@testkit/seed/features/git/worktreeData'
import { apiFake } from '@testkit/network/apiFake'
import { notFound } from '@testkit/network/httpErrors'
import { settle } from '@testkit/time/settle'

// The HTTP GitSource reads the Flow work base for display through the project store's side-effect-free boundary,
// never through the settings loader.

const G = GIT_GROUP_ID
const WORK_BASE_URL = `/api/v1/groups/${G}/work-base`

beforeEach(() => {
  setActivePinia(createPinia())
})

describe('createHttpGitSource().worktree.loadWorkBase', () => {
  it('reads the display answer and hands it back as it is, without touching the settings state', async () => {
    const answer = flowWorkBase(G, { effectiveWorkBaseRef: 'feature/v0.2.0' })
    apiFake.on(`GET ${WORK_BASE_URL}`, apiFake.ok({
      group_id: G,
      project_id: GIT_PROJECT_ID,
      git_enabled: true,
      work_base_ref: 'v0.2',
      effective_work_base_ref: 'feature/v0.2.0',
      work_base_locked: false,
      lock_evidence: [],
      work_base_editable: true,
      reason: null,
      can_edit: true,
    }))
    const store = useProjectStore()
    const worktree = createHttpGitSource().worktree as GitWorktreeSource
    await expect(worktree.loadWorkBase(G)).resolves.toEqual(answer)
    await settle()
    expect(apiFake.requests.filter((request) => request.path === WORK_BASE_URL)).toHaveLength(1)
    // The settings read records the Git switch of the project; the display read records nothing.
    expect(store.knownGitEnabled).toEqual({})
  })

  it('passes a refusal on untouched (the session decides what it shows)', async () => {
    apiFake.on(`GET ${WORK_BASE_URL}`, notFound())
    const worktree = createHttpGitSource().worktree as GitWorktreeSource
    await expect(worktree.loadWorkBase(G)).rejects.toMatchObject({ status: 404 })
  })
})
