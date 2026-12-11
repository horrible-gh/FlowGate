import { authMeBody, nobodySystem } from '@testkit/seed/shared/permissions/capabilityAnswers'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia, type Pinia } from 'pinia'
import { mount, type VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { registerAppMessages } from '@/app/i18n'
import { setCurrentUser } from '@/core/auth/currentUser'
import { useProjectStore } from '@/features/project'
import { DesignerGitPanel } from '@/features/git'
import { createHttpGitSource } from '@/features/git/gitSource'
import FlowBaseBranchDialog from '@/features/designer/fileMenu/FlowBaseBranchDialog.vue'
import { apiFake, type RecordedRequest, type Reply } from '@testkit/network/apiFake'
import { GROUP as G, PROJECT as P, q, serveGitPanelRoutes } from '@testkit/seed/features/git/gitPanelScreen'
import { createGitSourceFake, gitStatus } from '@testkit/seed/features/git/gitSourceFake'
import { createWorktreeSourceFake } from '@testkit/seed/features/git/worktreeSourceFake'
import { clickEl, openGitWindowTab } from '@testkit/seed/features/git/worktreePanelScreen'
import { deferred } from '@testkit/time/deferred'
import { settle } from '@testkit/time/settle'
import { exposed } from '@testkit/mount/exposed'

// The Flow base as the header, the status pane and the Flow base dialog show it, read over HTTP through the real store.
// Only the transport is answered by the network fake; the dialog and the Git panel are real.
registerAppMessages(i18n)
const BASE = 'feature/v0.2.0'
const SAVED = 'release/saved'
const FLOW = { groupId: G, name: 'A' }
const FLOW_B = { groupId: 'p.m.0002', name: 'B' }
let stored = BASE
let locked = false
let pinia: Pinia
let store: ReturnType<typeof useProjectStore>
let wrappers: VueWrapper[] = []

const response = (gid: string = G) => ({
  group_id: gid,
  project_id: P,
  git_enabled: true,
  work_base_ref: stored,
  effective_work_base_ref: stored,
  work_base_locked: locked,
  work_base_editable: !locked,
  lock_evidence: [],
  can_edit: true,
  reason: locked ? 'history_locked' : null,
})
const workBaseReply = (request: RecordedRequest): Reply => apiFake.ok(response(request.path.split('/').at(-2)))
const workBaseRoute = /\/groups\/[^/]+\/work-base$/
const reads = () => apiFake.requests.filter((r) => r.method === 'GET' && workBaseRoute.test(r.path))
const patches = () => apiFake.requests.filter((r) => r.method === 'PATCH' && workBaseRoute.test(r.path))

beforeEach(() => {
  pinia = createPinia()
  setActivePinia(pinia)
  setCurrentUser({ username: 'alice', email: null, isAdmin: false })
  i18n.global.locale.value = 'ko'
  store = useProjectStore()
  stored = BASE
  locked = false
  serveGitPanelRoutes()
  apiFake.on('GET /auth/me', apiFake.ok(authMeBody('alice', nobodySystem())))
  apiFake.on('GET /api/v1/groups/:id/work-base', workBaseReply)
  apiFake.on('GET /api/v1/projects/:id/git/work-base-options', apiFake.ok({ git_enabled: true, base_branch: 'main', branches: ['main', BASE, SAVED].map((name) => ({ name, is_project_base: name === 'main' })) }))
  apiFake.on('GET /api/v1/projects/:id/groups/tree', apiFake.ok({ data: { nodes: [] } }))
  apiFake.on('PATCH /api/v1/groups/:id/work-base', (request) => {
    stored = (request.body as { work_base_ref: string }).work_base_ref
    return apiFake.ok({})
  })
})
afterEach(() => {
  for (const w of wrappers) w.unmount()
  wrappers = []
  document.body.innerHTML = ''
  setCurrentUser(null)
})

// Mounts a component on the one shared Pinia, so the panel and the dialog see the same store.
function mountShared(component: unknown, props: Record<string, unknown>): VueWrapper {
  const host = document.createElement('div')
  document.body.appendChild(host)
  const w = mount(component as never, { props, attachTo: host, global: { plugins: [pinia, i18n] } }) as unknown as VueWrapper
  wrappers.push(w)
  return w
}

// The next read of a Flow's work base waits until the test releases it; later reads answer normally.
function holdNextRead() {
  const pending = apiFake.hold()
  apiFake.on('GET /api/v1/groups/:id/work-base', pending.reply, workBaseReply)
  return pending
}

const refresh = (w: VueWrapper) => exposed<{ refresh(): Promise<void> }>(w).refresh()

async function panel(props: Record<string, unknown> = {}) {
  // Use the real GitSource -> store -> API -> GET for every display read.
  const http = createHttpGitSource()
  const wt = createWorktreeSourceFake({}, { loadWorkBase: http.worktree!.loadWorkBase })
  const fake = createGitSourceFake({ status: gitStatus({ baseBranch: 'main' }) }, { worktree: wt.source })
  const w = mountShared(DesignerGitPanel, { projectId: P, flow: FLOW, source: fake.source, ...props })
  await settle()
  return { w, wt, fake }
}

function dialog() {
  return mountShared(FlowBaseBranchDialog, { open: true, projectId: P, groupId: G })
}

async function save() {
  const d = dialog()
  await settle()
  const choice = q('flow-base-choice') as HTMLSelectElement
  choice.value = SAVED
  choice.dispatchEvent(new Event('change'))
  await settle()
  await clickEl(q('flow-base-save'))
  expect(patches().at(-1)?.path).toBe(`/api/v1/groups/${G}/work-base`)
  expect(patches().at(-1)?.body).toEqual({ work_base_ref: SAVED, expected_work_base_ref: BASE })
  expect(d.emitted('saved')).toHaveLength(1)
  await d.setProps({ open: false })
  await settle()
}

async function expectBoth(base: string) {
  await openGitWindowTab('status')
  expect(q('git-base-branch')!.textContent).toContain(`← ${base}`)
  expect(q('git-status-base')!.textContent).toBe(base)
}

describe('DesignerGitPanel save and fresh display', () => {
  it.each(['refresh', 'reactivate', 'reopen', 'F5'] as const)('after a save, %s reads the saved base without reusing the old display state', async (trigger) => {
    let t = await panel()
    await expectBoth(BASE)
    await store.loadWorkBaseOptions(P)
    await store.loadWorkBaseOptions('q')
    const trees = await Promise.all([store.fetchGroupTree(P), store.fetchGroupTree('q')])
    await save()
    expect(store.getCachedGroupTree(P)).toBeUndefined()
    expect(store.getCachedGroupTree('q')).toBe(trees[1])
    expect(store.knownGitEnabled[P]).toBeUndefined()
    expect(store.knownGitEnabled.q).toBe(true)
    const before = reads().length
    if (trigger === 'refresh') await refresh(t.w)
    if (trigger === 'reactivate') {
      await t.w.setProps({ active: false })
      await t.w.setProps({ active: true })
    }
    if (trigger === 'reopen') {
      t.w.unmount()
      wrappers.splice(wrappers.indexOf(t.w), 1)
      t = await panel()
    }
    if (trigger === 'F5') {
      // App recreation and delayed restoration of context; the existing Shell restore itself
      // is covered by its own spec, not reimplemented here.
      t.w.unmount()
      wrappers.splice(wrappers.indexOf(t.w), 1)
      pinia = createPinia()
      setActivePinia(pinia)
      store = useProjectStore()
      const restored = await panel({ projectId: null, flow: null })
      expect(reads()).toHaveLength(before)
      expect(q('git-base-branch')?.textContent ?? '').not.toContain(BASE)
      const pending = holdNextRead()
      await restored.w.setProps({ projectId: P, flow: FLOW })
      await settle()
      expect(q('git-base-branch')!.textContent).toContain('← —')
      pending.release(apiFake.ok(response()))
      await settle()
      t = restored
    }
    await settle()
    await expectBoth(SAVED)
    expect(reads()).toHaveLength(before + 1)
    expect(t.fake.db.status?.baseBranch).toBe('main')
  })

  it('a locked setting offers no write and every display refresh keeps its saved base', async () => {
    locked = true
    const t = await panel()
    const d = dialog()
    await settle()
    expect(q('flow-base')?.dataset.state).toBe('readonly')
    expect(q('flow-base-save')).toBeNull()
    expect(q('flow-base-choice')).toBeNull()
    await d.setProps({ open: false })
    await refresh(t.w)
    await expectBoth(BASE)
    expect(patches()).toHaveLength(0)
    expect(stored).toBe(BASE)
  })
})

describe('DesignerGitPanel HTTP work-base count', () => {
  it.each(['group_id', 'project_id'] as const)('a %s mismatch is refused by the real display path and never reaches either row or shared Git knowledge', async (field) => {
    const pending = holdNextRead()
    const t = await panel()
    await store.loadWorkBaseOptions(P)
    await store.loadWorkBaseOptions('q')
    const known = { ...store.knownGitEnabled }
    pending.release(
      apiFake.ok({
        ...response(),
        [field]: field === 'group_id' ? 'p.m.wrong' : 'q',
        effective_work_base_ref: 'must-not-display',
        git_enabled: false,
      }),
    )
    await settle()
    await expectBoth('—')
    expect(q('git-status-failed')).not.toBeNull()
    expect(store.knownGitEnabled).toEqual(known)
    expect(reads()).toHaveLength(1)
    expect(t.fake.db.status?.baseBranch).toBe('main')
  })

  it('counts context, transition and completed refresh; running header, external and activation reads share one GET', async () => {
    const t = await panel()
    expect(reads()).toHaveLength(1)
    await expectBoth(BASE)
    for (const name of ['files', 'merge', 'status']) await clickEl(document.querySelector<HTMLElement>(`[data-test="git-window-tab"][data-tab="${name}"]`))
    await t.w.setProps({ readOnly: true })
    await t.w.setProps({ readOnly: false })
    expect(reads()).toHaveLength(1)
    await t.w.setProps({ flow: FLOW_B })
    await settle()
    expect(reads()).toHaveLength(2)
    await refresh(t.w)
    await settle()
    expect(reads()).toHaveLength(3)
    const pending = holdNextRead()
    await clickEl(q('git-refresh'))
    const shared = refresh(t.w)
    await t.w.setProps({ active: false })
    await t.w.setProps({ active: true })
    await settle()
    expect(reads()).toHaveLength(4)
    pending.release(apiFake.ok(response(FLOW_B.groupId)))
    await shared
    await settle()
    await refresh(t.w)
    expect(reads()).toHaveLength(5)
    await t.w.setProps({ active: false })
    await t.w.setProps({ active: true })
    await settle()
    expect(reads()).toHaveLength(6)
    expect(reads().map((r) => r.path)).toEqual([G, ...Array(5).fill(FLOW_B.groupId)].map((g) => `/api/v1/groups/${g}/work-base`))
  })
})
