import { beforeEach, describe, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import i18n from '@shared/i18n'
import { httpError } from '@testkit/network/httpErrors'
import {
  FLOW_A, FLOW_B, badges, defaultChanges, expand, holdChanges, mountExplorer, requestsTo, row, rowPaths, serveExplorer,
  type ExplorerServer,
} from '@testkit/seed/features/files/explorerServer'
import { settle } from '@testkit/time/settle'

let server: ExplorerServer
beforeEach(() => {
  server = serveExplorer()
})

const CHANGED_ROWS = ['docs', 'docs/old.md', 'src', 'src/app.ts', 'src/new.ts']
const showChanged = (w: VueWrapper) => w.get('[data-test="dfx-filter-changed"]').trigger('click')
const showAll = (w: VueWrapper) => w.get('[data-test="dfx-filter-all"]').trigger('click')
const inWindow = (name: string) => document.body.querySelector(`[data-test="${name}"]`)
const sideNames = () => Array.from(inWindow('file-change-sides')?.children ?? []).map((side) => side.textContent)

describe('Designer File Explorer — Changed against the parent branch of the Flow', () => {
  it.each(['feature/next', 'main', 'release/2026'])('lists commits + worktree changes against %s, not the project Base', async (base) => {
    server.base = 'v0.2'
    server.parent = base
    const w = await mountExplorer()
    const changeRequests = requestsTo('/changes')
    expect(changeRequests).toHaveLength(1)
    expect(changeRequests[0].query).toEqual({ against: 'work_base' })
    expect(w.find('[data-test="dfx-base-label"]').exists()).toBe(false)
    expect(w.get('[data-test="dfx-parent-branch"]').text()).toBe(base)
    expect(w.get('[data-test="dfx-parent-branch"]').attributes('title')).toBe(`${base} 대비`)
    expect(w.find('.dfx-filter-parent-prefix').exists()).toBe(base.startsWith('feature/'))
    expect(w.get('[data-test="dfx-filter-changed"]').text()).toMatch(/^변경됨\s*3$/)

    await showChanged(w)
    // Only changed paths and their ancestors, unfolded; the deletion the Flow already committed is
    // kept as a virtual row even though it is no longer in the HEAD tree.
    expect(rowPaths(w)).toEqual(CHANGED_ROWS)
    expect(row(w, 'src').get('[data-test="dfx-folder-changed"]').text()).toBe('2')
    expect(badges(w)).toEqual(['D', 'M', 'A'])

    // A deleted file cannot be opened, but its diff can — with the Base the list used.
    await row(w, 'docs/old.md').trigger('dblclick')
    expect(w.emitted('open')).toBeUndefined()
    await row(w, 'docs/old.md').get('[data-test="dfx-open-diff"]').trigger('click')
    expect(w.emitted('open-diff')![0][0]).toMatchObject({ status: 'D', baseBranch: base, groupId: FLOW_A.groupId })
  })

  it('keeps the folders folded in Changed apart from the ones unfolded in All', async () => {
    const w = await mountExplorer()
    await showChanged(w)
    await row(w, 'src').trigger('click')
    expect(rowPaths(w)).toEqual(['docs', 'docs/old.md', 'src'])
    await showAll(w)
    expect(rowPaths(w)).toEqual(['docs', 'src', 'README.md'])
    await expand(w, 'src')
    await showChanged(w)
    await w.get('[data-test="dfx-refresh"]').trigger('click')
    await settle(3)
    expect(rowPaths(w)).toEqual(['docs', 'docs/old.md', 'src'])
    await showAll(w)
    expect(rowPaths(w)).toContain('src/util.ts')
  })

  it('shows the same badges in the All view', async () => {
    const w = await mountExplorer()
    await expand(w, 'src')
    expect(row(w, 'src/app.ts').get('[data-test="dfx-status"]').text()).toBe('M')
    expect(row(w, 'src/util.ts').find('[data-test="dfx-status"]').exists()).toBe(false)
  })

  it('reads a parent branch that is gone as an unresolved Base', async () => {
    server.changesError = httpError(404, { ok: false, error: { code: 'base_not_found', message: 'gone' } })
    const w = await mountExplorer()
    await expand(w, 'src')
    expect(badges(w)).toEqual([])
    expect(w.find('[data-test="dfx-changed-count"]').exists()).toBe(false)
    expect(w.find('[data-test="dfx-parent-branch"]').exists()).toBe(false)
    expect(w.get('[data-test="dfx-changed-unknown"]').text()).toBe('?')
    expect(w.get('[data-test="dfx-base-label"]').text()).toBe('Base 미확정')
    await showChanged(w)
    expect(w.find('[data-test="dfx-base-unresolved"]').exists()).toBe(true)
    expect(w.find('[role="tree"]').exists()).toBe(false)
  })

  it('treats an answer that does not name its Base as unresolved', async () => {
    server.changes = () => ({ base_branch: null, changes: [{ path: 'src/app.ts', status: 'M' }] })
    const w = await mountExplorer()
    await w.get('[data-test="dfx-filter-changed"]').trigger('click')
    expect(w.get('[data-test="dfx-base-unresolved"]').text()).toContain('어떤 Base branch와 비교했는지')
    expect(badges(w)).toEqual([])
  })

  it.each([null, '', '   '])('does not ask for changes when the project has no Base (%j) — not even the server main fallback', async (base) => {
    server.base = base
    const w = await mountExplorer()
    expect(requestsTo('/changes')).toHaveLength(0)
    expect(w.get('[data-test="dfx-base-label"]').text()).toBe('Base 미확정')
    expect(badges(w)).toEqual([])
    expect(w.find('[data-test="dfx-changed-count"]').exists()).toBe(false)
    await w.get('[data-test="dfx-filter-changed"]').trigger('click')
    expect(w.get('[data-test="dfx-base-unresolved"]').text()).toContain('Base branch가 설정되어 있지 않습니다')
  })

  it('does not compare when the server cannot say whether its Base is configured', async () => {
    server.base = 'main'
    server.statusShape = 'legacy'
    const w = await mountExplorer()
    expect(requestsTo('/changes')).toHaveLength(0)
    expect(w.get('[data-test="dfx-base-label"]').text()).toBe('Base 미확정')
  })

  it('does not ask for changes when the project Git status cannot be read', async () => {
    server.base = 'fail'
    const w = await mountExplorer()
    expect(requestsTo('/changes')).toHaveLength(0)
    expect(rowPaths(w)).toEqual(['docs', 'src', 'README.md'])
    await w.get('[data-test="dfx-filter-changed"]').trigger('click')
    expect(w.get('[data-test="dfx-base-unresolved"]').text()).toContain('Git 상태를 읽지 못해')
  })

  it('shows a change-list failure as an error with retry, not as "no changes"', async () => {
    server.changes = () => 'fail'
    const w = await mountExplorer()
    await w.get('[data-test="dfx-filter-changed"]').trigger('click')
    expect(w.find('[data-test="dfx-changes-error"]').exists()).toBe(true)
    expect(w.find('[data-test="dfx-empty"]').exists()).toBe(false)
    server.changes = defaultChanges
    await w.get('[data-test="dfx-changes-error"] button').trigger('click')
    await settle(3)
    expect(rowPaths(w)).toEqual(CHANGED_ROWS)
  })

  it('opens nothing while the change list failed, then opens the diff a changed file needs once it answers', async () => {
    server.changes = () => 'fail'
    const w = await mountExplorer()
    await expand(w, 'src')
    // Without the comparison the row has no badge, which does not make it unchanged.
    expect(row(w, 'src/app.ts').find('[data-test="dfx-status"]').exists()).toBe(false)
    await row(w, 'src/app.ts').trigger('dblclick')
    await settle(3)
    expect(w.emitted('open')).toBeUndefined()
    expect(w.emitted('open-diff')).toBeUndefined()
    expect(w.get('[data-test="dfx-open-unconfirmed"]').text()).toContain('app.ts')
    server.changes = defaultChanges
    await w.get('[data-test="dfx-open-retry"]').trigger('click')
    await settle(3)
    expect(w.emitted('open')).toBeUndefined()
    expect(w.emitted('open-diff')![0][0]).toMatchObject({ status: 'M', baseBranch: 'feature/v0.2' })
    expect(w.find('[data-test="dfx-open-unconfirmed"]').exists()).toBe(false)
  })

  it('holds an open asked before the change list answers and runs it on the answer', async () => {
    const held = holdChanges(server)
    const w = await mountExplorer()
    await expand(w, 'src')
    await row(w, 'src/new.ts').trigger('keydown', { key: 'Enter' })
    await settle(3)
    expect(w.emitted('open')).toBeUndefined()
    expect(w.emitted('open-diff')).toBeUndefined()
    held.release()
    await settle(3)
    expect(w.emitted('open')).toBeUndefined()
    expect(w.emitted('open-diff')![0][0]).toMatchObject({ status: 'A', baseBranch: 'feature/v0.2' })
  })

  it('says so when nothing changed against the parent branch', async () => {
    server.changes = (base) => ({ base_branch: base ?? null, changes: [] })
    const w = await mountExplorer()
    await w.get('[data-test="dfx-filter-changed"]').trigger('click')
    expect(w.get('[data-test="dfx-empty"]').text()).toBe('변경된 파일이 없습니다.')
  })

  it('opens a change between the parent branch and the Flow, on the comparison of the list', async () => {
    const w = await mountExplorer()
    await showChanged(w)
    await row(w, 'src/app.ts').trigger('dblclick')
    await settle(3)
    expect(requestsTo('/diff').map((request) => request.query)).toEqual([{ path: 'src/app.ts', against: 'work_base' }])
    expect(inWindow('file-change-lines')).not.toBeNull()
    expect(sideNames()).toEqual(['feature/v0.2', 'F1(로그인 오류 수정)'])
  })

  it.each([[{ base_branch: 'main' }], [{ merged: true }]])('shows no change answered for another comparison (%j)', async (answer) => {
    server.diffAnswer = answer
    const w = await mountExplorer()
    await showChanged(w)
    await row(w, 'src/app.ts').trigger('dblclick')
    await settle(3)
    expect(inWindow('file-viewer-error')).not.toBeNull()
    expect(inWindow('file-change-lines')).toBeNull()
    expect(sideNames()).toEqual([])
  })
})

describe('Designer File Explorer — a Flow all merged into its parent branch', () => {
  beforeEach(() => {
    server.changes = (parent) => ({ ...defaultChanges(parent), merged: true })
  })

  it('counts Merged in the place of Changed, in each language', async () => {
    const w = await mountExplorer()
    const words: string[] = []
    for (const locale of ['ko', 'en', 'ja'] as const) {
      i18n.global.locale.value = locale
      await settle()
      words.push(w.get('[data-test="dfx-filter-changed"]').text().replace(/\s+/g, ' '))
    }
    i18n.global.locale.value = 'ko'
    expect(words).toEqual(['합쳐짐 3', 'Merged 3', 'マージ済み 3'])
    expect(w.get('[data-test="dfx-parent-branch"]').text()).toBe('feature/v0.2')
  })

  it('marks nothing in All, where a file opens as it is', async () => {
    const w = await mountExplorer()
    await expand(w, 'src')
    expect(badges(w)).toEqual([])
    expect(w.find('[data-test="dfx-folder-changed"]').exists()).toBe(false)
    await row(w, 'src/app.ts').trigger('dblclick')
    await settle(3)
    expect(w.emitted('open')).toHaveLength(1)
    expect(w.emitted('open-diff')).toBeUndefined()
  })

  it('lists what the Flow brought in and opens it from before the merge', async () => {
    const w = await mountExplorer()
    await showChanged(w)
    expect(rowPaths(w)).toEqual(CHANGED_ROWS)
    expect(badges(w)).toEqual(['D', 'M', 'A'])
    await row(w, 'src/app.ts').trigger('dblclick')
    await settle(3)
    expect(requestsTo('/diff').map((request) => request.query)).toEqual([{ path: 'src/app.ts', against: 'work_base', merged: 'true' }])
    expect(sideNames()).toEqual(['feature/v0.2 · 합치기 전', 'F1(로그인 오류 수정)'])
  })
})

describe('Designer File Explorer — readonly / permission / busy protection', () => {
  async function selectIntent(w: VueWrapper) {
    await row(w, 'README.md').trigger('click')
    const all = w.emitted('select')!
    return all[all.length - 1][0] as { canMutate: boolean }
  }

  it('is writable only with a writable slot, a confirmed idle AI state and no readonly/busy prop', async () => {
    const w = await mountExplorer()
    expect((await selectIntent(w)).canMutate).toBe(true)
  })

  it.each([
    ['slot not writable', () => { server.slots = [{ group_id: FLOW_A.groupId, writable: false }] }, {}, 'readonly'],
    ['slot field missing (older server)', () => { server.slots = [{ group_id: FLOW_A.groupId }] }, {}, 'readonly'],
    ['no slot for this Flow', () => { server.slots = [] }, {}, 'readonly'],
    ['AI running on the Flow', () => { server.active = true }, {}, 'busy'],
    ['AI activity unknown', () => { server.active = 'fail' }, {}, 'readonly'],
    ['readonly prop', () => {}, { readonly: true }, 'readonly'],
    ['busy prop', () => {}, { busy: true }, 'busy'],
  ] as const)('locks mutation when %s', async (_name, arrange, props) => {
    arrange()
    const w = await mountExplorer(props)
    expect((await selectIntent(w)).canMutate).toBe(false)
  })

  it('drops the previous writable state when switching to a Flow whose status cannot be read', async () => {
    const w = await mountExplorer()
    expect((await selectIntent(w)).canMutate).toBe(true)
    server.base = 'fail'
    await w.setProps({ flow: FLOW_B })
    await settle(3)
    expect(rowPaths(w)).toEqual(['lib'])
    await row(w, 'lib').trigger('click')
    await row(w, 'lib/search.ts').trigger('click')
    const all = w.emitted('select')!
    expect((all[all.length - 1][0] as { canMutate: boolean }).canMutate).toBe(false)
  })

  it('drops write access when a refresh of the same Flow cannot confirm it', async () => {
    const w = await mountExplorer()
    expect((await selectIntent(w)).canMutate).toBe(true)
    server.base = 'fail'
    await w.get('[data-test="dfx-refresh"]').trigger('click')
    await settle(3)
    expect((await selectIntent(w)).canMutate).toBe(false)
  })
})
