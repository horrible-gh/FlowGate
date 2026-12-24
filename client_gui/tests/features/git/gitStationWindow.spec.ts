import { describe, expect, it } from 'vitest'
import GitStationWindow from '@/features/git/GitStationWindow.vue'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type Reply } from '@testkit/network/apiFake'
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

function serveStation(branches: Reply = apiFake.ok({ branches: rows })) {
  apiFake.on('GET /api/v1/projects/:id/git/branches', branches)
  apiFake.on('POST /api/v1/projects/:id/git/branches', apiFake.ok({}))
  apiFake.on('POST /api/v1/projects/:id/git/branches/import', apiFake.ok({}))
  apiFake.on('GET /api/v1/projects/:id/git/history', apiFake.ok({ ok: true, base: { branch: 'branch-0', tip: null }, refs: [], flows: [], commits: [], next_cursor: null }))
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
    expect(w.findAll('[role=option]')).toHaveLength(100)
    await w.find('input[type=search]').setValue('branch-99')
    expect(w.findAll('[role=option]')).toHaveLength(1)
    await w.find('[role=option]').trigger('click')
    await w.find('input:not([type=search])').setValue('new-branch')
    await w.find('input:not([type=search])').trigger('keydown.enter')
    await settle()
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

  it('offers no create or import mutation in read-only mode', async () => {
    serveStation(apiFake.ok({ branches: [{ ...rows[0], kind: 'remote_only', can_be_create_source: false }] }))
    const w = await open({ readOnly: true })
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
    await w.find('input:not([type=search])').setValue('new-branch')
    await w.find('input:not([type=search])').trigger('keydown.enter')
    await w.setProps({ projectId: 'other' })
    await settle()
    expect(w.find<HTMLInputElement>('input:not([type=search])').element.disabled).toBe(false)
    held.release(apiFake.ok({}))
    await settle()
    expect(w.text()).not.toContain('완료')
  })
})
