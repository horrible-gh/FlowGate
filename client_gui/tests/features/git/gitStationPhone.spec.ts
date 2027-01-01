import { beforeEach, describe, expect, it } from 'vitest'
import GitStationWindow from '@/features/git/GitStationWindow.vue'
import { clipboardFake } from '@testkit/browser/clipboardFake'
import { elementSize } from '@testkit/browser/elementSize'
import { resizeObserverFake, type ResizeObserverFake } from '@testkit/browser/resizeObserverFake'
import { viewportSize } from '@testkit/browser/viewportSize'
import { mountApp } from '@testkit/mount/mountApp'
import { apiFake, type Reply } from '@testkit/network/apiFake'
import { PROJECT_ACTIONS, resetCapabilities, wireBlock } from '@testkit/seed/shared/permissions/capabilities'
import { settle } from '@testkit/time/settle'

// The Git station as wide as a phone: the list, the page of each pick and the small windows, all without the graph.
type Raw = Record<string, unknown>
const GIT = '/api/v1/projects/p/git'
const commit = (sha: string, parents: string[], more: Raw = {}): Raw =>
  ({ sha, parents, subject: `do ${sha}`, committed_at: '2026-12-24T15:20:00', kind: 'commit', landed_by: null, group_id: null, ...more })
// The base is m3 - m2 - m1. m3 merged the Flow of f1, m2 the branch of x1. feat/topic (t2, t1) is not merged.
const COMMITS = [
  commit('t2', ['t1']),
  commit('t1', ['m1']),
  commit('m3', ['m2', 'f1'], { kind: 'flow_merge', group_id: 'g9' }),
  commit('f1', ['m2'], { landed_by: 'm3', group_id: 'g9' }),
  commit('m2', ['m1', 'x1'], { kind: 'branch_merge', subject: "Merge branch 'fix/old' into 'main'" }),
  commit('x1', ['m1'], { landed_by: 'm2' }),
  commit('m1', []),
]
const REFS = [{ name: 'main', kind: 'base', tip: 'm3', compared_to: 'origin/main', ahead: 13, behind: 0 }, { name: 'feat/topic', kind: 'local', tip: 't2', compared_to: 'main', ahead: 2, behind: 2 }, { name: 'old', kind: 'remote', tip: 'm1' }]
const page = (more: Raw = {}): Reply => apiFake.ok({
  ok: true, base: { branch: 'main', tip: 'm3', remote_tip: 'm1', ahead: 13, behind: 0 }, refs: REFS,
  flows: [{ group_id: 'g9', flow_no: 9, title: 'Tools', branch: 'fg/flow/v1/9', state: 'merged', archived: false, work_base: 'main' }],
  commits: COMMITS, next_cursor: null, ...more,
})
const branch = (name: string, kind: string, more: Raw = {}): Raw =>
  ({ name, kind, can_be_create_source: kind === 'base' || kind === 'local', can_delete: kind === 'local', ahead_of_base: 0, behind_base: 0, ...more })
const BRANCHES = [
  branch('main', 'base', { has_remote_counterpart: true }), branch('feat/topic', 'local', { ahead_of_base: 2 }), branch('old', 'remote_only'),
  branch('fg/flow/v1/9', 'internal_slot', { connected_group_id: 'g9' }),
]
const MERGE = { merge_id: 31, source_branch: 'feat/topic', target_branch: 'main', state: 'conflict', file_count: 3, resolved_count: 1 }

let observer: ResizeObserverFake
beforeEach(() => { resetCapabilities(); observer = resizeObserverFake() })

const serveBranches = (branches: Raw[], merges: Raw[] = []) => apiFake.on('GET /api/v1/projects/:id/git/branches', apiFake.ok({ branches, open_branch_merges: merges }))
interface Setup { width?: number; merges?: Raw[]; url?: string; histories?: Reply[] }
async function open({ width = 360, merges = [], url = 'https://git.test/p.git', histories = [page()] }: Setup = {}) {
  viewportSize(width, 740)
  serveBranches(BRANCHES, merges)
  apiFake.on('GET /api/v1/projects/:id/capabilities', apiFake.ok({ capabilities: wireBlock(PROJECT_ACTIONS, 'role_developer') }))
  apiFake.on('GET /api/v1/projects/:id/git/config', apiFake.ok({ ok: true, configured: true, config: { repo_url: url, enabled: true } }))
  apiFake.on('GET /api/v1/projects/:id/git/history', ...histories)
  const { wrapper } = await mountApp(GitStationWindow, {
    props: { open: true, projectId: 'p', readOnly: false },
    stubs: { ModelessShell: { template: '<div><slot name="header"/><slot/></div>' } },
  })
  await settle(3)
  return wrapper
}
type Wrapper = Awaited<ReturnType<typeof open>>

async function press(w: Wrapper, selector: string) { await w.find(selector).trigger('click'); await settle(3) }
const choose = (w: Wrapper, name: string) => press(w, `[data-branch="${name}"] .branch-pick`)
async function submit(w: Wrapper) { await popup(w).trigger('submit'); await settle(3) }
const popup = (w: Wrapper) => w.find('[data-test=station-popup]')
const hasGraph = (w: Wrapper) => w.find('[data-test=station-graph]').exists()
const onList = (w: Wrapper) => !w.find('[data-test=phone-page]').exists() && (w.find('[data-test=phone-list]').element as HTMLElement).style.display !== 'none'
/** The title of the shown page. */
const title = (w: Wrapper) => w.find('[data-test=phone-page] h3').text()
const backText = (w: Wrapper) => w.find('[data-test=phone-back]').text()
const sent = (method: string, path: string) => apiFake.requests.filter((r) => r.method === method && r.path === `${GIT}${path}`).map((r) => r.body)
const cursors = () => apiFake.requests.filter((r) => r.path === `${GIT}/history`).map((r) => r.query.cursor ?? null)
const scroller = (w: Wrapper) => w.find('[data-test=station-phone]').element
async function resize(w: Wrapper, width: number) {
  const station = w.find('[data-test=git-station]').element
  elementSize(station, { width, height: 600 })
  observer.resize(station, { width, height: 600 })
  await settle(3)
}

describe('Git station on a phone', () => {
  it('shows the bar and the branch list, without a graph, side buttons or menus on the rows', async () => {
    const w = await open()
    expect(hasGraph(w)).toBe(false)
    expect(onList(w)).toBe(true)
    expect(w.findAll('.phone-bar button').map((button) => button.text() || button.attributes('aria-label'))).toEqual(['main 받아오기', 'main 푸시13', '새로고침'])
    expect(w.find('[data-test=station-push]').classes()).toContain('is-go')
    expect(w.find('[data-test=station-fetch]').classes()).not.toContain('is-go')
    expect(w.findAll('.branch-group').map((group) => group.attributes('data-group'))).toEqual(['base', 'local', 'remote', 'managed'])
    expect(['main', 'feat/topic'].map((name) => w.find(`[data-branch="${name}"] small`).text())).toEqual(['↑13', '↑2 ↓2'])
    expect(w.findAll('.branch-more, .is-picked, [data-mode], [data-test=station-left], [data-test=station-right], [role=separator]')).toHaveLength(0)
    await press(w, '[data-test=phone-refresh]')
    expect(cursors()).toEqual([null, null])
  })

  it('has the graph above 560px', async () => {
    const w = await open({ width: 1100 })
    for (const width of [1100, 820, 561]) {
      await resize(w, width)
      expect([width, hasGraph(w), w.find('[data-test=station-phone]').exists()]).toEqual([width, true, false])
    }
    await resize(w, 560)
    expect([hasGraph(w), onList(w)]).toEqual([false, true])
  })

  it('says there is no remote in place of the two buttons', async () => {
    const w = await open({ url: '' })
    expect(w.find('[data-test=station-no-remote]').text()).toBe('원격 없음')
    expect(w.findAll('.phone-bar button')).toHaveLength(1)
  })

  it('opens the page of a row and goes back to where the list was', async () => {
    const w = await open()
    scroller(w).scrollTop = 120
    await choose(w, 'feat/topic')
    expect([onList(w), title(w), backText(w)]).toEqual([false, 'feat/topic', '브랜치'])
    expect(scroller(w).scrollTop).toBe(0)
    expect(w.find('[data-test=phone-commits]').exists()).toBe(false)
    await press(w, '[data-test=phone-back]')
    expect(onList(w)).toBe(true)
    expect(scroller(w).scrollTop).toBe(120)
    await choose(w, 'fg/flow/v1/9')
    expect(title(w)).toBe('F9 Tools')
  })

  it('lists the commits of the base alone and goes back one page at a time', async () => {
    const w = await open()
    await choose(w, 'main')
    expect(w.findAll('[data-test=phone-commits] button').map((row) => [row.find('span').text(), row.find('time').text()])).toEqual([
      ['F9 Tools', '12-24 15:20'], ['fix/old 병합', '12-24 15:20'], ['do m1', '12-24 15:20'],
    ])
    scroller(w).scrollTop = 90
    await press(w, '[data-test=phone-commits] [data-commit=m3]')
    expect([title(w), backText(w)]).toEqual(['F9 Tools', '뒤로'])
    expect(w.find('[data-row=merged_into]').exists()).toBe(true)
    await press(w, '[data-test=detail-commits] [data-commit=f1]')
    expect([title(w), backText(w)]).toEqual(['do f1', '뒤로'])
    await press(w, '[data-test=phone-back]')
    expect([title(w), backText(w)]).toEqual(['F9 Tools', '뒤로'])
    await press(w, '[data-test=phone-back]')
    expect([title(w), backText(w), scroller(w).scrollTop]).toEqual(['main', '브랜치', 90])
    await press(w, '[data-test=phone-back]')
    expect(onList(w)).toBe(true)
  })

  it('reads the next page of the history at the end of the commits of the base, and only there', async () => {
    const w = await open({ histories: [page({ commits: COMMITS.slice(0, 4), next_cursor: 'c1' }), page({ commits: COMMITS.slice(4) })] })
    elementSize(scroller(w), { width: 360, height: 700, scrollHeight: 3000 })
    await choose(w, 'main')
    expect(w.findAll('[data-test=phone-commits] button')).toHaveLength(1)
    await w.find('[data-test=station-phone]').trigger('scroll')
    await settle(3)
    expect(cursors()).toEqual([null])
    scroller(w).scrollTop = 2300
    await w.find('[data-test=station-phone]').trigger('scroll')
    await settle(3)
    expect(cursors()).toEqual([null, 'c1'])
    expect(w.findAll('[data-test=phone-commits] button')).toHaveLength(3)
  })

  it('keeps the pick when the phone is turned, and closes the small window', async () => {
    const w = await open()
    await choose(w, 'feat/topic')
    await press(w, '[data-test=station-detail] [data-op=merge]')
    expect(popup(w).exists()).toBe(true)
    await resize(w, 740)
    expect([hasGraph(w), popup(w).exists()]).toEqual([true, false])
    expect(w.find('[data-test=station-detail] h3').text()).toBe('feat/topic')
    expect(w.find('.graph-row.is-picked').attributes('data-sha')).toBe('t2')
    await resize(w, 360)
    expect([hasGraph(w), onList(w)]).toEqual([false, true])
  })

  it('brings the small windows up from the bottom, where they stay', async () => {
    const w = await open()
    await press(w, '[data-test=station-new]')
    expect(popup(w).classes()).toContain('is-sheet')
    w.find('[data-test=popup-head]').element.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, clientX: 50, clientY: 50 }))
    document.dispatchEvent(new MouseEvent('pointermove', { clientX: 150, clientY: 10 }))
    document.dispatchEvent(new MouseEvent('pointerup'))
    await settle()
    expect(popup(w).attributes('style')).toBeUndefined()
    await press(w, '[data-test=popup-close]')
    expect(popup(w).exists()).toBe(false)
  })

  it('creates a branch from the base and opens its page', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches', apiFake.ok({}))
    const w = await open()
    await choose(w, 'feat/topic')
    await press(w, '[data-test=phone-back]')
    await press(w, '[data-test=station-new]')
    await w.find('[data-test=branch-name]').setValue('next')
    serveBranches([...BRANCHES, branch('next', 'local')])
    await submit(w)
    expect(sent('POST', '/branches')).toEqual([{ name: 'next', source_branch: 'main' }])
    expect([title(w), backText(w)]).toEqual(['next', '브랜치'])
  })

  it('merges a branch and opens the merge, from which it goes back to the branch', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches/merge', apiFake.ok({ ok: true, status: 'merged' }))
    const w = await open()
    await choose(w, 'feat/topic')
    await press(w, '[data-test=station-detail] [data-op=merge]')
    await w.find('[data-way=out] input').setValue()
    apiFake.on('GET /api/v1/projects/:id/git/history', page({
      base: { branch: 'main', tip: 'm4', remote_tip: 'm1', ahead: 14, behind: 0 }, refs: [{ ...REFS[0], tip: 'm4' }, ...REFS.slice(1)],
      commits: [commit('m4', ['m3', 't2'], { kind: 'branch_merge', subject: "Merge branch 'feat/topic' into 'main'" }), ...COMMITS],
    }))
    await submit(w)
    expect(sent('POST', '/branches/merge')).toEqual([{ source_branch: 'feat/topic', target_branch: 'main', push: false }])
    expect(title(w)).toContain("Merge branch 'feat/topic'")
    await press(w, '[data-test=phone-back]')
    expect([title(w), backText(w)]).toEqual(['feat/topic', '브랜치'])
  })

  it('stays on the list when the person went back before the merge was read', async () => {
    const held = apiFake.hold()
    apiFake.on('POST /api/v1/projects/:id/git/branches/merge', held.reply)
    const w = await open()
    await choose(w, 'feat/topic')
    await press(w, '[data-test=station-detail] [data-op=merge]')
    await w.find('[data-way=out] input').setValue()
    await submit(w)
    held.release(apiFake.ok({ ok: true, status: 'merged' }))
    await press(w, '[data-test=phone-back]')
    await settle(3)
    expect(sent('POST', '/branches/merge')).toHaveLength(1)
    expect(onList(w)).toBe(true)
  })

  it.each([
    ['the list', null],
    ['the page of another branch', 'feat/topic'],
    ['the page of the same branch, opened again', 'old'],
  ])('stays on %s when the person went there before the import ended', async (_where, opened) => {
    const held = apiFake.hold()
    apiFake.on('POST /api/v1/projects/:id/git/branches/import', held.reply)
    const w = await open()
    await choose(w, 'old')
    await press(w, '[data-test=station-detail] [data-op=import]')
    await press(w, '[data-test=phone-back]')
    if (opened) await choose(w, opened)
    serveBranches(BRANCHES.map((row) => (row.name === 'old' ? branch('old', 'local') : row)))
    held.release(apiFake.ok({}))
    await settle(5)
    expect(sent('POST', '/branches/import')).toEqual([{ name: 'old' }])
    expect(w.find('[data-group=local] [data-branch=old]').exists()).toBe(true)
    expect(onList(w)).toBe(!opened)
    if (opened) expect([title(w), backText(w), w.find('.detail-kind').text()]).toEqual([opened, '브랜치', '일반'])
  })

  it('stays on the page opened before the new branch was made', async () => {
    const held = apiFake.hold()
    apiFake.on('POST /api/v1/projects/:id/git/branches', held.reply)
    const w = await open()
    await press(w, '[data-test=station-new]')
    await w.find('[data-test=branch-name]').setValue('next')
    await submit(w)
    await press(w, '[data-test=popup-close]')
    await choose(w, 'feat/topic')
    serveBranches([...BRANCHES, branch('next', 'local')])
    held.release(apiFake.ok({}))
    await settle(5)
    expect(sent('POST', '/branches')).toHaveLength(1)
    expect(w.find('[data-branch=next]').exists()).toBe(true)
    expect([title(w), backText(w)]).toEqual(['feat/topic', '브랜치'])
  })

  it('pushes the base after showing which commits go', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/push', apiFake.ok({ ok: true }))
    const w = await open()
    await press(w, '[data-test=station-push]')
    expect(w.findAll('[data-test=push-list] li').map((row) => row.text())).toEqual(['F9 Tools', 'fix/old 병합'])
    await submit(w)
    expect(sent('POST', '/push')).toHaveLength(1)
    expect(popup(w).exists()).toBe(false)
  })

  it('deletes a branch from the menu of its page and goes back to the list', async () => {
    apiFake.on('DELETE /api/v1/projects/p/git/branches/feat/topic', apiFake.ok({ ok: true }))
    const w = await open()
    await choose(w, 'feat/topic')
    await press(w, '[data-test=detail-more]')
    await press(w, '[data-popup=menu] [data-op=delete]')
    serveBranches(BRANCHES.filter((row) => row.name !== 'feat/topic'))
    await submit(w)
    expect(sent('DELETE', '/branches/feat/topic')).toHaveLength(1)
    expect(onList(w)).toBe(true)
    expect(w.find('[data-branch="feat/topic"]').exists()).toBe(false)
  })

  it('says in the menu of a page how many commits keep the branch from being deleted', async () => {
    const w = await open()
    serveBranches([...BRANCHES, branch('ahead', 'local', { can_delete: false, delete_blocked_reason: 'branch_unmerged_commits', ahead_of_base: 7 })])
    await press(w, '[data-test=phone-refresh]')
    await choose(w, 'ahead')
    await press(w, '[data-test=detail-more]')
    expect(w.find('[data-popup=menu] [data-op=delete] small').text()).toBe('병합 안 된 커밋 7개')
  })

  it('has no page to go back to for the remote branch it imported', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/branches/import', apiFake.ok({}))
    const w = await open()
    await choose(w, 'old')
    serveBranches(BRANCHES.map((row) => (row.name === 'old' ? branch('old', 'local') : row)))
    await press(w, '[data-test=station-detail] [data-op=import]')
    expect([w.find('.detail-kind').text(), title(w), backText(w)]).toEqual(['일반', 'old', '브랜치'])
  })

  it('has a stopped merge in two lines above the search, and gives it up after asking', async () => {
    apiFake.on('POST /api/v1/projects/:id/git/merge/:merge/abort', apiFake.ok({ ok: true }))
    const w = await open({ merges: [MERGE] })
    expect(w.findAll('.phone-band-text > *').map((text) => text.text())).toEqual(['합치기 충돌 2', 'feat/topic → main'])
    await press(w, '[data-test=station-abort]')
    serveBranches(BRANCHES)
    await submit(w)
    expect(sent('POST', '/merge/31/abort')).toHaveLength(1)
    expect(w.find('[data-test=station-band]').exists()).toBe(false)
  })

  it('says that the number of a commit was copied', async () => {
    const clipboard = clipboardFake()
    const w = await open()
    await choose(w, 'main')
    await press(w, '[data-commit=m1]')
    await press(w, '[data-test=phone-page] [data-op=copy]')
    expect(clipboard.writes).toEqual(['m1'])
    expect(document.querySelector('.ui-toast-content')?.textContent?.trim()).toBe('m1 복사')
  })

  it('says that the history failed and reads it again on request', async () => {
    const w = await open({ histories: [apiFake.ok({ ok: false, error: { code: 'git_error' } }, 500)] })
    expect(w.find('.phone [role=alert]').text()).toContain('처리하지 못했습니다')
    apiFake.on('GET /api/v1/projects/:id/git/history', page())
    await press(w, '[data-test=phone-retry]')
    expect(w.find('.phone [role=alert]').exists()).toBe(false)
  })
})
