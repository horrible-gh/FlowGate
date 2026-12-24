import { beforeEach, describe, expect, it } from 'vitest'
import GitStationWindow from '@/features/git/GitStationWindow.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { PROJECT_ACTIONS, resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The Git station window reads the project's branches and creates or imports one from the server.
const BRANCHES = '/api/v1/projects/p/git/branches'
const rows = Array.from({ length: 100 }, (_, i) => ({
  name: `branch-${i}`,
  kind: i ? 'local' : 'base',
  can_be_create_source: true,
  ahead_of_base: 0,
  behind_base: 0,
}))

beforeEach(() => resetCapabilities())

function serveStation(branches: Reply = apiFake.ok({ branches: rows }), refused: Record<string, { reason: string }> = {}) {
  // Permissions of a second project are asked for with the whole list.
  apiFake.on('GET /api/v1/projects', apiFake.ok({ projects: [] }))
  apiFake.on('GET /api/v1/projects/:id/capabilities', apiFake.ok({ capabilities: wireBlock(PROJECT_ACTIONS, 'role_developer', refused) }))
  apiFake.on('GET /api/v1/projects/:id/git/branches', branches)
  apiFake.on('GET /api/v1/projects/:id/git/config', apiFake.ok({ ok: true, configured: true, config: { repo_url: 'https://git.test/p.git', enabled: true } }))
  apiFake.on('POST /api/v1/projects/:id/git/branches', apiFake.ok({}))
  apiFake.on('POST /api/v1/projects/:id/git/branches/import', apiFake.ok({}))
  apiFake.on('GET /api/v1/projects/:id/git/history', apiFake.ok({ ok: true, base: { branch: 'branch-0', tip: null }, refs: [], flows: [], commits: [], next_cursor: null }))
}

type Wrapper = Awaited<ReturnType<typeof open>>
const branchNames = (w: Wrapper) => w.findAll('.branch-row').map((row) => row.attributes('data-branch'))
/** Open the new branch window at the top left and send the name. */
async function create(w: Wrapper, name: string) {
  await w.find('[data-test=station-new]').trigger('click')
  await w.find('[data-test=branch-name]').setValue(name)
  await w.find('[data-test=station-popup]').trigger('submit')
}

async function open(props: Record<string, unknown> = {}) {
  const { wrapper } = await mountApp(GitStationWindow, {
    props: { open: true, projectId: 'p', readOnly: false, ...props },
    stubs: { ModelessShell: { template: '<div><slot name="header"/><slot/></div>' } },
  })
  await settle()
  return wrapper
}

describe('Git station', () => {
  it('loads only when opened, searches a hundred branches, and creates from the selected branch', async () => {
    serveStation()
    const w = await open({ open: false })
    await settle()
    expect(apiFake.requests.filter((r) => r.method === 'GET' && r.path === BRANCHES)).toHaveLength(0)
    await w.setProps({ open: true })
    await settle()
    expect(branchNames(w)).toHaveLength(100)
    await w.find('input[type=search]').setValue('branch-99')
    expect(branchNames(w)).toEqual(['branch-99'])
    await w.find('.branch-pick').trigger('click')
    await create(w, 'new-branch')
    await settle(3)
    const creates = apiFake.requests.filter((r) => r.method === 'POST' && r.path === BRANCHES)
    expect(creates.map((r) => r.body)).toContainEqual({ name: 'new-branch', source_branch: 'branch-99' })
  })

  it('drops a late catalog after switching projects', async () => {
    const held = apiFake.hold()
    serveStation()
    apiFake.on('GET /api/v1/projects/p/git/branches', held.reply)
    const w = await open()
    await w.setProps({ projectId: 'other' })
    await settle()
    held.release(apiFake.ok({ branches: [{ ...rows[0], name: 'old-project' }] }))
    await settle()
    expect(w.text()).not.toContain('old-project')
  })

  it('offers no create or import without the permission to edit the project', async () => {
    serveStation(apiFake.ok({ branches: [{ ...rows[0], kind: 'remote_only', can_be_create_source: false }] }), { 'project.settings.edit': { reason: 'role_limit' } })
    const w = await open()
    await w.find('.branch-pick').trigger('click')
    expect(w.findAll('input')).toHaveLength(1)
    expect(w.text()).not.toContain('로컬로 가져오기')
    await settle()
    expect(apiFake.requests.filter((r) => r.method === 'POST' && r.path === `${BRANCHES}/import`)).toHaveLength(0)
  })

  it('does not leave a new project busy after an older create request', async () => {
    const held = apiFake.hold()
    serveStation()
    apiFake.on('POST /api/v1/projects/p/git/branches', held.reply)
    const w = await open()
    await create(w, 'new-branch')
    expect(w.find<HTMLButtonElement>('[data-test=station-new]').element.disabled).toBe(true)
    await w.setProps({ projectId: 'other' })
    await settle()
    expect(w.find<HTMLButtonElement>('[data-test=station-new]').element.disabled).toBe(false)
    held.release(apiFake.ok({}))
    await settle()
    expect(w.find('[data-test=station-popup]').exists()).toBe(false)
    expect(w.emitted('changed')).toBeUndefined()
  })
})
