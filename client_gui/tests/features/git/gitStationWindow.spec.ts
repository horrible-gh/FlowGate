import { beforeEach, describe, expect, it } from 'vitest'
import GitStationWindow from '@/features/git/GitStationWindow.vue'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { PROJECT_ACTIONS, resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The Git station window reads the project's branches and creates or imports one from the server. Its small windows and its columns are moved by hand.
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

const popup = (w: Wrapper) => w.find('[data-test=station-popup]')
const widths = (w: Wrapper) => ['--station-left', '--station-right'].map((name) => w.find<HTMLElement>('.station-columns').element.style.getPropertyValue(name))
const pointer = (target: EventTarget, type: string, x: number, y = 0) =>
  target.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, clientX: x, clientY: y }))
/** Press the part, move the pointer by so much and let go. */
async function drag(w: Wrapper, part: string, x: number, y = 0) {
  pointer(w.find(`[data-test=${part}]`).element, 'pointerdown', 500, 100)
  pointer(document, 'pointermove', 500 + x, 100 + y)
  pointer(document, 'pointerup', 500 + x, 100 + y)
  await settle()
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
  it('loads only when opened, searches a hundred branches, and creates from the base', async () => {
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
    expect(creates.map((r) => r.body)).toContainEqual({ name: 'new-branch', source_branch: 'branch-0' })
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
    let changes = 0
    const w = await open({ changed: () => { changes += 1 } })
    await create(w, 'new-branch')
    expect(w.find<HTMLButtonElement>('[data-test=station-new]').element.disabled).toBe(true)
    await w.setProps({ projectId: 'other' })
    await settle()
    expect(w.find<HTMLButtonElement>('[data-test=station-new]').element.disabled).toBe(false)
    held.release(apiFake.ok({}))
    await settle()
    expect(w.find('[data-test=station-popup]').exists()).toBe(false)
    expect(changes).toBe(0)
  })

  it('starts on what was picked before, and tells of a change although it was closed before the action ended', async () => {
    serveStation()
    const held = apiFake.hold()
    apiFake.on('POST /api/v1/projects/:id/git/branches', held.reply)
    let changes = 0
    const w = await open({ start: { kind: 'branch', name: 'branch-7', remote: false }, changed: () => { changes += 1 } })
    await settle(3)
    expect(w.find('.branch-row.is-picked').attributes('data-branch')).toBe('branch-7')
    await create(w, 'later')
    await w.setProps({ open: false })
    held.release(apiFake.ok({}))
    await settle(3)
    expect(changes).toBe(1)
  })

  it('says what is wrong with a name while it is typed, and does not send it', async () => {
    serveStation()
    const w = await open()
    await w.find('[data-test=station-new]').trigger('click')
    const said = async (name: string) => {
      await w.find('[data-test=branch-name]').setValue(name)
      return [w.find('[data-test=popup-stop]').text(), w.find<HTMLButtonElement>('[data-test=popup-submit]').element.disabled]
    }
    expect(await said('branch-7')).toEqual(['같은 이름의 브랜치가 있습니다.', true])
    expect(await said('fg/mine')).toEqual(['쓸 수 없는 이름입니다.', true])
    expect(await said('a b')).toEqual(['브랜치 이름 형식이 아닙니다.', true])
    expect(w.find('[data-test=popup-stop]').classes()).toContain('is-error')
    await popup(w).trigger('submit')
    await settle()
    expect(apiFake.requests.filter((r) => r.method === 'POST')).toHaveLength(0)
    expect(await said('fix/login')).toEqual(['', false])
  })

  it('keeps a small window open and where it was moved while the graph is used, until another one opens', async () => {
    elementSize(HTMLElement.prototype, { width: 1000, height: 600 })
    serveStation()
    const w = await open()
    await w.find('[data-test=station-new]').trigger('click')
    elementSize(popup(w).element, { width: 324, height: 300 })
    const at = () => ['left', 'top'].map((side) => Number.parseInt((popup(w).element as HTMLElement).style.getPropertyValue(side), 10))
    await drag(w, 'popup-head', -5000, -5000)
    expect(at()).toEqual([0, 0])
    await drag(w, 'popup-head', 40, 25)
    expect(at()).toEqual([40, 25])
    pointer(document, 'pointermove', 900, 500)
    await w.find('[data-test=graph-scroll]').trigger('click')
    await w.find('[data-test=branch-name]').setValue('branch-7')
    await settle()
    expect(at()).toEqual([40, 25])
    await drag(w, 'popup-head', 5000, 5000)
    expect(at()).toEqual([676, 300])
    await w.find('[data-test=station-push]').trigger('click')
    expect(popup(w).attributes('data-popup')).toBe('push')
    await w.find('[data-test=popup-close]').trigger('click')
    expect(popup(w).exists()).toBe(false)
  })

  it('changes the width of the side columns by their borders, down to the least one, and keeps it', async () => {
    serveStation()
    const w = await open()
    expect(widths(w)).toEqual(['264px', '296px'])
    await drag(w, 'station-resize-left', 40)
    await drag(w, 'station-resize-right', -30)
    expect(widths(w)).toEqual(['304px', '326px'])
    await drag(w, 'station-resize-left', -400)
    await w.find('[data-test=station-resize-right]').trigger('keydown', { key: 'ArrowRight' })
    expect(widths(w)).toEqual(['200px', '310px'])
    w.unmount()
    const again = await open()
    expect(widths(again)).toEqual(['200px', '310px'])
    await again.find('[data-test=station-resize-right]').trigger('keydown', { key: 'Home' })
    expect(widths(again)).toEqual(['200px', '240px'])
  })

  it('leaves the graph its least width, and gives the columns theirs back when there is room again', async () => {
    const observer = resizeObserverFake()
    serveStation()
    const w = await open()
    const columns = w.find('.station-columns').element
    const resize = async (width: number) => {
      elementSize(columns, { width, height: 600 })
      observer.resize(columns, { width, height: 600 })
      await settle()
    }
    await resize(1100)
    await drag(w, 'station-resize-left', 900)
    expect(widths(w)).toEqual(['444px', '296px'])
    await resize(850)
    const [left, right] = widths(w).map((width) => Number.parseInt(width, 10))
    expect(left).toBeGreaterThanOrEqual(200)
    expect(right).toBeGreaterThanOrEqual(240)
    expect(850 - left - right).toBeGreaterThanOrEqual(360)
    expect(850 - left - right).toBeLessThanOrEqual(362)
    await resize(1100)
    expect(widths(w)).toEqual(['444px', '296px'])
  })
})
